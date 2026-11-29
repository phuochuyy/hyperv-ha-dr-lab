## What & why

<!-- One paragraph: what changes and the reason. -->

Closes #

## How it was tested

- [ ] `pre-commit run --all-files` passes
- [ ] `terraform plan` shows only the expected changes (paste summary)
- [ ] Verified in the lab: automated test or drill, report committed under `docs/`

## Evidence

<!-- Test or drill report (docs/...), result line, relevant command output. No screenshots: the reports are the evidence. -->

## Rollback

<!-- How to undo this change if it misbehaves (terraform destroy -target, snapshot rollback, git revert...). -->

## Checklist

- [ ] No secrets committed (gitleaks clean)
- [ ] Docs / runbooks updated
- [ ] CHANGELOG.md updated under *Unreleased*
