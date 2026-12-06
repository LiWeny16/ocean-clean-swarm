#!/usr/bin/env python3
"""Push or inspect /www/ocean-config.json on the OpenWrt gateway."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import urllib.request
from pathlib import Path

DEFAULT_CONFIG = Path(__file__).resolve().parents[1] / "config" / "ocean-config.json"
REMOTE_PATH = "/www/ocean-config.json"


def _fetch_http(host: str) -> str:
    url = f"http://{host}/ocean-config.json"
    with urllib.request.urlopen(url, timeout=3.0) as resp:
        return resp.read().decode("utf-8")


def _push_ssh(host: str, user: str, password: str, payload: str) -> None:
    import paramiko

    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(host, username=user, password=password, timeout=8)
    try:
        tmp_path = REMOTE_PATH + ".tmp"
        stdin, out, err = client.exec_command(
            f"cat > {tmp_path} && chmod 644 {tmp_path} && mv {tmp_path} {REMOTE_PATH}"
        )
        stdin.write(payload)
        stdin.channel.shutdown_write()
        rc = out.channel.recv_exit_status()
        if rc != 0:
            raise RuntimeError(err.read().decode("utf-8", errors="replace"))
    finally:
        client.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Sync ocean-config.json with OpenWrt gateway")
    parser.add_argument("action", choices=["push", "show"], help="push local file to OpenWrt or show live HTTP JSON")
    parser.add_argument("--host", default="192.168.1.1", help="OpenWrt gateway IP")
    parser.add_argument("--user", default="root", help="OpenWrt SSH user")
    parser.add_argument("--file", type=Path, default=DEFAULT_CONFIG, help="Local JSON config path")
    args = parser.parse_args()

    if args.action == "show":
        print(_fetch_http(args.host))
        return

    raw_text = args.file.read_text(encoding="utf-8")
    parsed = json.loads(raw_text)
    normalized = json.dumps(parsed, ensure_ascii=False, indent=2) + "\n"
    password = os.environ.get("OPENWRT_PASSWORD") or getpass.getpass(f"{args.user}@{args.host} password: ")
    _push_ssh(args.host, args.user, password, normalized)
    print(f"Uploaded {args.file} -> http://{args.host}/ocean-config.json")


if __name__ == "__main__":
    main()
