# Working agreement

Even as a one-person lab, changes follow the same flow a team would use, the same as in the
companion repo [enterprise-ad-network-lab](https://github.com/phuochuyy/enterprise-ad-network-lab).

## Branches

`main` is protected: no direct pushes; a PR and green CI are required.

| Prefix | Use |
| --- | --- |
| `feat/` | new capability (`feat/failover-cluster`) |
| `fix/` | correct broken behaviour |
| `docs/` | documentation only |
| `chore/` / `ci/` | tooling, repo hygiene, pipelines |

## Commits - [Conventional Commits](https://www.conventionalcommits.org/)

```text
<type>(<scope>): <imperative summary, <= 72 chars>

<body: what and why, wrapped at 72>

Refs: #<issue>
```

Scopes: `iac`, `hyperv`, `storage`, `cluster`, `backup`, `dr`, `docs`, `ci`.

## Pull requests

- One issue per PR, with `Closes #n` in the description.
- Anything that touches the lab is proven by an **automated test or drill** that runs against the
  live lab and commits its report under `docs/`. Screenshots are not evidence.
- Squash-merge: the PR title becomes the commit on `main`.

## Releases

SemVer tags at the end of each milestone, with `CHANGELOG.md` updated. The release check's log and
reports are attached as release assets.
