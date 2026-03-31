from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List


def load_json_file(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}

    return json.loads(path.read_text(encoding="utf-8-sig"))


def save_json_file(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, indent=4, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def venv_python_path(venv_dir: Path) -> Path:
    if os.name == "nt":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python3"


def build_python_hook_command(python_path: Path, hook_path: Path) -> str:
    return f'"{python_path}" -X utf8 "{hook_path}"'


def is_langfuse_hook_command(hook: Dict[str, Any]) -> bool:
    if not isinstance(hook, dict) or hook.get("type") != "command":
        return False

    command = str(hook.get("command") or "").lower()
    return "langfuse_hook.py" in command or "run-langfuse-hook.ps1" in command


def update_settings_with_langfuse_hook(
    settings: Dict[str, Any],
    *,
    hook_command: str,
    public_key: str,
    secret_key: str,
    base_url: str,
) -> Dict[str, Any]:
    if not isinstance(settings, dict):
        settings = {}

    env = settings.get("env")
    if not isinstance(env, dict):
        env = {}
    env["CC_LANGFUSE_PUBLIC_KEY"] = public_key
    env["CC_LANGFUSE_SECRET_KEY"] = secret_key
    env["TRACE_TO_LANGFUSE"] = "true"
    env["CC_LANGFUSE_BASE_URL"] = base_url
    settings["env"] = env

    hooks = settings.get("hooks")
    if not isinstance(hooks, dict):
        hooks = {}

    stop_groups_raw = hooks.get("Stop")
    stop_groups: List[Dict[str, Any]] = []
    if isinstance(stop_groups_raw, list):
        for group in stop_groups_raw:
            if not isinstance(group, dict):
                continue

            group_copy = dict(group)
            hook_items = group_copy.get("hooks")
            cleaned_hooks: List[Dict[str, Any]] = []
            if isinstance(hook_items, list):
                for hook in hook_items:
                    if isinstance(hook, dict) and not is_langfuse_hook_command(hook):
                        cleaned_hooks.append(dict(hook))
            group_copy["hooks"] = cleaned_hooks
            stop_groups.append(group_copy)

    new_hook = {"command": hook_command, "type": "command"}

    if stop_groups:
        stop_groups[0]["hooks"] = [new_hook] + stop_groups[0]["hooks"]
    else:
        stop_groups = [{"hooks": [new_hook]}]

    hooks["Stop"] = stop_groups
    settings["hooks"] = hooks
    return settings
