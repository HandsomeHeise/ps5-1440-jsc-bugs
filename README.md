# PS5 14.40 — two live JSC bugs

![firmware](https://img.shields.io/badge/firmware-26.08--14.40.00-003791)
![webkit](https://img.shields.io/badge/WebKit-616.1.27.211.1-informational)
![tested](https://img.shields.io/badge/tested-retail%20PS5-brightgreen)
![scope](https://img.shields.io/badge/scope-research%20only-orange)

Two JavaScriptCore memory-safety bugs that **reproduce on a retail PS5 running
firmware 14.40** (26.08-14.40.00) through the User's Guide WebView.

Everything here was probed on the retail console — an emulator or a desktop
WebKit build was never used as the proof. (An ASan build of the public source
tree was used only to find the fault sites.)

> **Not a jailbreak, not an exploit.** Bug 1 is a null-deref crash.
> Bug 2 gives a controlled 48-bit pointer dereference and still needs an
> address leak. That gap is documented below.

> **Update 2026-12-21 - the leak gap is closed (follow-up research, console-verified on 14.40).**
> Same bug 267785, reshaped into a stable 2-frame loop, gives a **heap pointer
> leak**, a repeatable **arbitrary read** (16 bytes per HIT, any mapped
> address), a byte-exact **overflow write** and an **out-of-bounds array**
> (`length = 0x57575757`). Full write-up: [LEAK-TO-ARW.md](LEAK-TO-ARW.md);
> probes: `document/en/ps5/probes/p998.html` (leak + read), `p999.html`
> (overflow -> OOB array) and `p1000.html` (full chain -> **arbitrary
> read/write** via a fake Float64Array).
> Working on this too and want to compare notes? Discord: **`herrheise`**.

---

## TL;DR

| # | Bug | Upstream fix | Class | On 14.40 |
|---|---|---|---|---|
| 1 | `ProxyObject::isHandlerTrapsCacheValid` null deref | [bug 323085](https://bugs.webkit.org/show_bug.cgi?id=323085) / `731652af` (2026-09-01) | null-deref (crash only) | **live** — dies after `P994-START` |
| 2 | `ErrorInstance::computeErrorInfo` GC re-entrancy | [bug 267785](https://bugs.webkit.org/show_bug.cgi?id=267785) / `00592216a6` (2024-03-16) | UAF → controlled 48-bit deref | **live** — dies after `P992-ERRMADE` |

JIT (DFG/FTL), WebGL, WebAudio, WebAssembly are all off on the console; neither
bug needs them — both are interpreter-level (bug 2) or plain JS (bug 1).

→ **Detailed guide: [GUIDE.md](GUIDE.md)** — mechanism, trigger walkthrough,
controlled-pointer data, verify steps. Raw console beacons: [EVIDENCE.md](EVIDENCE.md).

---

## Why this is interesting

- **14.40 in the wild got the 14.00-era WebKit bugs fixed.** The two userland
  primitives used by the public 14.00/14.10 research — FontFace `load()` UAF
  and Canvas `getContext()` reentrancy — do **not** fire on 14.40 (both were
  re-tested here: FontFace reclaim clean, Canvas `same=true`).
- **The post-Aug-2026 JSC fixes are not in 14.40.** Bug 1 is fixed upstream on
  2026-09-01 and still fires; bug 2 was fixed in 2024 and still fires.
- **Bug 2 gives a controlled dereference**: bytes 8..13 of the 8-bit stack
  string become a 48-bit pointer that `JSRopeString::resolveToBuffer` reads
  from. Point it at a mapped address and the stack string returns those bytes.

## What is missing

> **Update 2026-12-21:** the address leak is solved and the deref is turned into
> arbitrary read + byte-exact overflow + an OOB array - see
> [LEAK-TO-ARW.md](LEAK-TO-ARW.md) and probes `p998` / `p999`. The text below
> is the original pre-leak state, kept for history.

An address — one heap pointer to aim the deref at. Tried and dead on 14.40:

- the 10 JSC heap-chunk addresses hard-coded by the 14.00/14.10 Kraken chain
  (`0x1001b00000`, `0x1000100000`, …);
- ten in-window guesses `0x1001000000` … `0x1002000000`.

Every one killed the page; 14.40's heap layout differs. No leak candidate
surfaced either (uninitialised-read candidates checked and ruled out).

**If you have a 14.40 heap pointer / chunk address / pointer dump — open an
issue.**

---

## Repository layout

```
document/en/ps5/index.html    the menu/guide page served to the PS5
document/en/ps5/probes/       p992 (bug 2), p994 (bug 1), p997 (control),
                              p998 (leak + arbitrary read), p999 (overflow -> OOB array),
                              p1000 (full chain -> arbitrary read/write)
serve.py                      HTTPS + DNS server for the PS5 User's Guide
GUIDE.md                      detailed mechanism / walkthrough / verification
EVIDENCE.md                   raw console beacon logs
LEAK-TO-ARW.md                follow-up: stable trigger, heap leak, arbitrary
                              read, byte-exact overflow, OOB array (2026-12-21)
```

## Testing on your PS5

1. PC on the same LAN as the PS5.
2. `sudo python3 serve.py` — serves this folder on HTTPS:443 with a self-signed
   cert and answers DNS for `manuals.playstation.net` with the PC's LAN IP.
3. PS5: **Settings → Network → Set Up Internet Connection → your network →
   Options → Advanced Settings → DNS Settings → Manual** — primary = PC IP,
   secondary `0.0.0.0`.
4. PS5: **Settings → Guide & Tips, Health & Safety, and Other Information →
   User's Guide**. Accept the certificate prompt.
5. Press the buttons:

   | probe | 14.40 (unpatched) | if the fix is present |
   |---|---|---|
   | **p992** — ErrorInstance | dies after `P992-ERRMADE` | `P992-STACK len=…` |
   | **p997** — control (safe) | `P997-STILL ALIVE` → `P997-DONE` | same |
   | **p994** — Proxy | dies after `P994-START` | `P994-AFTER no crash` |

Beacons are printed in the server console (`/beacon/P...`).

> The PS5's "not enough free system memory" dialog is the generic WebContent
> crash banner — not an OOM indication for these tiny probes; the p997 control
> covers that.

---

## References

- WebKit bug 323085 / fix `731652af` — Proxy handler-traps cache.
- WebKit bug 267785 / fix `00592216a6` — `ErrorInstance::computeErrorInfo`.
- JSC heap chunk list tried: from the public 14.00/14.10 research (Kraken
  chain, `arw.js`).

## Contact

Follow-up research (leak + arbitrary read + overflow): Discord **`herrheise`**
(GitHub [HandsomeHeise](https://github.com/HandsomeHeise)).

## Disclaimer

For research on your own hardware. No kernel exploit, no payload, no
firmware modification.
