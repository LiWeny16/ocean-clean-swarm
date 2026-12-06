"""Sync board/ and arm_sdk/ to the shared RDK S100 master (192.168.1.117)."""

from __future__ import annotations

import argparse
import os
from pathlib import Path

import paramiko

IGNORED_DIRS = {".venv", "__pycache__", ".pytest_cache", ".ruff_cache", "output", ".git"}


def upload_dir(sftp: paramiko.SFTPClient, local_dir: Path, remote_dir: str) -> None:
    try:
        sftp.stat(remote_dir)
    except FileNotFoundError:
        sftp.mkdir(remote_dir)

    for entry in local_dir.iterdir():
        if entry.name in IGNORED_DIRS:
            continue
        remote_path = f"{remote_dir}/{entry.name}"
        if entry.is_dir():
            upload_dir(sftp, entry, remote_path)
        else:
            sftp.put(str(entry), remote_path)


def main() -> None:
    parser = argparse.ArgumentParser(description="Deploy Ocean Clean Swarm to RDK S100")
    parser.add_argument("--host", default="192.168.1.117")
    parser.add_argument("--user", default="root")
    parser.add_argument("--password", default="root")
    parser.add_argument("--remote-root", default="/opt/ocean-clean-swarm")
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parents[2]
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(args.host, username=args.user, password=args.password, timeout=15)

    sftp = client.open_sftp()
    try:
        sftp.stat(args.remote_root)
    except FileNotFoundError:
        sftp.mkdir(args.remote_root)

    for folder in ("board", "arm_sdk", "docs"):
        local_folder = repo_root / folder
        if local_folder.exists():
            print(f"Uploading {folder}/ -> {args.remote_root}/{folder}/ ...")
            upload_dir(sftp, local_folder, f"{args.remote_root}/{folder}")
    sftp.close()

    setup_cmd = (
        f"export PATH=\"$HOME/.local/bin:$PATH\"; "
        f"if ! command -v uv >/dev/null 2>&1; then pip3 install -U uv; fi; "
        f"cd {args.remote_root}/board && uv sync"
    )
    print("Syncing Python uv environment on RDK S100...")
    _, stdout, stderr = client.exec_command(setup_cmd, timeout=300)
    print(stdout.read().decode("utf-8", errors="replace"))
    err = stderr.read().decode("utf-8", errors="replace")
    if err.strip():
        print(err)
    client.close()
    print("Deploy complete!")


if __name__ == "__main__":
    main()
