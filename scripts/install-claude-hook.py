#!/usr/bin/env python3

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from cc_langfuse_exporter.hook_setup import (  # noqa: E402
    build_python_hook_command,
    load_json_file,
    save_json_file,
    update_settings_with_langfuse_hook,
    venv_python_path,
)


def run(cmd: list[str]) -> None:
    subprocess.run(cmd, check=True)


def detect_python3() -> str:
    for candidate in ("python3", "python"):
        found = shutil.which(candidate)
        if found:
            return found
    return sys.executable


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Install the Claude Code Langfuse hook.")
    parser.add_argument("--langfuse-public-key", required=True)
    parser.add_argument("--langfuse-secret-key", required=True)
    parser.add_argument(
        "--langfuse-base-url",
        default="https://cloud.langfuse.com",
    )
    parser.add_argument(
        "--python3",
        dest="python3_path",
        default=detect_python3(),
        help="Python 3 executable used to create the hook venv.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    source_hook = REPO_ROOT / "src" / "cc_langfuse_exporter" / "claude_hook.py"
    claude_dir = Path.home() / ".claude"
    hooks_dir = claude_dir / "hooks"
    state_dir = claude_dir / "state"
    settings_path = claude_dir / "settings.json"
    target_hook = hooks_dir / "langfuse_hook.py"
    venv_dir = hooks_dir / "venv"
    venv_python = venv_python_path(venv_dir)

    hooks_dir.mkdir(parents=True, exist_ok=True)
    state_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source_hook, target_hook)

    if not venv_python.exists():
        run([args.python3_path, "-X", "utf8", "-m", "venv", str(venv_dir)])

    run([str(venv_python), "-X", "utf8", "-m", "pip", "install", "--upgrade", "pip"])
    run(
        [
            str(venv_python),
            "-X",
            "utf8",
            "-m",
            "pip",
            "install",
            "--upgrade",
            "langfuse>=3.14,<4",
        ]
    )

    hook_command = build_python_hook_command(venv_python, target_hook)
    settings = load_json_file(settings_path)
    settings = update_settings_with_langfuse_hook(
        settings,
        hook_command=hook_command,
        public_key=args.langfuse_public_key,
        secret_key=args.langfuse_secret_key,
        base_url=args.langfuse_base_url,
    )
    save_json_file(settings_path, settings)

    print("Installed Claude Code Langfuse hook.")
    print(f"Settings: {settings_path}")
    print(f"Hook: {target_hook}")
    print(f"Python: {venv_python}")
    print(f"Hook command: {hook_command}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
