#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from cc_langfuse_exporter.hook_setup import load_json_file, venv_python_path  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Replay a Claude transcript into Langfuse.")
    parser.add_argument("--session-id")
    parser.add_argument("--transcript-path")
    args = parser.parse_args()

    if not args.session_id and not args.transcript_path:
        parser.error("provide --session-id or --transcript-path")

    return args


def find_transcript(projects_dir: Path, session_id: str) -> Path:
    matches = sorted(projects_dir.rglob(f"{session_id}.jsonl"))
    if not matches:
        raise FileNotFoundError(f"Transcript not found for session: {session_id}")
    return matches[0]


def main() -> int:
    args = parse_args()

    claude_dir = Path.home() / ".claude"
    settings_path = claude_dir / "settings.json"
    projects_dir = claude_dir / "projects"
    hooks_dir = claude_dir / "hooks"
    hook_path = hooks_dir / "langfuse_hook.py"
    venv_python = venv_python_path(hooks_dir / "venv")

    if not settings_path.exists():
        raise FileNotFoundError(f"Claude settings not found: {settings_path}")
    if not hook_path.exists():
        raise FileNotFoundError(f"Hook script not found: {hook_path}")
    if not venv_python.exists():
        raise FileNotFoundError(f"Python runtime not found: {venv_python}")

    settings = load_json_file(settings_path)
    env = os.environ.copy()
    settings_env = settings.get("env")
    if isinstance(settings_env, dict):
        for key, value in settings_env.items():
            env[key] = str(value)

    transcript_path = (
        Path(args.transcript_path).expanduser().resolve()
        if args.transcript_path
        else find_transcript(projects_dir, args.session_id)
    )
    session_id = args.session_id or transcript_path.stem

    payload = json.dumps(
        {
            "session_id": session_id,
            "transcript_path": str(transcript_path),
        },
        ensure_ascii=False,
    )

    proc = subprocess.run(
        [str(venv_python), "-X", "utf8", str(hook_path)],
        input=payload,
        text=True,
        env=env,
    )
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
