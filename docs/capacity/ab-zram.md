# Capacity run: ab-zram

349 samples over 59 min. Guardrail: disk swap <= 50% and PSI full avg10 < 10.0% (docs/host/memory.md).

| Metric | Value | Check |
| --- | --- | --- |
| Host RAM | 23806 MB | |
| Peak guest RAM allocated | 29184 MB (1.23x RAM) | |
| Lowest MemAvailable | 140 MB | |
| Peak swap on disk | 2478 / 8191 MB (30.3%) | PASS |
| Peak swap, all devices (disk + zram) | 6507 / 12287 MB (53.0%) | |
| Swapped in / out during the run | 1390 / 3213 MB | |
| Max PSI memory some / full (avg10) | 5.57% / 5.38% | PASS |
| Peak KSM savings | 8018 MB | |
| Peak zram RAM use | 1006 MB | |
| RAM reclaimed by ballooning (max) | 3584 MB | |

| VMID | VM | Allocated | Lowest balloon | Peak used (host view) |
| --- | --- | --- | --- | --- |
| 101 | hq-fw01 | 1024 MB | 1024 MB | 1031 MB |
| 102 | br-fw01 | 1024 MB | 1024 MB | 1024 MB |
| 201 | hq-dc01 | 2048 MB | 2048 MB | 2047 MB |
| 202 | br-dc01 | 2048 MB | 2048 MB | 2032 MB |
| 211 | hq-fs01 | 2048 MB | 1536 MB | 1778 MB |
| 221 | hq-lnx01 | 1024 MB | 512 MB | 413 MB |
| 231 | br-cl01 | 3072 MB | 2048 MB | 2943 MB |
| 301 | hq-hv01 | 4096 MB | 4096 MB | 3934 MB |
| 302 | hq-hv02 | 4096 MB | 4096 MB | 4015 MB |
| 311 | hq-san01 | 1024 MB | 1024 MB | 523 MB |
| 321 | hq-bkp01 | 6144 MB | 5120 MB | 5977 MB |
| 322 | hq-bkr01 | 1536 MB | 1024 MB | 870 MB |

Verdict: **PASS**

## Workload

Profile `full`, started cold at 2026-12-01T16:36:37+07:00.
Host swap devices (name, priority): /dev/dm-0 -1, /dev/zram0 100. vm.swappiness 100.

| Step | Duration | Result |
| --- | --- | --- |
| start profile full | 35 s | PASS |
| boot storm until ready | 932 s | PASS |
| cluster-report | 4 s | PASS |
| backup-restore-test | 2588 s | FAIL |
