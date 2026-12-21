# 14.40 beyond the 48-bit deref: stable trigger, heap leak, arbitrary read, byte-exact overflow

**Status:** everything below was run on a retail PS5, firmware `26.08-14.40.00`,
WebKit `616.1.27.211.1`, JIT/DFG/FTL off, through the User's Guide WebView
(the same setup as p992/p994 in this repo).

**Contact:** if you want to work on this together, message me on Discord:
**`herrheise`**

> This is a follow-up to GUIDE.md / Bug 2 (`ErrorInstance::computeErrorInfo`
> GC re-entrancy, WebKit bug 267785). The 48-bit deref is the start, not the
> end: by changing the *shape* of the trigger the same bug gives
> (1) a **heap pointer leak** (the "missing address"), (2) a repeatable
> **arbitrary read** (16 bytes per HIT, any mapped address) and (3) a
> byte-exact **overflow write**. With that we get an out-of-bounds array
> (`length = 0x57575757`) on 14.40.

---

## TL;DR

| Primitive | How | Console evidence |
|---|---|---|
| Stable, non-fatal trigger | 2-frame loop (`Error.stackTraceLimit = 2`), fresh rope per iteration, `scrub(64)`, jitter, 2-groom-rounds + anchor | HITs repeat for thousands of iterations without dying |
| **Heap pointer leak** | prefix `len = 0` → the confused frame name ends with 16 bytes of *uninitialised* tail of a recycled 49-page block; groom fills those with object pointers → bytes `4..11` = `P = 0x00000010_00xxxxxx` | `P929-HIT1 w16=10000000404187001000000040418700` → `LEAKPTR 0x1000874140` |
| **Arbitrary read** (16 B / HIT) | prefix `len = 16`, `ptr = P` → the confused frame name *starts* with 16 bytes copied from `P`; read them from `error.stack` at `nameStart = lastIndexOf('@') - N` | `P929-READ-HEX 80bc0000001800000000000000000000` at `0x1000874140` |
| **Byte-exact overflow write** | prefix `len = 16 + DELTA`, `ptr = valid addr` → DELTA bytes past the end of the flattened rope buffer; fiber content = payload (`TextDecoder('latin1')` → arbitrary bytes) | `P936-TAILCHECK rel=4172 hex=45464748494a4b4c4d4e4f5051525354` |
| **OOB array** | overflow `delta = 4188` lands on the neighbour slice-array's `IndexingHeader` → `publicLength = vectorLength = 0x57575757` | `P939-ARRAY-HIT idx=140 len=1465341783 hex=0x57575757` |

Probes in this repo: **`p998.html`** (leak + arbitrary read), **`p999.html`**
(overflow → OOB array). They use the same `/beacon/P...` convention as the
existing probes.

---

## 1. Why p992 dies, and how to get a repeatable HIT instead

p992 uses 100 nested IIFEs with ~1 MB `displayName`s and reads `error.stack`
once. The GC lands somewhere in the middle of the 100-frame materialisation
and the process dies (secondary UAF of the `Vector<StackFrame>`). That is a
crash oracle, not a primitive.

The stable shape is the opposite: **short stack, fresh rope every iteration,
GC deliberately parked on the last frame**:

- `Error.stackTraceLimit = 2`. Two frames are captured at `new Error()`:
  - frame 0: an inner function immediately called, with a *flat* 64-char
    `displayName` (`'F'.repeat(64)`). Its callee is dead when `.stack` is
    read, so the GC finalizer sees an unmarked frame and enters
    `computeErrorInfo` again (the bug).
  - frame 1: the `outer` function. Its `displayName` is a **fresh rope**
    `prefix + fiber`, where `fiber` is a freshly allocated ~196 KB string
    (`'E'.repeat(N-16)` or a `TextDecoder` result) and `prefix` is a
    16-char string we control (see §3).
- After `err = outer()`: `scrub(64, 1)` (a small recursive call) wipes the
  stale stack slots so the inner callee is really unmarked, then a jitter
  allocation `'j'.repeat(r)` with `r = (iter * 2654435761) % 393216` breaks
  the GC phase trap (without jitter the GC always lands on the fiber step
  → no HIT).
- Every iteration creates a **new** `outer` closure via `new Function(...)()`
  so the rope and the fiber are fresh; a shared fiber never hits.
- `err.stack` is read every iteration in a `try/catch`.

With `Error.stackTraceLimit = 2` the GC lands on the last captured frame and
the process **survives**: `computeErrorInfo` is re-entered for the same
`ErrorInstance` while it is materialising the stack string, the rope cell is
converted to a flat string by the inner pass, and the outer pass keeps
resolving the same cell — the confusion described in §3.

### Groom (needed for the leak)

Before the loop:

- 2 rounds × 220 arrays `src.slice(0, 25000)` (`src = new Array(25000).fill(marker)`).
  A `slice` with count 25000 allocates an exact 25000-slot butterfly:
  200008 bytes → rounded to **49 pages = 0x31000** in bmalloc/libpas.
  The arrays are dropped (`keep = null`) so their 49-page butterflies are
  recycled by the rope buffers.
- each round: 24 churn waves of 20000 small objects `{a:j, b:marker}` to push
  the GC, then `window.__ANCHOR = 'A'.repeat(98304)`.

`N = 196608`: the rope length. The flat `StringImpl` allocated by
`JSRopeString::resolveRopeWithFunction` is `20 + N = 196628` bytes → also
**49 pages**. The fiber is `N - 16 = 196592` chars, prefix is 16 chars.

Parameters that worked: `maxiter=4000`, `jitter=393216`, `scrub=64`,
`anchor=98304`, `g=220`, `al=25000`, `waves=24`, `rounds=2`.

HITs happen roughly every 20–200 iterations (jitter dependent). If the leak
returns `0x4545…` or `0x6a6a…` or `0x0` (`BAD-P`), just click again — the
tail of the first recycled block is state dependent.

---

## 2. What the confusion actually does (14.40 source)

This is the part that makes the primitive controllable. Verified against the
14.40 JSC source (`JSString.cpp`, `JSStringInlines.h`, `StringView.h`,
`StringImpl.h`):

1. Outer `JSRopeString::resolveRopeWithFunction` allocates the flat buffer
   `X = StringImpl::tryCreateUninitialized(N)` (49-page block, data at
   `X + 20`), then calls `vm.heap.reportExtraMemoryAllocated(...)`.
2. That triggers a GC **inside** the outer resolve. During finalization the
   same `ErrorInstance` is finalized → re-entrant `computeErrorInfo` →
   `getCalculatedDisplayName` → `displayName->tryGetValue()` → inner
   `resolveRope` on the **same rope**: allocates its own flat `Y`, resolves
   the fibers, and `convertToNonRope(Y)` overwrites the rope cell's
   `m_fiber` with `Y`.
3. Back in the outer resolve: `resolveRopeInternalNoSubstring` reads the
   rope cell *again*:
   - `fiber0()` = `Y` (a `StringImpl*` read as a `JSString*`),
   - `fiber1()` = the real fiber string (the compact fiber fields are not
     cleared by `convertToNonRope`),
   - `length()` = `N`.
4. `resolveToBuffer(fiber0 = fake JSString @ Y, fiber1 = fiber, ...)`:
   `fiber0->isRope()` reads `*(Y + 8)` = `Y.m_data8` = `Y + 20` (aligned),
   so it is "not a rope". Then `fiber0->valueInternal().impl()` is
   `*(StringImpl**)(Y + 8) = Y + 20` — **the content of `Y` is interpreted
   as a `StringImpl`**.
5. Content of `Y` is `prefix (16 bytes) || fiber` (the inner resolve was not
   confused). So the fake `StringImpl` is:

   | offset in content | field | value |
   |---|---|---|
   | `0..3` | `m_refCount` | `u32le(1)` (unused) |
   | `4..7` | `m_length` | **`L` — our `len`** |
   | `8..15` | `m_data8` | **`ptr` — our target address** |
   | `16..19` | `m_hashAndFlags` | **first 4 fiber chars** |
   | `20..` | (real content start) | = fiber[4..] etc. |

6. `StringView view0 = fake impl`:
   - `is8Bit()` = `m_hashAndFlags & (1 << 2)` — i.e. **bit 2 of the first
     fiber byte**. `'E' = 0x45` and `'W' = 0x57` have it; `'A' = 0x41` and
     `0x00` do not (→ 16-bit path → garbage, silent failure).
   - `characters8()` = `m_data8 = ptr`, `length()` = `L`.
7. Two-fiber path in `resolveToBuffer`:
   - `view0.getCharacters(buffer)` → copies **`L` bytes from `ptr`** into
     `buffer[0 .. L)`;
   - `view1.getCharacters(buffer + view0.length())` → copies the real fiber
     (`N - 16` bytes) to `buffer + L` — **not** to `buffer + 16`.
8. The resulting stack frame name (length `N`, stored in the `error.stack`
   string) is therefore:

   ```
   buffer[0 .. N) = mem[ptr .. ptr + L)  ||  fiber[0 .. N - L)
   ```

   with the write going up to `buffer + L + (N - 16)`.

That single formula gives leak, read and write:

- `L = 0` → name = `fiber || 16 uninitialised tail bytes` (leak, §4),
- `L = 16` → name starts with 16 bytes from `ptr` (arbitrary read, §5),
- `L = 16 + DELTA` → `L + (N - 16) = N + DELTA` bytes written into an
  `N`-byte buffer → DELTA bytes overflow past the end (write, §6).

Reading the confused name out of `.stack`: the stack line is
`<name>@<url>:<line>:<col>`, so `lastAt = s.lastIndexOf('@')` (the URL has
no `@`), `nameStart = lastAt - N`, `s.slice(nameStart, nameStart + 16)` is
the first 16 bytes of `buffer` and `s.slice(lastAt - 16, lastAt)` is the
tail window.

In `error.stack` the **whole stack string** is `builder.toString()`, so
character indices in `s` are exact (`nameStart` works because the name is
`N` chars and the following `@` is the last `@`).

---

## 3. The 16-byte prefix (`mkPrefix`)

```js
function mkPrefix(len, ptrBig) {
  return String.fromCharCode.apply(null,
    [1,0,0,0,                          // m_refCount
     len & 255, (len>>>8)&255, (len>>>16)&255, (len>>>24)&255,  // m_length
     ...u64leBig(ptrBig)]);            // m_data8
}
```

Called once per phase and stored in `window.__PREFIX` so the `displayName`
expression in the compiled `outer` function is
`window.__PREFIX + fiber` (a rope; see §2).

`fiber` must be an 8-bit string whose first byte has bit 2 set. Both
`'E'.repeat(N-16)` and `'W'.repeat(N-16)` are fine. For arbitrary bytes use
`new TextDecoder('latin1').decode(u8)` with `u8[0] & 4` set and all bytes
≤ 0xFF (bytes `0x80..0x9F` are windows-1252 and up-convert to 16-bit).

---

## 4. Heap pointer leak (no address needed)

Phase 1: `prefix = mkPrefix(0, 0n)` → `L = 0`, so `view0` copies nothing and
the confused name is `fiber || 16 uninitialised bytes` — the last 16 bytes of
the freshly allocated 49-page `X` buffer (allocator doesn't zero memory).
With the groom (§1) those blocks were previously butterflies of arrays
filled with `marker` pointers, so the tail is:

```
[hi32(P)] [P (8 bytes, LE)] [lo32(P)]
```

and `P = leHexToBig(hex(s.slice(lastAt-16, lastAt)).slice(8, 24))` =
`0x00000010_00xxxxxx`, a JSC heap pointer (the `marker` JSFinalObject cell).

Console (2026-12-21, 07:50:46):

```
P929-HIT1 iter=92 len=196675 lastAt=196674
       w16=10000000404187001000000040418700
P929-LEAKPTR 0x1000874140
```

So 14.40's JSC heap lives at `0x1000_0000_0000 +` with actual cells in the
`0x10007…`–`0x1006…` ranges (see §7), which is why the hard-coded Kraken
chunk guesses (`0x1001b00000`, …) all missed: the heap is mapped sparsely,
you want the leak, not a guess.

---

## 5. Arbitrary read: 16 bytes per HIT

Phase 2: `prefix = mkPrefix(16, P)` (`L = 16`, `ptr = P`). On the next HIT
the confused name is `mem[P .. P+16) || fiber`; read it back:

```js
var lastAt = s.lastIndexOf('@'), nameStart = lastAt - N;
var val = hex(s.slice(nameStart, nameStart + 16));   // 16 bytes at P
```

Console (same run, 07:50:47, `P = 0x1000874140`):

```
P929-PHASE2 prefix=01000000100000004041870010000000
P929-HIT2 iter=148 len=196675 lastAt=196674 nameStart=66
P929-READ-HEX 80bc0000001800000000000000000000
```

(`80bc0000` = structureID 0xbc80 of the marker `JSFinalObject`, rest zero —
matches p930's `P+0` read.)

Notes:

- `setTarget(addr)` = `window.__PREFIX = mkPrefix(16, addr)`. Keep looping
  the same 2-frame loop; target changes take effect on the next HIT. A
  queue of targets gives multiple 16-byte reads per page load (p930 did 7
  reads, p932/933 a full pointer chase: JSArray cell → butterfly → slot0 →
  JSFunction cell → property slot → JSString → `m_fiber` → `StringImpl` →
  data pointer).
- Layout facts used for chasing (all console verified):
  JSArray: `+0` structureID/flags, `+8` `m_butterfly`.
  JSFunction: `+0` header, `+8` butterfly, property slot at `butterfly-16`.
  JSString: `+0` header, `+8` `m_fiber` (StringImpl*).
  `StringImpl`: `+0` refCount, `+4` length, `+8` `m_data8`, `+16` flags,
  data at `+20`.
  JSValue64: Int32 = `0xfffe000000000001`, cells = raw pointer, doubles =
  bits + `2^49`, double-array butterflies = raw doubles.
- HITs are probabilistic; a run keeps the loop alive after each HIT until
  `maxiter`. `BAD-P` (tail = `45…`/`6a…`/`0…`) just means the first HIT
  chose a non-pointer block — click again.

---

## 6. Byte-exact overflow write and the OOB array

Set `prefix = mkPrefix(16 + DELTA, validPtr)` (`L = 16 + DELTA`). Then from
§2 step 7/8:

- `view0` copies `L` bytes from `ptr` into `buffer[0 .. L)`;
- `view1` copies the `N - 16` fiber bytes to `buffer + L`;
- total written = `L + N - 16 = N + DELTA` bytes into the `N`-byte buffer
  of the flat `StringImpl` (allocation = 49 pages = 200704 bytes, `20 + N =
  196628`, so **slack = 4076 bytes**; the next 49-page block starts at
  `X + 0x31000`).

So exactly `DELTA` bytes land at `[X+20+N, X+20+N+DELTA)`:
`DELTA - 4076` bytes into the next block. Content = the last `DELTA` bytes
of the fiber (`fiber[N-16-DELTA .. N-16)`), i.e. fully controlled with a
`TextDecoder` fiber.

Console checks:

- `delta = 13000 / 40000 / 70000` (W fiber): W's up to rel 12288 / 39900 /
  66000, `rel = 70000` still mapped old content (E) → **exactly** `DELTA`
  bytes written, no crash.
- `delta = 4188` (`L = 4204`): writes slack + `112` bytes at the next block
  (`0x00..0x6F`). With a kept slice-array butterfly there, `0x68..0x6F` is
  its `IndexingHeader` (`publicLength` u32, `vectorLength` u32) and
  `butterfly` is `block + 0x70`:

```
P939-HIT1 iter=18 w16=1000000060c17a001000000060c17a00 p=0x10007ac160
P939-KEEP n=200 al=25000
P939-FREED n=100 kept=100
P939-ARMED len=4204 delta=4188 ptr=P fiber=W
P939-ARRAY-HIT idx=140 len=1465341783 hex=0x57575757
P939-KEEPSCAN hit#1 iter=50 hits=1
P939-DONE p939-array-hit
```

The `0x57575757` is the last 8 fiber chars `'WWWWWWWW'`; the array now has
`publicLength = vectorLength = 0x57575757` — an OOB array. `p999.html`
reproduces exactly this.

Feng-shui that made the neighbour land there (p939; `p999`):

1. allocate 200 kept arrays `src.slice(0, 25000)` **before** the groom
   (`src = new Array(25000).fill({k:1})`), then anchor + 2 groom rounds;
2. loop with `makeOuterE`; on `HIT1` validate `P` and free every second kept
   array (`keep[1]=keep[3]=…=null`; block pattern `[keep][free][keep][free]…`,
   so every freed 49-page block is followed by a kept block at `+0x31000`);
3. arm `makeOuterW` + `mkPrefix(16+4188, P)`; at each HIT scan the kept
   arrays for `length !== 25000`.

Pitfalls: (a) allocate the kept arrays **before** the groom — after the
groom the free pool is no longer pointer-filled and `HIT1` returns
`0x4545…`/`0x6a…`/`0x0`; (b) `delta = 4084` only reaches the 8 bytes before
the IndexingHeader (`block+0x00..0x07`, unused) — `4188` is the right value;
(c) free the arrays **after** `HIT1`, not before.

The `TextDecoder` / split-header variant (p944 in our log) writes
`publicLength = 25000 (0x61A8)`, `vectorLength = 0x57575757` by putting
`a8 61 00 00 57 57 57 57` in the last 8 fiber bytes; it is detected with
`arr[25000] !== undefined` (slow path reads up to `vectorLength`).

---

## 7. Heap layout observations on 14.40

- JSC heap window `0x1000_0000_0000 +`: object cells at `0x10007ac160`,
  `0x1000824160`, `0x1000874140`, `0x10008a0170`, `0x10008b0188`,
  `0x1000b84188`, `0x1004938188`, `0x10067e4188`; `StringImpl` (196 KB)
  blocks at `0x1002d80000`, `0x1002e5e000`, `0x1002ed6000`, `0x1002f07000`;
  `ArrayWithDouble` slice butterflies at `0x100029a070`, `0x100039a070`.
  So 14.40 uses a much wider range than the 14.00/14.10 Kraken window
  (`0x1000000000–0x1003000000`): cells & butterflies were seen up to
  `0x10067e…`, large `StringImpl` blocks around `0x1002d…`–`0x1003…`.
- 49-page block (0x31000) layout:
  - `StringImpl`: header at block `+0` (refCount u32, length u32,
    `data8 = block+0x14`, flags at `+0x10`, 8-bit = `0x0c` normally).
  - slice-array butterfly: `IndexingHeader` at block `+0x68`
    (`publicLength` u32, `vectorLength` u32), `butterfly` (slot 0) at
    `block + 0x70`; block stride `0x31000`.
  - allocation is not monotone for butterflies: consecutive kept slices can
    jump to another region (`0x100039a…` → `0x1000900…`), so don't assume a
    fixed stride across arbitrary indices.
- The rope flatten `newImpl` of a HIT is a 49-page `StringImpl` as well;
  its data is at `impl + 20`; `impl` is 4 KB aligned.
- `ArrayWithDouble` (indexingType byte `0x07` in the cell header,
  `ArrayWithContiguous = 0x09`, `ArrayWithInt32 = 0x05`) has raw doubles in
  the butterfly; `JSObject::visitChildren` skips double arrays (`visitElements`
  only scans contiguous/array-storage), LLInt `op_get_by_val` checks only
  `publicLength` for double/contiguous shapes.

---

## 8. What is still open (where we stopped)

`p999` stops right after `ARRAY-HIT` (the process survives, page stays
alive). Continuing *past* the ARRAY-HIT is the open point:

- The corrupted array has `publicLength = vectorLength = 0x57575757`. In our
  next test (p940) we read the array's cell header via two more HITs to get
  `bf` (butterfly address) and then planned to use `OOB[k]` as raw double
  read/write: `OOB[(B - bf)/8]` reads raw memory at `bf + 8k` (slow path
  only needs `vectorLength`; the IndexingHeader layout means
  `OOB[(B-bf)/8]` reads `victim[0]`'s raw JSValue, a raw write via
  `bitsToDouble(addr)` turns `victim[2]` into `victim`).
- **Snag:** the process crashed ~1–2 s after ARRAY-HIT in every run where
  the loop continued (or a setTimeout/churn ran) — both with
  `publicLength=0x57575757` and with the split `publicLength=25000,
  vectorLength=0x57575757`; a control without arming (KEEP + free + groom +
  churn) survives 40 churn rounds. `ArrayWithDouble` is confirmed by reading
  the cell header before arming (`0x00082407` → indexingType `0x07`).
  Dropping the array reference did not help (stale interpreter registers
  keep it alive), and a fresh-frame `setTimeout` churn test did not reach
  its first beacon (p945). So either the Full-GC marking of the corrupted
  array still walks something despite `DoubleShape`, or something else in
  the post-HIT heap state (the orphaned inner flatten `Y` / converted rope
  cell) is involved.
- Ideas to try next: get `bf` **before** arming (2 reads, KEEP[0] is enough,
  p942 did it: `bf=0x100029a070`), keep the corrupted array index known and
  repair its IndexingHeader via a second double array whose butterfly
  pointer is retargeted (its fake IndexingHeader sits in the 'E'-filled
  property region before `bf`, giving huge `publicLength`/`vectorLength`
  for the length check); or do the two post-HIT reads in the **same** GC by
  finalizing several ErrorInstances at once (batch reads) and repair before
  any further GC.

If you have a different way to avoid the post-ARRAY-HIT crash, or want the
raw p9xx probes from our host, ping me — **Discord: `herrheise`**.

---

## 9. Probes in this PR

| Probe | What it does | Expect |
|---|---|---|
| `document/en/ps5/probes/p998.html` | stable 2-frame loop; phase 1 leak, phase 2 read 16 bytes at the leaked pointer | `HIT1 … w16=…` → `LEAKPTR 0x1000…` → `PHASE2` → `HIT2` → `READ-HEX …` → `DONE` (page stays alive). On `BAD-P` click again |
| `document/en/ps5/probes/p999.html` | 200 kept slice arrays + W-fiber overflow `delta=4188` → IndexingHeader → OOB array | `HIT1` → `FREED` → `ARMED` → `ARRAY-HIT idx=… len=1465341783 hex=0x57575757` → `DONE` (page alive). On `BAD-P` click again |

Both are self-contained (same `/beacon/P…` convention as p992/p994/p997),
no dependencies on our host.

---

*Console beacon excerpts above are from the 2026-12-21 session on a retail
PS5 14.40 through the User's Guide WebView (host `10.10.10.234`, beacons
`P929`, `P936`, `P939`).*
