#!/usr/bin/env python3

from __future__ import annotations

import argparse
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from cc_langfuse_exporter.replay import replay_session  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Replay a Claude transcript into Langfuse.")
    parser.add_argument("--session-id")
    parser.add_argument("--transcript-path")
    parser.add_argument(
        "--force",
        action="store_true",
        help="Replay all turns for the session even if local state says they were already uploaded.",
    )
    args = parser.parse_args()

    if not args.session_id and not args.transcript_path:
        parser.error("provide --session-id or --transcript-path")

    return args

def main() -> int:
    args = parse_args()
    return replay_session(
        session_id=args.session_id,
        transcript_path=Path(args.transcript_path) if args.transcript_path else None,
        force=args.force,
    )


if __name__ == "__main__":
    raise SystemExit(main())
