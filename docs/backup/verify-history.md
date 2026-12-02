# Restore verification history

Every run of `scripts/restore-verify.sh` adds one row per guest (issue #26,
[ADR-0007](../adr/0007-restore-verification-without-surebackup.md)). *Detection* rows come from
`--prove-detection`: deliberately bad points, which must fail.

| Run | Kind | VM | Restore point | Health check | Boot (heartbeat) | Application | Verdict |
| --- | --- | --- | --- | --- | --- | --- | --- |
<!-- verify-history:rows -->
