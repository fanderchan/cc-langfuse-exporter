import unittest
from datetime import datetime, timezone
from pathlib import Path

from cc_langfuse_exporter.claude_hook import (
    aggregate_usage,
    build_transcript_metadata,
    build_turns,
    extract_text,
    parse_timestamp,
    truncate_text,
)


class ClaudeHookTests(unittest.TestCase):
    def test_extract_text_from_mixed_content(self):
        content = [
            {"type": "text", "text": "hello"},
            {"type": "tool_use", "name": "Read"},
            "world",
        ]
        self.assertEqual(extract_text(content), "hello\nworld")

    def test_aggregate_usage_sums_cache_tokens(self):
        messages = [
            {
                "message": {
                    "usage": {
                        "input_tokens": 10,
                        "output_tokens": 3,
                        "cache_read_input_tokens": 100,
                        "cache_creation_input_tokens": 5,
                    }
                }
            },
            {
                "message": {
                    "usage": {
                        "input_tokens": 7,
                        "output_tokens": 2,
                        "cache_read_input_tokens": 40,
                    }
                }
            },
        ]
        self.assertEqual(
            aggregate_usage(messages),
            {
                "input": 17,
                "output": 5,
                "cache_read_input_tokens": 140,
                "cache_creation_input_tokens": 5,
            },
        )

    def test_build_turns_keeps_tool_results_on_same_turn(self):
        messages = [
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
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "tool-1",
                            "name": "Read",
                            "input": {"file_path": "README.md"},
                        }
                    ],
                },
            },
            {
                "type": "user",
                "timestamp": "2026-03-31T14:46:26.922Z",
                "message": {
                    "role": "user",
                    "content": [
                        {
                            "type": "tool_result",
                            "tool_use_id": "tool-1",
                            "content": "file contents",
                        }
                    ],
                },
            },
            {
                "type": "assistant",
                "timestamp": "2026-03-31T14:46:32.489Z",
                "message": {
                    "role": "assistant",
                    "id": "msg-2",
                    "content": [{"type": "text", "text": "answer"}],
                },
            },
            {
                "type": "user",
                "timestamp": "2026-03-31T14:47:00.000Z",
                "message": {"role": "user", "content": "next"},
            },
            {
                "type": "assistant",
                "timestamp": "2026-03-31T14:47:05.000Z",
                "message": {
                    "role": "assistant",
                    "id": "msg-3",
                    "content": [{"type": "text", "text": "done"}],
                },
            },
        ]

        turns = build_turns(messages)
        self.assertEqual(len(turns), 2)
        self.assertEqual(turns[0].tool_results_by_id["tool-1"], "file contents")
        self.assertEqual(
            turns[0].tool_result_timestamps_by_id["tool-1"],
            datetime(2026, 3, 31, 14, 46, 26, 922000, tzinfo=timezone.utc),
        )
        self.assertEqual(len(turns[0].assistant_msgs), 2)
        self.assertEqual(
            turns[0].user_timestamp,
            datetime(2026, 3, 31, 14, 46, 22, 248000, tzinfo=timezone.utc),
        )
        self.assertEqual(turns[1].assistant_msgs[0]["message"]["id"], "msg-3")

    def test_truncate_text_returns_metadata(self):
        text, meta = truncate_text("abcdef", max_chars=3)
        self.assertEqual(text, "abc")
        self.assertTrue(meta["truncated"])
        self.assertEqual(meta["orig_len"], 6)

    def test_parse_timestamp_handles_z_suffix(self):
        self.assertEqual(
            parse_timestamp("2026-03-31T14:46:22.248Z"),
            datetime(2026, 3, 31, 14, 46, 22, 248000, tzinfo=timezone.utc),
        )

    def test_build_transcript_metadata_omits_full_path_by_default(self):
        metadata = build_transcript_metadata(
            Path(r"C:\Users\user\.claude\projects\repo\session.jsonl"),
            include_full_path=False,
        )
        self.assertEqual(metadata["transcript_name"], "session.jsonl")
        self.assertIn("transcript_path_sha256", metadata)
        self.assertNotIn("transcript_path", metadata)

    def test_build_turns_requires_full_transcript_context(self):
        full_messages = [
            {
                "type": "user",
                "timestamp": "2026-03-31T16:32:10.000Z",
                "message": {"role": "user", "content": "question"},
            },
            {
                "type": "assistant",
                "timestamp": "2026-03-31T16:32:20.779Z",
                "message": {
                    "role": "assistant",
                    "id": "msg-1",
                    "content": [
                        {"type": "tool_use", "id": "tool-1", "name": "Read", "input": {"path": "a"}}
                    ],
                },
            },
            {
                "type": "user",
                "timestamp": "2026-03-31T16:32:22.268Z",
                "message": {
                    "role": "user",
                    "content": [
                        {"type": "tool_result", "tool_use_id": "tool-1", "content": "ok"}
                    ],
                },
            },
            {
                "type": "assistant",
                "timestamp": "2026-03-31T16:33:03.014Z",
                "message": {
                    "role": "assistant",
                    "id": "msg-2",
                    "content": [{"type": "text", "text": "done"}],
                },
            },
        ]

        mid_turn_slice = full_messages[1:]

        self.assertEqual(len(build_turns(full_messages)), 1)
        self.assertEqual(len(build_turns(mid_turn_slice)), 0)


if __name__ == "__main__":
    unittest.main()
