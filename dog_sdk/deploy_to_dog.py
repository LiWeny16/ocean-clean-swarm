"""Deploy dog_sdk/ to Vbot robot dog (vbot@192.168.1.118)."""

from __future__ import annotations

import argparse
from pathlib import Path

import paramiko


def main() -> None:
    parser = argparse.ArgumentParser(description="Deploy dog_sdk to Vbot 192.168.1.118")
    parser.add_argument("--host", default="192.168.1.118")
    parser.add_argument("--user", default="vbot")
    parser.add_argument("--password", default="vbot")
    parser.add_argument("--remote-dir", default="/userdata/vbot/dog_sdk")
    args = parser.parse_args()

    sdk_dir = Path(__file__).resolve().parent
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(args.host, username=args.user, password=args.password, timeout=15)

    sftp = client.open_sftp()
    try:
        sftp.stat(args.remote_dir)
    except FileNotFoundError:
        sftp.mkdir(args.remote_dir)

    for fname in ("model_commentary.py", "arena_presenter.py", "arena_tools.py", "face_roster.py",
                  "arena_host.py", "arena_music.py", "arena_theme.wav", "arena_wake.wav", "local_voice.py", "speaker_direction.py", "vision_follow.py",
                  "vbot_worker.py", "run_vbot.sh", "ocean-vbot.service", "start_vbot_on_boot.sh", "README.md"):
        src = sdk_dir / fname
        if src.exists():
            dst = f"{args.remote_dir}/{fname}"
            content = src.read_bytes()
            if src.suffix != ".wav":
                content = content.replace(b"\r\n", b"\n")
            with sftp.file(dst, "wb") as f:
                f.write(content)
            if fname.endswith(".sh"):
                sftp.chmod(dst, 0o755)
            print(f"Uploaded {fname} -> {dst}")

    sftp.close()
    client.close()
    print("Deploy to Vbot complete!")


if __name__ == "__main__":
    main()
