# Capacity run: ab-disk

193 samples over 32 min. Guardrail: swap <= 50% and PSI full avg10 < 10.0% (docs/host/memory.md).

| Metric | Value | Check |
| --- | --- | --- |
| Host RAM | 23806 MB | |
| Peak guest RAM allocated | 29184 MB (1.23x RAM) | |
| Lowest MemAvailable | 225 MB | |
| Peak swap used | 5225 / 8191 MB (63.8%) | FAIL |
| Swapped in / out during the run | 703 / 1821 MB | |
| Max PSI memory some / full (avg10) | 2.38% / 2.38% | PASS |
| Peak KSM savings | 6749 MB | |
| Peak zram RAM use | 0 MB | |
| RAM reclaimed by ballooning (max) | 3584 MB | |

| VMID | VM | Allocated | Lowest balloon | Peak used (host view) |
| --- | --- | --- | --- | --- |
| 101 | hq-fw01 | 1024 MB | 1024 MB | 1031 MB |
| 102 | br-fw01 | 1024 MB | 1024 MB | 1008 MB |
| 201 | hq-dc01 | 2048 MB | 2048 MB | 2032 MB |
| 202 | br-dc01 | 2048 MB | 2048 MB | 2032 MB |
| 211 | hq-fs01 | 2048 MB | 1536 MB | 1865 MB |
| 221 | hq-lnx01 | 1024 MB | 512 MB | 420 MB |
| 231 | br-cl01 | 3072 MB | 2048 MB | 3004 MB |
| 301 | hq-hv01 | 4096 MB | 4096 MB | 3801 MB |
| 302 | hq-hv02 | 4096 MB | 4096 MB | 4034 MB |
| 311 | hq-san01 | 1024 MB | 1024 MB | 522 MB |
| 321 | hq-bkp01 | 6144 MB | 5120 MB | 5973 MB |
| 322 | hq-bkr01 | 1536 MB | 1024 MB | 861 MB |

Verdict: **FAIL**

## Workload

Profile `full`, started cold at 2026-12-01T15:58:56+07:00.
Host swap devices (name, priority): /dev/dm-0 -1. vm.swappiness 60.

| Step | Duration | Result |
| --- | --- | --- |
| start profile full | 35 s | PASS |
| boot storm until ready | 915 s | PASS |
| cluster-report | 5 s | PASS |
| backup-restore-test | 1013 s | PASS |
