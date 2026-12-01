# Host memory during the release check

500 samples over 84 min. Guardrail: disk swap <= 50% and PSI full avg10 < 10.0% (docs/host/memory.md).

| Metric | Value | Check |
| --- | --- | --- |
| Host RAM | 23806 MB | |
| Peak guest RAM allocated | 22016 MB (0.92x RAM) | |
| Lowest MemAvailable | 2110 MB | |
| Peak swap on disk | 0 / 8191 MB (0.0%) | PASS |
| Peak swap, all devices (disk + zram) | 2152 / 12287 MB (17.5%) | |
| Swapped in / out during the run | 418 / 61 MB | |
| Max PSI memory some / full (avg10) | 3.25% / 3.25% | PASS |
| Peak KSM savings | 8096 MB | |
| Peak zram RAM use | 758 MB | |
| RAM reclaimed by ballooning (max) | 1024 MB | |

| VMID | VM | Allocated | Lowest balloon | Peak used (host view) |
| --- | --- | --- | --- | --- |
| 101 | hq-fw01 | 1024 MB | 1024 MB | 459 MB |
| 102 | br-fw01 | 1024 MB | 1024 MB | 975 MB |
| 201 | hq-dc01 | 2048 MB | 2048 MB | 2032 MB |
| 202 | br-dc01 | 2048 MB | 2048 MB | 2005 MB |
| 211 | hq-fs01 | 2048 MB | 1536 MB | 2033 MB |
| 301 | hq-hv01 | 4096 MB | 4096 MB | 4054 MB |
| 302 | hq-hv02 | 4096 MB | 4096 MB | 3501 MB |
| 311 | hq-san01 | 1024 MB | 1024 MB | 806 MB |
| 321 | hq-bkp01 | 6144 MB | 6144 MB | 6141 MB |
| 322 | hq-bkr01 | 1536 MB | 1024 MB | 874 MB |

Verdict: **PASS**
