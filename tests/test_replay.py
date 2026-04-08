import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from cc_langfuse_exporter.claude_hook import state_key
from cc_langfuse_exporter.replay import inspect_transcript, scan_recent_sessions


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
    )


def build_turn_rows() -> list[dict]:
    return [
        {
            "type": "user",
            "timestamp": "2026-03-31T14:46:22.248Z",
            "message": {"role": "user", "content": "question"},
        },
        {
            "type": "assistant",
            "timestamp": "2026-03-31T14:46:26.422Z",
            "message": {
                "role": "assistant",
                "id": "msg-1",
                "content": [{"type": "text", "text": "answer"}],
            },
        },
    ]


class ReplayTests(unittest.TestCase):
    def test_inspect_transcript_reports_missing_turns(self):
        with TemporaryDirectory() as tmpdir:
            transcript_path = Path(tmpdir) / "projects" / "repo" / "session-1.jsonl"
            write_jsonl(transcript_path, build_turn_rows() + build_turn_rows())

            resolved_path = transcript_path.resolve()
            state = {
                state_key("session-1", str(resolved_path)): {
                    "turn_count": 1,
                }
            }

            candidate = inspect_transcript(transcript_path, state)

            self.assertEqual(candidate.session_id, "session-1")
            self.assertEqual(candidate.actual_turn_count, 2)
            self.assertEqual(candidate.persisted_turn_count, 1)
            self.assertEqual(candidate.missing_turn_count, 1)
            self.assertTrue(candidate.needs_replay)

    def test_scan_recent_sessions_limits_and_orders_results(self):
        with TemporaryDirectory() as tmpdir:
            claude_dir = Path(tmpdir) / ".claude"
            projects_dir = claude_dir / "projects" / "repo"
            state_dir = claude_dir / "state"
            state_dir.mkdir(parents=True, exist_ok=True)

            older = projects_dir / "older.jsonl"
            newer = projects_dir / "newer.jsonl"
            newest = projects_dir / "newest.jsonl"

            write_jsonl(older, build_turn_rows())
            write_jsonl(newer, build_turn_rows())
            write_jsonl(newest, build_turn_rows())

            os.utime(older, (1_000, 1_000))
            os.utime(newer, (2_000, 2_000))
            os.utime(newest, (3_000, 3_000))

            state = {
                state_key("newer", str(newer.resolve())): {
                    "turn_count": 1,
                }
            }
            (state_dir / "langfuse_state.json").write_text(
                json.dumps(state, ensure_ascii=False),
                encoding="utf-8",
            )

            candidates = scan_recent_sessions(claude_dir=claude_dir, limit=2)

            self.assertEqual([candidate.session_id for candidate in candidates], ["newest", "newer"])
            self.assertEqual(candidates[0].missing_turn_count, 1)
            self.assertEqual(candidates[1].missing_turn_count, 0)


if __name__ == "__main__":
    unittest.main()
