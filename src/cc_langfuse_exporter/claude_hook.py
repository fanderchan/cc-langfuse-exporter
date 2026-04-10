#!/usr/bin/env python3
"""
Claude Code -> Langfuse hook.
"""

import hashlib
import json
import os
import sys
import time
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    from langfuse import Langfuse
    from opentelemetry import trace as otel_trace_api
    IMPORT_ERROR: Optional[Exception] = None
except Exception as exc:
    Langfuse = None  # type: ignore[assignment]
    otel_trace_api = None  # type: ignore[assignment]
    IMPORT_ERROR = exc


STATE_DIR = Path.home() / ".claude" / "state"
LOG_FILE = STATE_DIR / "langfuse_hook.log"
STATE_FILE = STATE_DIR / "langfuse_state.json"
LOCK_FILE = STATE_DIR / "langfuse_state.lock"
DEBUG = os.environ.get("CC_LANGFUSE_DEBUG", "").lower() == "true"
MAX_CHARS = int(os.environ.get("CC_LANGFUSE_MAX_CHARS", "20000"))
INCLUDE_TRANSCRIPT_PATH = os.environ.get("CC_LANGFUSE_INCLUDE_TRANSCRIPT_PATH", "").lower() == "true"


def _log(level: str, message: str) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write(f"{ts} [{level}] {message}\n")
    except Exception:
        pass


def debug(msg: str) -> None:
    if DEBUG:
        _log("DEBUG", msg)


def info(msg: str) -> None:
    _log("INFO", msg)


class FileLock:
    def __init__(self, path: Path, timeout_s: float = 2.0):
        self.path = path
        self.timeout_s = timeout_s
        self._fh = None
        self._locked = False

    def __enter__(self):
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        self._fh = open(self.path, "a+b")
        self._fh.seek(0, os.SEEK_END)
        if self._fh.tell() == 0:
            self._fh.write(b"0")
            self._fh.flush()
        self._fh.seek(0)

        deadline = time.time() + self.timeout_s
        while True:
            try:
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(self._fh.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(self._fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                self._locked = True
                break
            except (BlockingIOError, OSError):
                if time.time() > deadline:
                    raise TimeoutError(f"Timed out acquiring state lock: {self.path}")
                time.sleep(0.05)
        return self

    def __exit__(self, exc_type, exc, tb):
        if self._fh is None:
            return
        try:
            if self._locked:
                if os.name == "nt":
                    import msvcrt

                    self._fh.seek(0)
                    msvcrt.locking(self._fh.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(self._fh.fileno(), fcntl.LOCK_UN)
        except Exception:
            pass
        try:
            self._fh.close()
        except Exception:
            pass


def load_state() -> Dict[str, Any]:
    try:
        if not STATE_FILE.exists():
            return {}
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_state(state: Dict[str, Any]) -> None:
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = STATE_FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp, STATE_FILE)
    except Exception as exc:
        debug(f"save_state failed: {exc}")


def state_key(session_id: str, transcript_path: str) -> str:
    raw = f"{session_id}::{transcript_path}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def read_hook_payload() -> Dict[str, Any]:
    try:
        data = sys.stdin.read()
        if not data.strip():
            return {}
        return json.loads(data)
    except Exception:
        return {}


def extract_session_and_transcript(payload: Dict[str, Any]) -> Tuple[Optional[str], Optional[Path]]:
    session_id = (
        payload.get("sessionId")
        or payload.get("session_id")
        or payload.get("session", {}).get("id")
    )
    transcript = (
        payload.get("transcriptPath")
        or payload.get("transcript_path")
        or payload.get("transcript", {}).get("path")
    )

    if transcript:
        try:
            transcript_path = Path(transcript).expanduser().resolve()
        except Exception:
            transcript_path = None
    else:
        transcript_path = None

    return session_id, transcript_path


def parse_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on", "y"}
    return False


def extract_force_replay(payload: Dict[str, Any]) -> bool:
    if not isinstance(payload, dict):
        return False
    if "force" in payload:
        return parse_bool(payload.get("force"))
    replay = payload.get("replay")
    if isinstance(replay, dict) and "force" in replay:
        return parse_bool(replay.get("force"))
    return False


def get_content(msg: Dict[str, Any]) -> Any:
    if not isinstance(msg, dict):
        return None
    if "message" in msg and isinstance(msg.get("message"), dict):
        return msg["message"].get("content")
    return msg.get("content")


def get_role(msg: Dict[str, Any]) -> Optional[str]:
    msg_type = msg.get("type")
    if msg_type in ("user", "assistant"):
        return msg_type
    message = msg.get("message")
    if isinstance(message, dict):
        role = message.get("role")
        if role in ("user", "assistant"):
            return role
    return None


def parse_timestamp(value: Any) -> Optional[datetime]:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except Exception:
        return None


def get_timestamp(msg: Dict[str, Any]) -> Optional[datetime]:
    if not isinstance(msg, dict):
        return None
    return parse_timestamp(msg.get("timestamp"))


def dt_to_ns(value: Optional[datetime]) -> Optional[int]:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return int(value.timestamp() * 1_000_000_000)


def min_dt(values: List[Optional[datetime]]) -> Optional[datetime]:
    filtered = [value for value in values if value is not None]
    return min(filtered) if filtered else None


def max_dt(values: List[Optional[datetime]]) -> Optional[datetime]:
    filtered = [value for value in values if value is not None]
    return max(filtered) if filtered else None


def is_tool_result(msg: Dict[str, Any]) -> bool:
    if get_role(msg) != "user":
        return False
    content = get_content(msg)
    if isinstance(content, list):
        return any(isinstance(item, dict) and item.get("type") == "tool_result" for item in content)
    return False


def iter_tool_results(content: Any) -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and item.get("type") == "tool_result":
                results.append(item)
    return results


def iter_tool_uses(content: Any) -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and item.get("type") == "tool_use":
                results.append(item)
    return results


def extract_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: List[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(item.get("text", ""))
            elif isinstance(item, str):
                parts.append(item)
        return "\n".join(part for part in parts if part)
    return ""


def truncate_text(text: Optional[str], max_chars: int = MAX_CHARS) -> Tuple[str, Dict[str, Any]]:
    if text is None:
        return "", {"truncated": False, "orig_len": 0}
    orig_len = len(text)
    if orig_len <= max_chars:
        return text, {"truncated": False, "orig_len": orig_len}
    head = text[:max_chars]
    return head, {
        "truncated": True,
        "orig_len": orig_len,
        "kept_len": len(head),
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
    }


def build_transcript_metadata(
    transcript_path: Path,
    *,
    include_full_path: bool = INCLUDE_TRANSCRIPT_PATH,
) -> Dict[str, str]:
    raw_path = str(transcript_path)
    metadata = {
        "transcript_name": transcript_path.name,
        "transcript_path_sha256": hashlib.sha256(raw_path.encode("utf-8")).hexdigest(),
    }
    if include_full_path:
        metadata["transcript_path"] = raw_path
    return metadata


def get_model(msg: Dict[str, Any]) -> str:
    message = msg.get("message")
    if isinstance(message, dict):
        return message.get("model") or "claude"
    return "claude"


def aggregate_usage(messages: List[Dict[str, Any]]) -> Dict[str, int]:
    total = {
        "input": 0,
        "output": 0,
        "cache_read_input_tokens": 0,
        "cache_creation_input_tokens": 0,
    }
    for msg in messages:
        message = msg.get("message")
        if not isinstance(message, dict):
            continue
        usage = message.get("usage")
        if not isinstance(usage, dict):
            continue
        total["input"] += int(usage.get("input_tokens") or 0)
        total["output"] += int(usage.get("output_tokens") or 0)
        total["cache_read_input_tokens"] += int(usage.get("cache_read_input_tokens") or 0)
        total["cache_creation_input_tokens"] += int(usage.get("cache_creation_input_tokens") or 0)

    return {key: value for key, value in total.items() if value}


def get_message_id(msg: Dict[str, Any]) -> Optional[str]:
    message = msg.get("message")
    if isinstance(message, dict):
        message_id = message.get("id")
        if isinstance(message_id, str) and message_id:
            return message_id
    return None


@dataclass
class SessionState:
    offset: int = 0
    buffer: str = ""
    turn_count: int = 0


def prepare_replay_start(
    session_state: SessionState,
    *,
    total_turns: int,
    session_id: str,
    force: bool,
) -> int:
    if force:
        return 0

    processed_turn_count = min(session_state.turn_count, total_turns)
    if processed_turn_count != session_state.turn_count:
        debug(
            f"Clamped turn_count from {session_state.turn_count} to {processed_turn_count} "
            f"for session {session_id}"
        )
        session_state.turn_count = processed_turn_count

    return session_state.turn_count


def finalize_replay_state(
    session_state: SessionState,
    *,
    total_turns: int,
    replay_start_turn: int,
    emitted: int,
    force: bool,
) -> None:
    if emitted <= 0:
        return

    if force:
        if replay_start_turn == 0 and emitted == total_turns:
            session_state.turn_count = total_turns
        return

    session_state.turn_count = replay_start_turn + emitted


def load_session_state(global_state: Dict[str, Any], key: str) -> SessionState:
    state = global_state.get(key, {})
    return SessionState(
        offset=int(state.get("offset", 0)),
        buffer=str(state.get("buffer", "")),
        turn_count=int(state.get("turn_count", 0)),
    )


def write_session_state(global_state: Dict[str, Any], key: str, session_state: SessionState) -> None:
    global_state[key] = {
        "offset": session_state.offset,
        "buffer": session_state.buffer,
        "turn_count": session_state.turn_count,
        "updated": datetime.now(timezone.utc).isoformat(),
    }


def read_jsonl_messages(transcript_path: Path) -> List[Dict[str, Any]]:
    # We rebuild turns from the full transcript because Claude tool loops can span
    # multiple hook invocations; slicing from a byte offset can start mid-turn.
    if not transcript_path.exists():
        return []

    try:
        text = transcript_path.read_text(encoding="utf-8", errors="replace")
    except Exception as exc:
        debug(f"read_jsonl_messages failed: {exc}")
        return []

    messages: List[Dict[str, Any]] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            messages.append(json.loads(line))
        except Exception:
            continue

    return messages


@dataclass
class Turn:
    user_msg: Dict[str, Any]
    assistant_msgs: List[Dict[str, Any]]
    tool_results_by_id: Dict[str, Any]
    user_timestamp: Optional[datetime]
    assistant_timestamps: List[datetime]
    tool_result_timestamps_by_id: Dict[str, datetime]


def build_turns(messages: List[Dict[str, Any]]) -> List[Turn]:
    turns: List[Turn] = []
    current_user: Optional[Dict[str, Any]] = None
    current_user_timestamp: Optional[datetime] = None
    assistant_order: List[str] = []
    assistant_latest: Dict[str, Dict[str, Any]] = {}
    assistant_timestamps: List[datetime] = []
    tool_results_by_id: Dict[str, Any] = {}
    tool_result_timestamps_by_id: Dict[str, datetime] = {}

    def flush_turn() -> None:
        nonlocal current_user, current_user_timestamp, assistant_order, assistant_latest
        nonlocal assistant_timestamps, tool_results_by_id, tool_result_timestamps_by_id
        if current_user is None or not assistant_latest:
            return
        assistants = [assistant_latest[mid] for mid in assistant_order if mid in assistant_latest]
        turns.append(
            Turn(
                user_msg=current_user,
                assistant_msgs=assistants,
                tool_results_by_id=dict(tool_results_by_id),
                user_timestamp=current_user_timestamp,
                assistant_timestamps=list(assistant_timestamps),
                tool_result_timestamps_by_id=dict(tool_result_timestamps_by_id),
            )
        )

    for msg in messages:
        role = get_role(msg)

        if is_tool_result(msg):
            for tool_result in iter_tool_results(get_content(msg)):
                tool_use_id = tool_result.get("tool_use_id")
                if tool_use_id:
                    tool_results_by_id[str(tool_use_id)] = tool_result.get("content")
                    timestamp = get_timestamp(msg)
                    if timestamp is not None:
                        tool_result_timestamps_by_id[str(tool_use_id)] = timestamp
            continue

        if role == "user":
            flush_turn()
            current_user = msg
            current_user_timestamp = get_timestamp(msg)
            assistant_order = []
            assistant_latest = {}
            assistant_timestamps = []
            tool_results_by_id = {}
            tool_result_timestamps_by_id = {}
            continue

        if role == "assistant":
            if current_user is None:
                continue
            timestamp = get_timestamp(msg)
            if timestamp is not None:
                assistant_timestamps.append(timestamp)
            message_id = get_message_id(msg) or f"noid:{len(assistant_order)}"
            if message_id not in assistant_latest:
                assistant_order.append(message_id)
            assistant_latest[message_id] = msg
            continue

    flush_turn()
    return turns


def _tool_calls_from_assistants(assistant_msgs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    calls: List[Dict[str, Any]] = []
    for assistant_msg in assistant_msgs:
        timestamp = get_timestamp(assistant_msg)
        for tool_use in iter_tool_uses(get_content(assistant_msg)):
            tool_id = tool_use.get("id") or ""
            calls.append(
                {
                    "id": str(tool_id),
                    "name": tool_use.get("name") or "unknown",
                    "timestamp": timestamp,
                    "input": tool_use.get("input")
                    if isinstance(tool_use.get("input"), (dict, list, str, int, float, bool))
                    else {},
                }
            )
    return calls


def _deterministic_ids(seed: str) -> Tuple[int, int]:
    """Generate deterministic OTEL trace_id (128-bit) and span_id (64-bit) from a seed string."""
    h = hashlib.sha256(seed.encode("utf-8")).digest()
    trace_id = int.from_bytes(h[:16], "big")
    span_id = int.from_bytes(h[16:24], "big")
    # OTEL requires non-zero IDs
    return trace_id or 1, span_id or 1


class _FixedIdGenerator:
    """IdGenerator that returns a pre-determined span_id (and trace_id) exactly once."""

    def __init__(self, trace_id: int, span_id: int):
        self._trace_id = trace_id
        self._span_id = span_id

    def generate_trace_id(self) -> int:
        return self._trace_id

    def generate_span_id(self) -> int:
        return self._span_id


def _create_observation_at(
    langfuse: Langfuse,
    *,
    name: str,
    as_type: str,
    start_time: Optional[datetime],
    parent: Optional[Any] = None,
    input: Optional[Any] = None,
    output: Optional[Any] = None,
    metadata: Optional[Any] = None,
    model: Optional[str] = None,
    usage_details: Optional[Dict[str, int]] = None,
    completion_start_time: Optional[datetime] = None,
    idempotency_seed: Optional[str] = None,
) -> Any:
    # Langfuse's public context-manager API does not expose explicit start_time,
    # so we create the OTEL span ourselves to preserve transcript timestamps.
    if not hasattr(langfuse, "_otel_tracer") or not hasattr(langfuse, "_create_observation_from_otel_span"):
        raise RuntimeError(
            "Installed langfuse SDK does not expose the private observation APIs "
            "required for timestamp-preserving uploads."
        )

    if idempotency_seed and parent is None:
        # Root span: inject a deterministic trace context so re-uploads overwrite
        trace_id, span_id = _deterministic_ids(idempotency_seed)
        span_ctx = otel_trace_api.SpanContext(
            trace_id=trace_id,
            span_id=span_id,
            is_remote=True,
            trace_flags=otel_trace_api.TraceFlags(otel_trace_api.TraceFlags.SAMPLED),
        )
        parent_span = otel_trace_api.NonRecordingSpan(span_ctx)
        context = otel_trace_api.use_span(parent_span)
    else:
        context = (
            otel_trace_api.use_span(parent._otel_span) if parent is not None else nullcontext()
        )

    # When idempotency_seed is provided, temporarily swap in a fixed ID generator
    # so that the child span gets a deterministic span_id.
    saved_id_gen = None
    tracer = langfuse._otel_tracer
    if idempotency_seed and hasattr(tracer, "id_generator"):
        det_trace_id, det_span_id = _deterministic_ids(idempotency_seed + "::span")
        saved_id_gen = tracer.id_generator
        tracer.id_generator = _FixedIdGenerator(det_trace_id, det_span_id)

    try:
        with context:
            otel_span = tracer.start_span(
                name=name,
                start_time=dt_to_ns(start_time),
            )
    finally:
        if saved_id_gen is not None:
            tracer.id_generator = saved_id_gen

    kwargs: Dict[str, Any] = {
        "otel_span": otel_span,
        "as_type": as_type,
        "input": input,
        "output": output,
        "metadata": metadata,
    }
    if as_type == "generation":
        kwargs.update(
            {
                "model": model,
                "usage_details": usage_details,
                "completion_start_time": completion_start_time,
            }
        )

    return langfuse._create_observation_from_otel_span(**kwargs)


def emit_turn(langfuse: Langfuse, session_id: str, turn_num: int, turn: Turn, transcript_path: Path) -> None:
    user_text_raw = extract_text(get_content(turn.user_msg))
    user_text, user_text_meta = truncate_text(user_text_raw)

    last_assistant = turn.assistant_msgs[-1]
    assistant_text_raw = extract_text(get_content(last_assistant))
    assistant_text, assistant_text_meta = truncate_text(assistant_text_raw)

    model = get_model(turn.assistant_msgs[0])
    usage_details = aggregate_usage(turn.assistant_msgs)
    tool_calls = _tool_calls_from_assistants(turn.assistant_msgs)
    assistant_start = min_dt(turn.assistant_timestamps)
    assistant_end = max_dt(turn.assistant_timestamps)
    turn_start = min_dt(
        [turn.user_timestamp, assistant_start]
        + list(turn.tool_result_timestamps_by_id.values())
    )
    turn_end = max_dt(
        [turn.user_timestamp, assistant_end]
        + list(turn.tool_result_timestamps_by_id.values())
    )

    for call in tool_calls:
        if call["id"] and call["id"] in turn.tool_results_by_id:
            out_raw = turn.tool_results_by_id[call["id"]]
            out_str = out_raw if isinstance(out_raw, str) else json.dumps(out_raw, ensure_ascii=False)
            out_trunc, out_meta = truncate_text(out_str)
            call["output"] = out_trunc
            call["output_meta"] = out_meta
            call["end_time"] = turn.tool_result_timestamps_by_id.get(call["id"])
        else:
            call["output"] = None
            call["end_time"] = call.get("timestamp")

    trace_span = _create_observation_at(
        langfuse,
        name=f"Claude Code - Turn {turn_num}",
        as_type="span",
        start_time=turn_start,
        input={"role": "user", "content": user_text},
        metadata={
            "source": "claude-code",
            "session_id": session_id,
            "turn_number": turn_num,
            "user_text": user_text_meta,
            "turn_start": turn_start.isoformat() if turn_start else None,
            "turn_end": turn_end.isoformat() if turn_end else None,
            **build_transcript_metadata(transcript_path),
        },
        idempotency_seed=f"{session_id}::turn::{turn_num}",
    )
    trace_span.update_trace(
        name=f"Claude Code - Turn {turn_num}",
        session_id=session_id,
        tags=["claude-code"],
    )

    turn_seed = f"{session_id}::turn::{turn_num}"
    generation_obs = _create_observation_at(
        langfuse,
        name="Claude Response",
        as_type="generation",
        parent=trace_span,
        start_time=assistant_start or turn_start,
        completion_start_time=assistant_start,
        model=model,
        input={"role": "user", "content": user_text},
        output={"role": "assistant", "content": assistant_text},
        usage_details=usage_details or None,
        metadata={
            "assistant_text": assistant_text_meta,
            "tool_count": len(tool_calls),
            "usage_details": usage_details or None,
            "assistant_start": assistant_start.isoformat() if assistant_start else None,
            "assistant_end": assistant_end.isoformat() if assistant_end else None,
        },
        idempotency_seed=f"{turn_seed}::generation",
    )
    generation_obs.end(end_time=dt_to_ns(assistant_end or turn_end))

    for tool_call in tool_calls:
        input_obj = tool_call["input"]
        if isinstance(input_obj, str):
            input_obj, input_meta = truncate_text(input_obj)
        else:
            input_meta = None

        tool_obs = _create_observation_at(
            langfuse,
            name=f"Tool: {tool_call['name']}",
            as_type="tool",
            parent=trace_span,
            start_time=tool_call.get("timestamp") or assistant_start or turn_start,
            input=input_obj,
            metadata={
                "tool_name": tool_call["name"],
                "tool_id": tool_call["id"],
                "input_meta": input_meta,
                "output_meta": tool_call.get("output_meta"),
                "tool_start": tool_call.get("timestamp").isoformat() if tool_call.get("timestamp") else None,
                "tool_end": tool_call.get("end_time").isoformat() if tool_call.get("end_time") else None,
            },
            idempotency_seed=f"{turn_seed}::tool::{tool_call['id']}",
        )
        tool_obs.update(output=tool_call.get("output"))
        tool_obs.end(end_time=dt_to_ns(tool_call.get("end_time")))

    trace_span.update(output={"role": "assistant", "content": assistant_text})
    trace_span.end(end_time=dt_to_ns(turn_end))


def main() -> int:
    start = time.time()
    debug("Hook started")

    if os.environ.get("TRACE_TO_LANGFUSE", "").lower() != "true":
        return 0

    if IMPORT_ERROR is not None or Langfuse is None or otel_trace_api is None:
        _log("ERROR", f"Langfuse dependencies unavailable: {IMPORT_ERROR}")
        return 0

    public_key = os.environ.get("CC_LANGFUSE_PUBLIC_KEY") or os.environ.get("LANGFUSE_PUBLIC_KEY")
    secret_key = os.environ.get("CC_LANGFUSE_SECRET_KEY") or os.environ.get("LANGFUSE_SECRET_KEY")
    host = os.environ.get("CC_LANGFUSE_BASE_URL") or os.environ.get("LANGFUSE_BASE_URL") or "https://cloud.langfuse.com"

    if not public_key or not secret_key:
        debug("Missing Langfuse credentials; exiting.")
        return 0

    payload = read_hook_payload()
    session_id, transcript_path = extract_session_and_transcript(payload)
    force_replay = extract_force_replay(payload)

    if not session_id or not transcript_path:
        debug("Missing session_id or transcript_path from hook payload; exiting.")
        return 0

    if not transcript_path.exists():
        debug(f"Transcript path does not exist: {transcript_path}")
        return 0

    try:
        langfuse = Langfuse(public_key=public_key, secret_key=secret_key, host=host)
    except Exception as exc:
        _log("ERROR", f"Failed to initialize Langfuse client: {exc}")
        return 0

    if not hasattr(langfuse, "_otel_tracer") or not hasattr(langfuse, "_create_observation_from_otel_span"):
        _log(
            "ERROR",
            "Installed langfuse SDK is missing private observation APIs required for "
            "timestamp-preserving uploads. Keep langfuse>=3.14,<4 pinned or update the hook.",
        )
        return 0

    try:
        with FileLock(LOCK_FILE):
            state = load_state()
            key = state_key(session_id, str(transcript_path))
            session_state = load_session_state(state, key)
            messages = read_jsonl_messages(transcript_path)
            try:
                session_state.offset = transcript_path.stat().st_size
            except Exception:
                pass
            session_state.buffer = ""

            if not messages:
                write_session_state(state, key, session_state)
                save_state(state)
                return 0

            turns = build_turns(messages)
            if not turns:
                write_session_state(state, key, session_state)
                save_state(state)
                return 0

            replay_start_turn = prepare_replay_start(
                session_state,
                total_turns=len(turns),
                session_id=session_id,
                force=force_replay,
            )
            total_to_emit = len(turns) - replay_start_turn
            if force_replay:
                debug(
                    f"Force replay requested for session {session_id}; "
                    f"re-emitting {total_to_emit} turns."
                )

            emitted = 0
            persisted = 0
            for turn in turns[replay_start_turn:]:
                turn_num = replay_start_turn + emitted + 1
                try:
                    emit_turn(langfuse, session_id, turn_num, turn, transcript_path)
                    emitted += 1
                except Exception as exc:
                    debug(f"emit_turn failed: {exc}")
                    break

            if emitted:
                try:
                    langfuse.flush()
                except Exception as exc:
                    debug(f"langfuse.flush failed: {exc}; state not advanced")
                    _log(
                        "WARN",
                        f"Flush failed after building {emitted} turns; replay state was not advanced "
                        f"(session={session_id})",
                    )
                else:
                    persisted = emitted
                    finalize_replay_state(
                        session_state,
                        total_turns=len(turns),
                        replay_start_turn=replay_start_turn,
                        emitted=emitted,
                        force=force_replay,
                    )

            write_session_state(state, key, session_state)
            save_state(state)

        duration = time.time() - start
        info(
            f"Built {emitted} turns, persisted {persisted} turns in {duration:.2f}s "
            f"(session={session_id}, force={force_replay})"
        )
        return 0
    except Exception as exc:
        debug(f"Unexpected failure: {exc}")
        return 0
    finally:
        try:
            langfuse.shutdown()
        except Exception as exc:
            debug(f"langfuse.shutdown failed: {exc}")


if __name__ == "__main__":
    sys.exit(main())
