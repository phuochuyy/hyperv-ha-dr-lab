#!/usr/bin/python3
"""Publish the guest's application health to the Hyper-V host through KVP (issue #26).

Every INTERVAL seconds: GET the local health page, then set the KVP item GuestHealth in the
guest pool (/var/lib/hyperv/.kvp_pool_1, read by the host as Msvm_KvpExchangeComponent
GuestExchangeItems). The value is "<ok|fail> <epoch> <hostname> <detail>", where detail is the
page ("<hostname> <boot id>") or the error. The epoch and host name let the reader reject the
value a restored disk still carries from before its backup.

It needs no network: a restored copy booted with its NIC disconnected still reports, which is
how the restore verification checks the application without a second machine at the
production address.

Record format, as hv_kvp_daemon reads it: fixed-size key (512 bytes) and value (2048 bytes),
NUL-padded, under an fcntl write lock.
"""
import fcntl
import os
import socket
import time
import urllib.request

POOL = "/var/lib/hyperv/.kvp_pool_1"
KEY, KEY_SIZE, VALUE_SIZE = "GuestHealth", 512, 2048
URL = "http://127.0.0.1:8080/"
INTERVAL = 15


def check() -> str:
    head = f"{int(time.time())} {socket.gethostname()}"
    try:
        with urllib.request.urlopen(URL, timeout=3) as resp:
            body = resp.read(200).decode(errors="replace").strip()
            return f"{'ok' if resp.status == 200 and body else 'fail'} {head} {body or 'empty page'}"
    except Exception as exc:  # the application check fails, the beacon keeps reporting
        # Hyper-V puts the value into the host's CIM XML without escaping it: no markup characters.
        detail = str(exc).translate(str.maketrans("<>&", "()+"))
        return f"fail {head} {type(exc).__name__}: {detail}"[:VALUE_SIZE - 1]


def publish(value: str) -> None:
    record = KEY.encode().ljust(KEY_SIZE, b"\0") + value.encode().ljust(VALUE_SIZE, b"\0")
    fd = os.open(POOL, os.O_RDWR | os.O_CREAT, 0o644)
    with os.fdopen(fd, "r+b") as fh:
        fcntl.lockf(fh, fcntl.LOCK_EX)
        data = fh.read()
        records = [data[i:i + KEY_SIZE + VALUE_SIZE] for i in range(0, len(data), KEY_SIZE + VALUE_SIZE)]
        records = [r for r in records if r[:KEY_SIZE].rstrip(b"\0") != KEY.encode()] + [record]
        fh.seek(0)
        fh.truncate()
        fh.write(b"".join(records))
        fh.flush()
        fcntl.lockf(fh, fcntl.LOCK_UN)


if __name__ == "__main__":
    while True:
        publish(check())
        time.sleep(INTERVAL)
