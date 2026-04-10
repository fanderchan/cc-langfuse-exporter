#!/usr/bin/env python3

from __future__ import annotations

import argparse
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from cc_langfuse_exporter.replay import (  # noqa: E402
    DEFAULT_RECENT_LIMIT,
    default_claude_dir,
    inspect_transcript,
    load_replay_state,
    replay_session,
    scan_recent_sessions,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Scan recent Claude sessions and replay only the ones missing Langfuse turns."
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_RECENT_LIMIT,
        help=f"Number of recent sessions to inspect (default: {DEFAULT_RECENT_LIMIT}).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show which sessions need replay without triggering it.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Ignore persisted state and force replay all scanned sessions.",
    )
    parser.add_argument(
        "--claude-dir",
        help="Override the Claude home directory. Defaults to ~/.claude.",
    )
    return parser.parse_args()


def format_candidate(candidate, *, force: bool = False) -> str:
    status = "FORCE" if force else ("REPLAY" if candidate.needs_replay else "OK")
    updated_at = candidate.modified_at.strftime("%Y-%m-%d %H:%M:%S")
    return (
        f"[{status}] session={candidate.session_id} "
        f"turns={candidate.persisted_turn_count}/{candidate.actual_turn_count} "
        f"missing={candidate.missing_turn_count} "
        f"updated={updated_at} "
        f"path={candidate.transcript_path}"
    )


def main() -> int:
    args = parse_args()
    claude_dir = (
        Path(args.claude_dir).expanduser().resolve()
        if args.claude_dir
        else default_claude_dir().resolve()
    )
    state_path = claude_dir / "state" / "langfuse_state.json"

    try:
        candidates = scan_recent_sessions(claude_dir=claude_dir, limit=args.limit)
    except Exception as exc:
        print(f"Failed to scan recent sessions: {exc}", file=sys.stderr)
        return 1

    if not candidates:
        print(f"No Claude transcripts found under {claude_dir / 'projects'}.")
        return 0

    print(f"Scanned {len(candidates)} recent session(s) under {claude_dir}.")
    if args.force:
        print("Force mode enabled: every scanned session will be replayed with stable observation IDs.")
    for candidate in candidates:
        print(format_candidate(candidate, force=args.force))

    pending = candidates if args.force else [c for c in candidates if c.needs_replay]
    if args.dry_run:
        print("")
        print(f"Dry run complete. {len(pending)} session(s) need replay.")
        return 0

    if not pending:
        print("")
        print("No replay needed.")
        return 0

    failures = 0
    replayed = 0
    still_missing = 0

    for candidate in pending:
        print("")
        print(
            f"Replaying session={candidate.session_id} "
            f"missing_turns={candidate.missing_turn_count}..."
        )
        try:
            exit_code = replay_session(
                session_id=candidate.session_id,
                transcript_path=candidate.transcript_path,
                claude_dir=claude_dir,
                force=args.force,
            )
        except Exception as exc:
            failures += 1
            print(f"  replay failed: {exc}", file=sys.stderr)
            continue

        if exit_code != 0:
            failures += 1
            print(f"  replay failed with exit code {exit_code}", file=sys.stderr)
            continue

        refreshed_state = load_replay_state(state_path)
        refreshed_candidate = inspect_transcript(candidate.transcript_path, refreshed_state)
        replayed += 1
        if refreshed_candidate.needs_replay:
            still_missing += 1
        print(
            f"  after replay: turns={refreshed_candidate.persisted_turn_count}/"
            f"{refreshed_candidate.actual_turn_count} "
            f"missing={refreshed_candidate.missing_turn_count}"
        )

    print("")
    print(
        f"Summary: scanned={len(candidates)} replayed={replayed} "
        f"already_ok={len(candidates) - len(pending)} failures={failures} "
        f"still_missing={still_missing}"
    )
    return 1 if failures or still_missing else 0


if __name__ == "__main__":
    raise SystemExit(main())
