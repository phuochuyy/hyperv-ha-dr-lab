#!/usr/bin/env python3
"""Collect the DR drill reports' summary lines into the RTO/RPO table of the README.

Each report (docs/dr/<drill>-report.md) ends with `<!-- dr-summary: {json} -->`. The table is
written between the README's `<!-- dr-table:start -->` and `<!-- dr-table:end -->` markers.

Usage: summary.py <docs/dr> <README.md>
"""
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))
from drill import SUMMARY_TAG  # noqa: E402

ORDER = ["files", "ransomware", "offsite", "dc"]
TARGETS = {  # what the business was promised (docs/dr/README.md); measured values are checked against them in the drills
    "files": ("15 min", "24 h"),
    "ransomware": ("1 h", "24 h"),
    "offsite": ("1 h", "24 h + copy lag"),
    "dc": ("1 h", "AD data 0, image 24 h"),
}


def fmt(seconds: int | None) -> str:
    if seconds is None:
        return "n/a"
    return f"{seconds} s" if seconds < 120 else f"{seconds // 60} min {seconds % 60:02d} s"


def main(dr_dir: str, readme: str) -> int:
    rows = {}
    for path in glob.glob(os.path.join(dr_dir, "*-report.md")):
        with open(path) as fh:
            m = re.search(re.escape(SUMMARY_TAG) + r"\s*(\{.*\})\s*-->", fh.read())
        if m:
            s = json.loads(m.group(1))
            rows[s["drill"]] = (s, os.path.basename(path))
    lines = ["| Drill | Result | RTO measured (target) | RPO measured (target) | Run |", "| --- | --- | --- | --- | --- |"]
    for name in ORDER:
        if name not in rows:
            continue
        s, file = rows[name]
        ok = "✅" if s["passed"] == s["total"] else "❌"
        rto_t, rpo_t = TARGETS.get(name, ("-", "-"))
        lines.append(f"| [{s['title']}](docs/dr/{file}) | {ok} {s['passed']}/{s['total']} | {fmt(s['rto_s'])} ({rto_t}) "
                     f"| {fmt(s['rpo_s'])} ({rpo_t}) | {s['run']} |")
    with open(readme) as fh:
        text = fh.read()
    start, end = "<!-- dr-table:start -->", "<!-- dr-table:end -->"
    if start not in text or end not in text:
        print(f"{readme}: no {start} / {end} markers", file=sys.stderr)
        return 1
    head, rest = text.split(start, 1)
    tail = rest.split(end, 1)[1]
    with open(readme, "w") as fh:
        fh.write(head + start + "\n\n" + "\n".join(lines) + "\n\n" + end + tail)
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    sys.exit(main(*sys.argv[1:]))
