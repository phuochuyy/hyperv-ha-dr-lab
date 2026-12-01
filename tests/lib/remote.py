"""(From the companion repo enterprise-ad-network-lab, tests/lib.) Remote execution helpers shared by the lab tests and drills: PowerShell over WinRM, SSH.

Credentials come from ~/.config/lab/secrets.json and the lab key ~/.config/lab/id_ed25519;
host keys are kept in ~/.config/lab/known_hosts, as for Ansible.
"""
import json
import os
import shlex
import socket
import subprocess
import tempfile
import time

import winrm

SECRETS = os.path.expanduser("~/.config/lab/secrets.json")
KEY = os.path.expanduser("~/.config/lab/id_ed25519")
SSH = ["ssh", "-o", "StrictHostKeyChecking=accept-new", "-o",
       f"UserKnownHostsFile={os.path.expanduser('~/.config/lab/known_hosts')}",
       "-o", "ConnectTimeout=15", "-o", "ControlMaster=no", "-o", "LogLevel=ERROR"]


def secrets() -> dict:
    with open(SECRETS) as fh:
        return json.load(fh)


# Hosts outside the domain (ADR-0004: the backup server must not fall with the domain it protects).
WORKGROUP = {"hq-bkp01"}


class Win:
    """PowerShell on a Windows host, WinRM HTTPS + NTLM: as the domain Administrator on domain members
    (Windows LAPS owns their local Administrator, enterprise-ad-network-lab #33), as the local one on
    the WORKGROUP hosts."""

    def __init__(self, name: str, ip: str, timeout: int = 120):
        self.name, self.ip = name, ip
        user = "Administrator" if name in WORKGROUP else "CORP\\Administrator"
        self.session = winrm.Session(f"https://{ip}:5986/wsman", auth=(user, secrets()["admin_password"]),
                                     transport="ntlm", server_cert_validation="ignore",
                                     operation_timeout_sec=timeout, read_timeout_sec=timeout + 30)

    def ps(self, script: str) -> str:
        r = self.session.run_ps(script)
        if r.status_code:
            raise RuntimeError(f"{self.name}: {r.std_err.decode(errors='replace')[-400:]}")
        return r.std_out.decode(errors="replace").strip()


def ssh_key(ip: str, command: str, user: str = "ansible", timeout: int = 300) -> tuple[int, str]:
    """As an automation account with the lab key (ansible on Linux, root on OPNsense)."""
    r = subprocess.run([*SSH, "-i", KEY, "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", f"{user}@{ip}", command],
                       capture_output=True, text=True, timeout=timeout)
    return r.returncode, (r.stdout + r.stderr).strip()


def ssh_password(ip: str, user: str, password: str, script: str, timeout: int = 300) -> tuple[int, str]:
    """As a domain user with the AD password only: no key, no agent, no Kerberos from here.
    The script runs under bash; the first line of its stdin is the password (for sudo)."""
    env = {k: v for k, v in os.environ.items() if k != "SSH_AUTH_SOCK"}
    with tempfile.TemporaryDirectory(prefix="askpass-") as d:
        askpass = os.path.join(d, "askpass.sh")
        with open(askpass, "w") as fh:
            fh.write('#!/bin/sh\nprintf \'%s\\n\' "$LAB_PW"\n')
        os.chmod(askpass, 0o700)
        env.update(SSH_ASKPASS=askpass, SSH_ASKPASS_REQUIRE="force", LAB_PW=password)
        r = subprocess.run([*SSH, "-o", "PubkeyAuthentication=no", "-o", "GSSAPIAuthentication=no",
                            "-o", "PreferredAuthentications=password", "-o", "NumberOfPasswordPrompts=1",
                            f"{user}@{ip}", f"bash -c {shlex.quote(script)}"],
                           input=password + "\n", capture_output=True, text=True, timeout=timeout, env=env)
    return r.returncode, (r.stdout + r.stderr).strip()


def wait_port(ip: str, port: int, timeout: float = 900) -> float:
    """Seconds until ip:port accepts a TCP connection."""
    start = time.time()
    while time.time() - start < timeout:
        try:
            with socket.create_connection((ip, port), timeout=3):
                return time.time() - start
        except OSError:
            time.sleep(5)
    raise TimeoutError(f"{ip}:{port} not reachable after {timeout:.0f}s")
