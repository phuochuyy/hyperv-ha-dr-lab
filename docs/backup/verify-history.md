# Restore verification history

Every run of `scripts/restore-verify.sh` adds one row per guest (issue #26,
[ADR-0007](../adr/0007-restore-verification-without-surebackup.md)). *Detection* rows come from
`--prove-detection`: deliberately bad points, which must fail.

| Run | Kind | VM | Restore point | Health check | Boot (heartbeat) | Application | Verdict |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2026-12-02 19:16 | detection: bad points | hq-app01 | 2026-12-02 19:17 | Success | 78 s | - | ❌ FAIL: application check failed: fail 1796214401 hq-app01 URLError: (urlopen error [Errno 111] Connection refused) |
| 2026-12-02 19:16 | detection: bad points | hq-app02 | 2026-12-02 19:17 | Success | - | - | ❌ FAIL: no heartbeat within 240 s (state Running, heartbeat 'No Contact') |
| 2026-12-02 19:16 | positive control | hq-app01 | 2026-12-02 19:32 | Success | 86 s | 92 s | ✅ PASS |
| 2026-12-02 19:16 | positive control | hq-app02 | 2026-12-02 19:32 | Success | 78 s | 85 s | ✅ PASS |
| 2026-12-02 19:43 | verification | hq-app01 | 2026-12-02 19:32 | Success | 78 s | 85 s | ✅ PASS |
| 2026-12-02 19:43 | verification | hq-app02 | 2026-12-02 19:32 | Success | 92 s | 98 s | ✅ PASS |
| 2026-12-02 19:52 | verification | hq-app01 | 2026-12-02 19:32 | Success | 92 s | 98 s | ✅ PASS |
| 2026-12-02 19:52 | verification | hq-app02 | 2026-12-02 19:32 | Success | 84 s | 98 s | ✅ PASS |
<!-- verify-history:rows -->
