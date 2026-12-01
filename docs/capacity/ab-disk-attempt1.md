# Capacity run: ab-disk

191 samples over 32 min. Guardrail: swap <= 50% and PSI full avg10 < 10.0% (docs/host/memory.md).

| Metric | Value | Check |
| --- | --- | --- |
| Host RAM | 23806 MB | |
| Peak guest RAM allocated | 29184 MB (1.23x RAM) | |
| Lowest MemAvailable | 131 MB | |
| Peak swap used | 6558 / 8191 MB (80.1%) | FAIL |
| Swapped in / out during the run | 1109 / 2478 MB | |
| Max PSI memory some / full (avg10) | 2.92% / 2.92% | PASS |
| Peak KSM savings | 6685 MB | |
| Peak zram RAM use | 0 MB | |
| RAM reclaimed by ballooning (max) | 3584 MB | |

| VMID | VM | Allocated | Lowest balloon | Peak used (host view) |
| --- | --- | --- | --- | --- |
| 101 | hq-fw01 | 1024 MB | 1024 MB | 1034 MB |
| 102 | br-fw01 | 1024 MB | 1024 MB | 1031 MB |
| 201 | hq-dc01 | 2048 MB | 2048 MB | 2031 MB |
| 202 | br-dc01 | 2048 MB | 2048 MB | 2032 MB |
| 211 | hq-fs01 | 2048 MB | 1536 MB | 1951 MB |
| 221 | hq-lnx01 | 1024 MB | 512 MB | 440 MB |
| 231 | br-cl01 | 3072 MB | 2048 MB | 2987 MB |
| 301 | hq-hv01 | 4096 MB | 4096 MB | 3958 MB |
| 302 | hq-hv02 | 4096 MB | 4096 MB | 4031 MB |
| 311 | hq-san01 | 1024 MB | 1024 MB | 529 MB |
| 321 | hq-bkp01 | 6144 MB | 5120 MB | 5944 MB |
| 322 | hq-bkr01 | 1536 MB | 1024 MB | 866 MB |

Verdict: **FAIL**

## Workload

Profile `full`, started cold at .
Host swap devices (name, priority): /dev/dm-0 -1. vm.swappiness 60.

| Step | Duration | Result |
| --- | --- | --- |
| start profile full | 38 s | PASS |
| boot storm until ready | 939 s | PASS |
| cluster-report | 5 s | PASS |
| backup-restore-test | 974 s | FAIL |
