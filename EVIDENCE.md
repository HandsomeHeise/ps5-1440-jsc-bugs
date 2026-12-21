# Evidence — raw console beacons (retail PS5, firmware 14.40)

All beacons below come from the PS5's User's Guide WebView hitting
`/beacon/P...` on the LAN host. Times are CST, 2026-12-20.

## Bug 2 — p992 ErrorInstance::computeErrorInfo GC re-entrancy

run 1–2 (18:30):

```
18:30:59 P992-START p992
18:30:59 P992-ERRMADE made
18:31:01 P992-START p992
18:31:01 P992-ERRMADE made
```

run 3–4 (21:55, updated upstream-form probe):

```
21:55:12 P992-START p992
21:55:12 P992-ERRMADE made
21:55:33 P992-START p992
21:55:34 P992-ERRMADE made
```

and the repo-guide run (2026-12-20 ~23:59) — 5 consecutive runs all stop the
same way:

```
[BEACON] /beacon/P992-START%20p992
[BEACON] /beacon/P992-ERRMADE%20made
(no P992-STACK)
```

`:err.stack` read never returns. Page dies; the console shows the generic
WebContent crash banner.

### Control — p997 (same 100 MB rope, no `.stack` read)

```
21:57:23 P997-START p997
21:57:23 P997-ERRMADE made (no stack read)
21:57:25 P997-STILL ALIVE 2s later
21:57:25 P997-DONE p997-complete
```

Survives → the death is tied to the stack materialisation, not the ~100 MB of
strings.

## Bug 1 — p994 Proxy handler-traps-cache null deref

18:31 and repo-guide run:

```
18:31:05 P994-START p994
18:31:07 P994-START p994
```

```
[BEACON] /beacon/P994-START%20p994
(no P994-AFTER)
```

Page dies at `proxy.foo`.

## Related negative results (same console, same day)

- FontFace `load()` reclaim probe → `P563-ALL-CLEAN-104` (no leak; fixed on 14.40).
- Canvas `getContext()` reentrancy probe → `P553-TRIGGER same=true` → patched.
- p997 control (above) → survived.
