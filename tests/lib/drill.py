"""Shared scaffolding for the DR drills (issue #9): Veeam PowerShell, a timeline, checks and the report.

Every drill records events on a timeline (seconds from the start), checks with PASS/FAIL, and
the two numbers DR is judged by:
- RTO: from the moment the failure happens (or is declared) to the service verified as back;
- RPO: how much data the restore loses, i.e. the age of the restore point used at failure time.

The report ends with a machine-readable summary line that `tests/dr/summary.py` collects into
the table in the README.
"""
import datetime
import json
import os
import subprocess
import time

from remote import Win

PWSH = r"C:\Program Files\PowerShell\7\pwsh.exe"
BKP = {"name": "hq-bkp01", "ip": "172.16.20.51"}
HERE = os.path.dirname(os.path.abspath(__file__))
SUMMARY_TAG = "<!-- dr-summary:"


def veeam(win: Win, body: str) -> dict:
    """Run a Veeam PowerShell 7 snippet on the backup server; its 'key=value' lines come back as a dict."""
    script = (f"& '{PWSH}' -NoProfile -Command {{ $ErrorActionPreference = 'Stop'; "
              "Import-Module Veeam.Backup.PowerShell -WarningAction SilentlyContinue; "
              "Connect-VBRServer -Server localhost -ForceAcceptTlsCertificate | Out-Null; " + body + " }")
    out = win.ps(script)
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)


def agent_backup(win: Win, job: str) -> dict:
    """Run a Veeam Agent job now and wait: result, seconds, and the new restore point's time."""
    return veeam(win, f"$j = Get-VBRComputerBackupJob | Where-Object Name -eq '{job}'; "
                      "Start-VBRComputerBackupJob -Job $j | Out-Null; "
                      f"$s = Get-VBRComputerBackupJobSession | Where-Object Name -eq '{job}' | Sort-Object CreationTime | Select-Object -Last 1; "
                      "\"result=$($s.Result)\"; \"seconds=$([int]($s.EndTime - $s.CreationTime).TotalSeconds)\"; "
                      f"$rp = Get-VBRRestorePoint -Backup (Get-VBRBackup | Where-Object Name -like '{job}*') | Sort-Object CreationTime | Select-Object -Last 1; "
                      "\"point=$($rp.CreationTime.ToUniversalTime().ToString('o'))\"; \"point_id=$($rp.Id)\"")


def age_s(point_iso: str, at: float | None = None) -> float:
    """Seconds between a restore point (ISO 8601, UTC) and `at` (epoch, default now)."""
    point = datetime.datetime.fromisoformat(point_iso.replace("Z", "+00:00"))
    return (at or time.time()) - point.timestamp()


class Drill:
    def __init__(self, name: str, title: str, scenario: str):
        self.name, self.title, self.scenario = name, title, scenario
        self.rows, self.events, self.failures = [], [], 0
        self.t0 = time.time()
        self.rto_s = self.rpo_s = None
        self.notes: list[str] = []

    def event(self, text: str) -> None:
        self.events.append((time.time() - self.t0, text))
        print(f"--- [{time.time() - self.t0:4.0f}s] {text}", flush=True)

    def check(self, ok: bool, check: str, observed: str) -> bool:
        self.failures += not ok
        self.rows.append((ok, check, observed))
        print(f"    [{'PASS' if ok else 'FAIL'}] {check} - {observed}", flush=True)
        return ok

    def write(self, report_file: str) -> int:
        commit = subprocess.run(["git", "-C", HERE, "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
        if subprocess.run(["git", "-C", HERE, "status", "--porcelain", "--untracked-files=no", "--", ":/", ":(top,exclude)docs",
                           ":(top,exclude)README.md"], capture_output=True, text=True).stdout.strip():
            commit += " (dirty - uncommitted changes)"
        passed = len(self.rows) - self.failures
        run_at = datetime.datetime.now().astimezone()
        fmt = lambda s: "n/a" if s is None else f"{s:.0f} s"  # noqa: E731
        with open(report_file, "w") as fh:
            fh.write(f"# DR drill: {self.title}\n\n{self.scenario}\n\n")
            fh.write(f"- Run: {run_at:%Y-%m-%d %H:%M %Z} - commit `{commit}` - `scripts/dr-drill.sh {self.name}`\n")
            fh.write(f"- Result: **{passed}/{len(self.rows)} passed** in {time.time() - self.t0:.0f} s\n")
            fh.write(f"- **RTO: {fmt(self.rto_s)}** - **RPO: {fmt(self.rpo_s)}**\n")
            for note in self.notes:
                fh.write(f"- {note}\n")
            fh.write("\n## Timeline\n\n| Time | Event |\n| --- | --- |\n")
            for t, text in self.events:
                fh.write(f"| {t:.0f} s | {text} |\n")
            fh.write("\n## Checks\n\n| | Check | Observed |\n| --- | --- | --- |\n")
            for ok, check, observed in self.rows:
                fh.write(f"| {'✅' if ok else '❌'} | {check} | {' '.join(observed.replace('|', '/').split())} |\n")
            summary = {"drill": self.name, "title": self.title, "passed": passed, "total": len(self.rows),
                       "rto_s": None if self.rto_s is None else round(self.rto_s),
                       "rpo_s": None if self.rpo_s is None else round(self.rpo_s), "run": f"{run_at:%Y-%m-%d}"}
            fh.write(f"\n{SUMMARY_TAG} {json.dumps(summary)} -->\n")
        print(f"--- {passed}/{len(self.rows)} passed - RTO {fmt(self.rto_s)}, RPO {fmt(self.rpo_s)} - report: {report_file}")
        return 1 if self.failures else 0
