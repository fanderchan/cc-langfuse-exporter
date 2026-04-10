# cc-langfuse-exporter

`cc-langfuse-exporter` uploads Claude Code conversation turns to Langfuse via a global Claude Code stop hook.

The repository keeps the hook logic, Python install script, and a replay script together so the global `~/.claude` setup can be reproduced instead of hand-edited.

## Privacy

- This hook uploads Claude Code prompt text, assistant replies, tool inputs, tool outputs, token usage, and transcript-derived metadata to Langfuse.
- Trace metadata includes the transcript filename and a hash of the local transcript path. The full local path is uploaded only if you explicitly set `CC_LANGFUSE_INCLUDE_TRANSCRIPT_PATH=true`.
- Langfuse keys are written into `~/.claude/settings.json` so Claude Code can pass them to the hook at runtime. Do not commit that file.
- Tool results may contain sensitive data. Use a self-hosted Langfuse instance or a trusted endpoint if your Claude sessions touch secrets, internal code, or personal data.
- The hook truncates large text payloads by character count, but it does not redact secrets automatically.

## What It Does

- Reads Claude Code JSONL transcripts from `~/.claude/projects`
- Builds per-turn Langfuse traces named `Claude Code - Turn N`
- Uploads the assistant reply as a generation observation
- Uploads Claude tool calls as tool observations
- Aggregates token usage, including cache token counters
- Stores incremental state in `~/.claude/state/langfuse_state.json`

## Install

Run the installer with Python 3:

```bash
python3 scripts/install-claude-hook.py \
  --langfuse-public-key "<public-key>" \
  --langfuse-secret-key "<secret-key>" \
  --langfuse-base-url "http://127.0.0.1:3000"
```

Notes:

- `LangfuseBaseUrl` can point at a local tunnel endpoint such as `http://127.0.0.1:3000`.
- The installer creates `~/.claude/hooks/venv`, installs `langfuse`, copies the hook script, and updates `~/.claude/settings.json`.
- The hook command is written directly as the venv Python executable with `-X utf8`; there is no PowerShell wrapper.

## Operational Notes

- The exporter is designed to avoid breaking Claude Code workflows. Hook failures are logged to `~/.claude/state/langfuse_hook.log` and the process exits successfully instead of blocking Claude Code.
- Replay exists because stop hooks are not guaranteed to fire for every session end on every machine.
- Incremental state lives in `~/.claude/state/langfuse_state.json`. Replay now uses deterministic OTEL IDs per Claude turn, so retrying or force-replaying the same transcript updates the same Langfuse observations instead of creating duplicate ones.
- The hook advances local replay state only after `langfuse.flush()` succeeds. This prefers at-least-once delivery over silent data loss if the network or Langfuse endpoint is unstable.
- Timestamp-preserving uploads currently rely on private Langfuse SDK internals. Keep `langfuse>=3.14,<4` pinned unless you have re-verified compatibility.

## Replay A Missed Session

If a stop hook failed and you want to backfill the transcript:

```bash
python3 scripts/replay-claude-session.py \
  --session-id "<session-id>"
```

You can also pass an explicit transcript path:

```bash
python3 scripts/replay-claude-session.py \
  --transcript-path "C:\Users\you\.claude\projects\D--repo\abc123.jsonl"
```

To scan the 10 most recently updated Claude sessions and replay only the ones with missing turns:

```bash
python3 scripts/replay-recent-claude-sessions.py --limit 10
```

Use `--dry-run` if you only want to inspect replay candidates without triggering uploads.

Use `--force` if you want to re-upload every scanned session even when the local state file says they are already complete:

```bash
python3 scripts/replay-recent-claude-sessions.py --limit 10 --force
```

The single-session replay command also accepts `--force`.

On Windows, you can also double-click `replay-recent-10-claude-sessions.bat` from the repo root. It runs the same scan-and-replay flow for the latest 10 sessions and keeps the console open so you can review the summary.

The recent-session scan reads each transcript and compares its complete turn count to the persisted `turn_count` in `~/.claude/state/langfuse_state.json`. It is safe to rerun. If Langfuse accepted data but the local state file was not updated, a later replay or `--force` run reuses the same deterministic turn IDs to refresh those observations.

## Files Installed Into `~/.claude`

- `~/.claude/hooks/langfuse_hook.py`
- `~/.claude/hooks/venv/`
- `~/.claude/state/langfuse_hook.log`
- `~/.claude/state/langfuse_state.json`

## Tests

```powershell
$env:PYTHONPATH = "src"
python -m unittest discover -s tests -v
```
