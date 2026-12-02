"""Reduce recorded Assist pipeline runs into per-stage voice timings.

Stage 4U comparison helper. It reads JSON already returned by
``hab assist runs get <pipeline_id> <run_id>`` (or a list of such payloads) and
computes the stage metrics defined in
``docs/nibbler/stage4u_voice_upstream_review.md``.

This module is deliberately made of pure functions: it never imports Home
Assistant, never opens a network connection, never drives a device and never
writes configuration. It is an evidence reducer, not a benchmark runner.

Capture time is reported separately from post-speech processing:

* ``spoken_ms`` is taken from the ``stt-vad-start``/``stt-vad-end`` payload
  timestamps, which are audio positions in milliseconds.
* ``post_speech_stt_ms`` is wall-clock ``stt-end`` minus ``stt-vad-end`` and
  therefore isolates decode from the capture window.

Transcript and handling accuracy are not computed here because this tool has no
reference labels; pair it with the utterance list from the report.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime
import json
from pathlib import Path
from statistics import median
import sys
from typing import Any, Iterable, Sequence

EVENT_RUN_START = "run-start"
EVENT_RUN_END = "run-end"
EVENT_STT_START = "stt-start"
EVENT_STT_VAD_START = "stt-vad-start"
EVENT_STT_VAD_END = "stt-vad-end"
EVENT_STT_END = "stt-end"
EVENT_INTENT_START = "intent-start"
EVENT_INTENT_PROGRESS = "intent-progress"
EVENT_INTENT_END = "intent-end"
EVENT_TTS_START = "tts-start"
EVENT_TTS_END = "tts-end"
EVENT_WAKE_WORD_END = "wake-word-end"

NUMERIC_FIELDS = (
    "spoken_ms",
    "post_speech_stt_ms",
    "stt_total_ms",
    "intent_ms",
    "response_ready_ms",
    "streaming_start_ms",
    "run_total_ms",
)


class RunFormatError(ValueError):
    """Raised when a payload is not a recognisable pipeline run."""


def _parse_time(value: str) -> datetime:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise RunFormatError(f"invalid event timestamp: {value!r}") from exc


def _events_from_payload(payload: Any) -> list[dict[str, Any]]:
    """Accept a bare event list, a run object, or a ``hab`` result envelope."""

    if isinstance(payload, list):
        events = payload
    elif isinstance(payload, dict) and isinstance(payload.get("events"), list):
        events = payload["events"]
    elif isinstance(payload, dict):
        data = payload.get("data")
        if isinstance(data, dict) and isinstance(data.get("events"), list):
            events = data["events"]
        else:
            raise RunFormatError("payload has no events list")
    else:
        raise RunFormatError("payload is not a JSON object or list")

    if not all(isinstance(event, dict) for event in events):
        raise RunFormatError("events must be JSON objects")
    return events


def load_events(path: str | Path) -> list[dict[str, Any]]:
    """Load one run from a JSON file."""

    try:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise RunFormatError(f"{path}: invalid JSON: {exc}") from exc
    return _events_from_payload(payload)


def _first(events: Iterable[dict[str, Any]], event_type: str) -> dict[str, Any] | None:
    for event in events:
        if event.get("type") == event_type:
            return event
    return None


def _last(events: Iterable[dict[str, Any]], event_type: str) -> dict[str, Any] | None:
    found = None
    for event in events:
        if event.get("type") == event_type:
            found = event
    return found


def _event_time(event: dict[str, Any] | None) -> datetime | None:
    if event is None:
        return None
    timestamp = event.get("timestamp")
    return _parse_time(timestamp) if isinstance(timestamp, str) else None


def _delta_ms(later: dict[str, Any] | None, earlier: dict[str, Any] | None) -> float | None:
    later_time = _event_time(later)
    earlier_time = _event_time(earlier)
    if later_time is None or earlier_time is None:
        return None
    return round((later_time - earlier_time).total_seconds() * 1000, 1)


def _get(data: Any, *path: str) -> Any:
    current = data
    for key in path:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _audio_position_ms(event: dict[str, Any] | None) -> int | float | None:
    """Return the payload audio position in milliseconds."""

    if event is None:
        return None
    value = _get(event, "data", "timestamp")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value


@dataclass
class RunMetrics:
    """Timings and outcome facts for one pipeline run."""

    conversation_id: str | None
    pipeline: str | None
    satellite_id: str | None
    wake_word: str | None
    stt_engine: str | None
    conversation_engine: str | None
    tts_engine: str | None
    transcript: str | None
    response_type: str | None
    response_text: str | None
    tool_calls: list[str]
    acknowledge_override: bool | None
    processed_locally: bool | None
    staged: list[str]
    spoken_ms: float | None
    post_speech_stt_ms: float | None
    stt_total_ms: float | None
    intent_ms: float | None
    response_ready_ms: float | None
    streaming_start_ms: float | None
    run_total_ms: float | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def stage_metrics(events: Sequence[dict[str, Any]]) -> RunMetrics:
    """Compute one run's metrics; missing stages stay ``None``."""

    run_start = _first(events, EVENT_RUN_START)
    if run_start is None:
        raise RunFormatError("run has no run-start event")

    stt_start = _first(events, EVENT_STT_START)
    vad_start = _first(events, EVENT_STT_VAD_START)
    vad_end = _first(events, EVENT_STT_VAD_END)
    stt_end = _first(events, EVENT_STT_END)
    intent_start = _first(events, EVENT_INTENT_START)
    intent_end = _last(events, EVENT_INTENT_END)
    tts_start = _first(events, EVENT_TTS_START)
    tts_end = _last(events, EVENT_TTS_END)
    run_end = _last(events, EVENT_RUN_END)
    wake_word_end = _first(events, EVENT_WAKE_WORD_END)

    spoken: float | None = None
    vad_start_ms = _audio_position_ms(vad_start)
    vad_end_ms = _audio_position_ms(vad_end)
    if isinstance(vad_start_ms, (int, float)) and isinstance(vad_end_ms, (int, float)):
        spoken = round(vad_end_ms - vad_start_ms, 1)

    streaming_start = None
    for event in events:
        if event.get("type") == EVENT_INTENT_PROGRESS and _get(
            event, "data", "tts_start_streaming"
        ) is True:
            streaming_start = _delta_ms(event, vad_end)
            break

    tool_calls: list[str] = []
    for event in events:
        if event.get("type") != EVENT_INTENT_PROGRESS:
            continue
        calls = _get(event, "data", "chat_log_delta", "tool_calls")
        if not isinstance(calls, list):
            continue
        for call in calls:
            name = _get(call, "tool_name")
            if isinstance(name, str) and name not in tool_calls:
                tool_calls.append(name)

    response = _get(intent_end, "data", "intent_output", "response") or {}
    acknowledge = _get(tts_start, "data", "acknowledge_override")

    return RunMetrics(
        conversation_id=_get(run_start, "data", "conversation_id"),
        pipeline=_get(run_start, "data", "pipeline"),
        satellite_id=_get(run_start, "data", "satellite_id"),
        wake_word=_get(wake_word_end, "data", "wake_word_output", "wake_word_phrase"),
        stt_engine=_get(stt_start, "data", "engine"),
        conversation_engine=_get(intent_start, "data", "engine"),
        tts_engine=_get(tts_start, "data", "engine"),
        transcript=_get(stt_end, "data", "stt_output", "text"),
        response_type=_get(response, "response_type"),
        response_text=_get(response, "speech", "plain", "speech"),
        tool_calls=tool_calls,
        acknowledge_override=acknowledge if isinstance(acknowledge, bool) else None,
        processed_locally=_get(intent_end, "data", "processed_locally"),
        staged=[str(event.get("type")) for event in events],
        spoken_ms=spoken,
        post_speech_stt_ms=_delta_ms(stt_end, vad_end),
        stt_total_ms=_delta_ms(stt_end, stt_start),
        intent_ms=_delta_ms(intent_end, intent_start),
        response_ready_ms=_delta_ms(tts_end, vad_end),
        streaming_start_ms=streaming_start,
        run_total_ms=_delta_ms(run_end, run_start),
    )


def _group_key(metrics: RunMetrics) -> str:
    stt = metrics.stt_engine or "no-stt"
    agent = metrics.conversation_engine or "no-agent"
    return f"{stt} + {agent}"


def summarize(runs: Sequence[RunMetrics]) -> dict[str, dict[str, Any]]:
    """Group runs by STT and conversation engine and report median/min/max."""

    groups: dict[str, list[RunMetrics]] = {}
    for metrics in runs:
        groups.setdefault(_group_key(metrics), []).append(metrics)

    summary: dict[str, dict[str, Any]] = {}
    for name, members in sorted(groups.items()):
        stats: dict[str, Any] = {"runs": len(members)}
        for field_name in NUMERIC_FIELDS:
            values = [
                value
                for value in (getattr(member, field_name) for member in members)
                if value is not None
            ]
            if values:
                stats[field_name] = {
                    "n": len(values),
                    "median": round(median(values), 1),
                    "min": round(min(values), 1),
                    "max": round(max(values), 1),
                }
        summary[name] = stats
    return summary


def reduce_paths(paths: Sequence[str | Path]) -> dict[str, Any]:
    """Load, reduce and summarise one or more run files."""

    runs: list[RunMetrics] = []
    for path in paths:
        runs.append(stage_metrics(load_events(path)))
    return {
        "runs": [run.to_dict() for run in runs],
        "groups": summarize(runs),
    }


def _format_text(result: dict[str, Any]) -> str:
    lines: list[str] = []
    for run in result["runs"]:
        lines.append(
            f"{run['conversation_id'] or '?'} | "
            f"{run['stt_engine'] or 'no-stt'} + "
            f"{run['conversation_engine'] or 'no-agent'} | "
            f"spoken={run['spoken_ms']} ms "
            f"post_stt={run['post_speech_stt_ms']} ms "
            f"intent={run['intent_ms']} ms "
            f"ready={run['response_ready_ms']} ms "
            f"ack={run['acknowledge_override']}"
        )
    for name, stats in result["groups"].items():
        parts = [f"{name} (n={stats['runs']})"]
        for field_name in NUMERIC_FIELDS:
            if field_name in stats:
                field = stats[field_name]
                parts.append(f"{field_name} median={field['median']}")
        lines.append(" | ".join(parts))
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Reduce recorded Assist pipeline runs into stage timings."
    )
    parser.add_argument(
        "paths",
        nargs="+",
        help="JSON files from `hab assist runs get` (run object or envelope)",
    )
    parser.add_argument(
        "--text",
        action="store_true",
        help="print a human-readable table instead of JSON",
    )
    args = parser.parse_args(argv)

    try:
        result = reduce_paths(args.paths)
    except (OSError, RunFormatError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if args.text:
        print(_format_text(result))
    else:
        print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
