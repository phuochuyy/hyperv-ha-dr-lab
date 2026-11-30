#!/usr/bin/env python3
"""Cluster validation report: the result of every Test-Cluster test that the failover_cluster role
ran before it created the cluster, plus the live state of the cluster. Writes Markdown.

The HTML report stays on the first node (C:\\Windows\\Cluster\\Reports); this script reads it over
WinRM, so the evidence in the repo is the parsed result, not 600 KB of node inventory.

Usage: report.py <report.md>       (scripts/cluster-report.sh)
"""
import datetime
import html
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))
from remote import Win  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
NODE = ("hq-hv01", "172.16.20.31")
CLUSTER = "hq-hvc01"
REPORT = r"C:\Windows\Cluster\Reports\hq-hvc01-validation.htm"
CATEGORIES = ["Hyper-V Configuration", "Inventory", "Network", "Storage", "System Configuration"]
RESULT = r"(Success|Warning|Failed|Canceled|Not Applicable)"

# No -Cluster <name>: over WinRM it returns nothing, silently, on a node that does not own the
# core cluster group (role failover_cluster, pitfall 7). The local cluster service answers on either node.
STATE = r"""
$q = Get-ClusterQuorum
$csv = Get-ClusterSharedVolume -Name CSV
@{
  nodes = @(Get-ClusterNode | ForEach-Object { "$($_.Name) $($_.State)" })
  quorum = "$($q.QuorumType), witness $($q.QuorumResource)"
  csv = "$($csv.State) at $($csv.SharedVolumeInfo.FriendlyVolumeName), owner $($csv.OwnerNode)"
  networks = @(Get-ClusterNetwork | Sort-Object Name | ForEach-Object { "$($_.Name) $($_.Address)/$($_.AddressMask) role $([int]$_.Role) $($_.State)" })
  ip = @(Get-ClusterResource | Where-Object ResourceType -eq 'IP Address' | ForEach-Object { "$(($_ | Get-ClusterParameter Address).Value) $($_.State)" })
  created = (Get-Item '%R%').LastWriteTime.ToString('yyyy-MM-dd HH:mm')
} | ConvertTo-Json -Compress
"""


def main(report_file: str) -> int:
    w = Win(*NODE, timeout=300)
    raw = w.ps(f"Get-Content '{REPORT}' -Raw")
    text = html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", raw)))
    # The summary section: "<Category> Name Result Description <test> <result> <test> <result> ..."
    results = {}
    for i, cat in enumerate(CATEGORIES):
        start = text.index(f"{cat} Name Result Description ") + len(cat) + len(" Name Result Description ")
        end = text.index(f"{CATEGORIES[i + 1]} Name Result Description ") if i + 1 < len(CATEGORIES) else text.index("Overall Result")
        results[cat] = re.findall(rf"(.+?) {RESULT}(?: |$)", text[start:end].strip() + " ")
    summary = dict(re.findall(rf"({'|'.join(map(re.escape, CATEGORIES))}) {RESULT}",
                              text[text.index("Results by Category"):text.index("Hyper-V Configuration Name Result")]))
    # Cluster cmdlets on hq-hv01 reach the cluster name without a second hop while hq-hv01 owns
    # the cluster's core resources (from hq-hv02 over WinRM they need become: double hop).
    state = json.loads(w.ps(STATE.replace("%C%", CLUSTER).replace("%R%", REPORT)))

    failed = [c for c, r in summary.items() if r not in ("Success", "Warning")]
    commit = subprocess.run(["git", "-C", HERE, "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    with open(report_file, "w") as fh:
        fh.write("# Cluster validation report\n\n")
        fh.write(f"`Test-Cluster` on hq-hv01 and hq-hv02, run by the `failover_cluster` role before it created {CLUSTER} "
                 "(the role stops if any category fails). Parsed from the full HTML report, which stays on hq-hv01 "
                 f"at `{REPORT}`.\n\n")
        fh.write(f"- Validation run: {state['created']} (node time) - report generated "
                 f"{datetime.datetime.now().astimezone():%Y-%m-%d %H:%M %Z} at commit `{commit}`\n")
        fh.write(f"- Result: **{'no failed category' if not failed else 'FAILED: ' + ', '.join(failed)}** - "
                 + ", ".join(f"{c}: {r}" for c, r in summary.items()) + "\n\n")
        fh.write("## Tests\n\n| Category | Test | Result |\n| --- | --- | --- |\n")
        for cat, tests in results.items():
            for name, res in tests:
                icon = {"Success": "✅", "Warning": "⚠️"}.get(res, "❌")
                fh.write(f"| {cat} | {name.strip()} | {icon} {res} |\n")
        warn = re.search(r"Validate Software Update Levels Description: .*?Back to Summary", text)
        if warn:
            fh.write("\n## Warnings\n\n- *Validate Software Update Levels*: the nodes are evaluation images that "
                     "are not patched in this lab, so the test lists missing cumulative updates. Patching (for example "
                     "cluster-aware updating) is out of scope here; a warning does not make a cluster unsupported.\n")
        fh.write(f"\n## Cluster state now\n\n- Nodes: {', '.join(state['nodes'])}\n- Address: {', '.join(state['ip'])}\n"
                 f"- Quorum: {state['quorum']}\n- CSV: {state['csv']}\n- Networks:\n")
        for n in state["networks"]:
            fh.write(f"  - {n}\n")
    print(f"--- validation: {summary} - report: {report_file}")
    # An empty live state means the query did not reach the cluster: that is a failure, not a report.
    blind = not state.get("nodes") or not state.get("networks")
    if blind:
        print("--- live cluster state is empty: the cluster cmdlets returned nothing", file=sys.stderr)
    return 1 if failed or blind else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
