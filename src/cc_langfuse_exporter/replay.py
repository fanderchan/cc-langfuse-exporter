from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from .claude_hook import build_turns, load_session_state, read_jsonl_messages, state_key
from .hook_setup import load_json_file, venv_python_path


DEFAULT_RECENT_LIMIT = 10


@dataclass(frozen=True)
class ReplayCandidate:
    session_id: str
    transcript_path: Path
    modified_at: datetime
    file_size: int
    actual_turn_count: int
    persisted_turn_count: int

    @property
    def missing_turn_count(self) -> int:
        return max(self.actual_turn_count - self.persisted_turn_count, 0)

    @property
    def needs_replay(self) -> bool:
        return self.missing_turn_count > 0


def default_claude_dir() -> Path:
    return Path.home() / ".claude"


def load_replay_state(state_path: Path) -> Dict[str, Any]:
    try:
        if not state_path.exists():
            return {}
        return json.loads(state_path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def find_transcript(projects_dir: Path, session_id: str) -> Path:
    matches = sorted(projects_dir.rglob(f"{session_id}.jsonl"))
    if not matches:
        raise FileNotFoundError(f"Transcript not found for session: {session_id}")
    return matches[0]


def list_recent_transcripts(projects_dir: Path, limit: int = DEFAULT_RECENT_LIMIT) -> List[Path]:
    if limit <= 0 or not projects_dir.exists():
        return []

    entries = []
    for path in projects_dir.rglob("*.jsonl"):
        try:
            stat = path.stat()
        except OSError:
            continue
        entries.append((stat.st_mtime, str(path), path))

    entries.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [path for _, _, path in entries[:limit]]


def inspect_transcript(transcript_path: Path, global_state: Dict[str, Any]) -> ReplayCandidate:
    resolved_path = transcript_path.expanduser().resolve()
    stat = resolved_path.stat()
    session_id = resolved_path.stem
    session_state = load_session_state(global_state, state_key(session_id, str(resolved_path)))
    turns = build_turns(read_jsonl_messages(resolved_path))
    return ReplayCandidate(
        session_id=session_id,
        transcript_path=resolved_path,
        modified_at=datetime.fromtimestamp(stat.st_mtime),
        file_size=stat.st_size,
        actual_turn_count=len(turns),
        persisted_turn_count=session_state.turn_count,
    )


def scan_recent_sessions(
    *,
    claude_dir: Optional[Path] = None,
    limit: int = DEFAULT_RECENT_LIMIT,
) -> List[ReplayCandidate]:
    resolved_claude_dir = (claude_dir or default_claude_dir()).expanduser().resolve()
    projects_dir = resolved_claude_dir / "projects"
    state = load_replay_state(resolved_claude_dir / "state" / "langfuse_state.json")
    return [
        inspect_transcript(transcript_path, state)
        for transcript_path in list_recent_transcripts(projects_dir, limit)
    ]


def build_runtime_env(settings_path: Path) -> Dict[str, str]:
    settings = load_json_file(settings_path)
    env = os.environ.copy()
    settings_env = settings.get("env")
    if isinstance(settings_env, dict):
        for key, value in settings_env.items():
            env[key] = str(value)
    return env


def replay_session(
    *,
    session_id: Optional[str] = None,
    transcript_path: Optional[Path] = None,
    claude_dir: Optional[Path] = None,
    force: bool = False,
) -> int:
    if not session_id and transcript_path is None:
        raise ValueError("provide session_id or transcript_path")

    resolved_claude_dir = (claude_dir or default_claude_dir()).expanduser().resolve()
    settings_path = resolved_claude_dir / "settings.json"
    projects_dir = resolved_claude_dir / "projects"
    hooks_dir = resolved_claude_dir / "hooks"
    hook_path = hooks_dir / "langfuse_hook.py"
    venv_python = venv_python_path(hooks_dir / "venv")

    if not settings_path.exists():
        raise FileNotFoundError(f"Claude settings not found: {settings_path}")
    if not hook_path.exists():
        raise FileNotFoundError(f"Hook script not found: {hook_path}")
    if not venv_python.exists():
        raise FileNotFoundError(f"Python runtime not found: {venv_python}")

    resolved_transcript_path = (
        Path(transcript_path).expanduser().resolve()
        if transcript_path is not None
        else find_transcript(projects_dir, session_id or "")
    )
    resolved_session_id = session_id or resolved_transcript_path.stem

    payload = json.dumps(
        {
            "session_id": resolved_session_id,
            "transcript_path": str(resolved_transcript_path),
            "force": force,
        },
        ensure_ascii=False,
    )

    proc = subprocess.run(
        [str(venv_python), "-X", "utf8", str(hook_path)],
        input=payload,
        text=True,
        env=build_runtime_env(settings_path),
    )
    return proc.returncode
