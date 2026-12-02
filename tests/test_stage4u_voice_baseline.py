"""Regressions for the Stage 4U read-only voice timing reducer."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "stage4u_voice_baseline.py"
_SPEC = importlib.util.spec_from_file_location("stage4u_voice_baseline", _SCRIPT)
if _SPEC is None or _SPEC.loader is None:
    raise RuntimeError(f"cannot load {_SCRIPT}")
stage4u = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = stage4u
_SPEC.loader.exec_module(stage4u)

_BASE = datetime(2026, 12, 1, 12, 0, 0, tzinfo=timezone.utc)


def _event(offset_ms: int, event_type: str, data: object = None) -> dict[str, object]:
    return {
        "type": event_type,
        "timestamp": (
            _BASE + timedelta(milliseconds=offset_ms)
        ).isoformat(),
        "data": data,
    }


def _voice_run() -> list[dict[str, object]]:
    return [
        _event(
            0,
            "run-start",
            {
                "conversation_id": "conv-1",
                "pipeline": "pipe-1",
                "satellite_id": "assist_satellite.test",
            },
        ),
        _event(10, "stt-start", {"engine": "stt.faster_whisper"}),
        _event(600, "stt-vad-start", {"timestamp": 500}),
        _event(2700, "stt-vad-end", {"timestamp": 2500}),
        _event(3500, "stt-end", {"stt_output": {"text": " set the lights to orange."}}),
        _event(
            3501,
            "intent-start",
            {"engine": "conversation.home_assistant"},
        ),
        _event(
            3502,
            "intent-progress",
            {"chat_log_delta": {"tool_calls": [{"tool_name": "HassLightSet"}]}},
        ),
        _event(
            3601,
            "intent-end",
            {
                "processed_locally": True,
                "intent_output": {
                    "response": {
                        "response_type": "action_done",
                        "speech": {"plain": {"speech": "Color set"}},
                    }
                },
            },
        ),
        _event(
            3602,
            "tts-start",
            {
                "engine": "tts.piper",
                "acknowledge_override": True,
            },
        ),
        _event(3700, "tts-end", {"tts_output": {"mime_type": "audio/x-wav"}}),
        _event(3710, "run-end", None),
    ]


def _streaming_run() -> list[dict[str, object]]:
    return [
        _event(0, "run-start", {"conversation_id": "conv-2", "pipeline": "pipe-1"}),
        _event(0, "stt-start", {"engine": "stt.faster_whisper"}),
        _event(100, "stt-vad-start", {"timestamp": 100}),
        _event(1100, "stt-vad-end", {"timestamp": 1100}),
        _event(1500, "stt-end", {"stt_output": {"text": " effects"}}),
        _event(1501, "intent-start", {"engine": "conversation.nibbler_ai"}),
        _event(2500, "intent-progress", {"tts_start_streaming": True}),
        _event(
            4000,
            "intent-end",
            {
                "processed_locally": False,
                "intent_output": {"response": {"response_type": "action_done"}},
            },
        ),
        _event(4001, "tts-start", {"engine": "tts.piper", "acknowledge_override": False}),
        _event(4100, "tts-end", {"tts_output": {}}),
        _event(4110, "run-end", None),
    ]


class Stage4UVoiceBaselineTests(unittest.TestCase):
    def test_full_run_metrics(self) -> None:
        metrics = stage4u.stage_metrics(_voice_run())
        self.assertEqual(metrics.spoken_ms, 2000)
        self.assertEqual(metrics.post_speech_stt_ms, 800)
        self.assertEqual(metrics.stt_total_ms, 3490)
        self.assertEqual(metrics.intent_ms, 100)
        self.assertEqual(metrics.response_ready_ms, 1000)
        self.assertEqual(metrics.run_total_ms, 3710)
        self.assertIsNone(metrics.streaming_start_ms)
        self.assertTrue(metrics.acknowledge_override)
        self.assertEqual(metrics.transcript, " set the lights to orange.")
        self.assertEqual(metrics.response_type, "action_done")
        self.assertEqual(metrics.tool_calls, ["HassLightSet"])
        self.assertTrue(metrics.processed_locally)

    def test_streaming_start_and_no_vad_payload_rounding(self) -> None:
        metrics = stage4u.stage_metrics(_streaming_run())
        self.assertEqual(metrics.spoken_ms, 1000)
        self.assertEqual(metrics.post_speech_stt_ms, 400)
        self.assertEqual(metrics.streaming_start_ms, 1400)
        self.assertFalse(metrics.acknowledge_override)

    def test_text_only_run_keeps_unknown_stages_none(self) -> None:
        events = [
            _event(0, "run-start", {"conversation_id": "conv-3"}),
            _event(5, "intent-start", {"engine": "conversation.nibbler_ai"}),
            _event(25, "intent-end", {"intent_output": {"response": {}}}),
            _event(30, "run-end", None),
        ]
        metrics = stage4u.stage_metrics(events)
        self.assertIsNone(metrics.spoken_ms)
        self.assertIsNone(metrics.post_speech_stt_ms)
        self.assertIsNone(metrics.response_ready_ms)
        self.assertEqual(metrics.intent_ms, 20)
        self.assertEqual(metrics.run_total_ms, 30)

    def test_payload_shapes(self) -> None:
        events = _voice_run()
        self.assertEqual(stage4u._events_from_payload(events), events)
        self.assertEqual(stage4u._events_from_payload({"events": events}), events)
        self.assertEqual(
            stage4u._events_from_payload({"data": {"events": events}}), events
        )
        with self.assertRaises(stage4u.RunFormatError):
            stage4u._events_from_payload({"data": {"pipeline_runs": []}})
        with self.assertRaises(stage4u.RunFormatError):
            stage4u._events_from_payload("nope")

    def test_run_without_start_is_rejected(self) -> None:
        with self.assertRaises(stage4u.RunFormatError):
            stage4u.stage_metrics([_event(0, "stt-start")])

    def test_summary_groups_and_medians(self) -> None:
        runs = [stage4u.stage_metrics(_voice_run()), stage4u.stage_metrics(_streaming_run())]
        summary = stage4u.summarize(runs)
        self.assertEqual(
            set(summary),
            {
                "stt.faster_whisper + conversation.home_assistant",
                "stt.faster_whisper + conversation.nibbler_ai",
            },
        )
        intent_field = summary["stt.faster_whisper + conversation.nibbler_ai"]["intent_ms"]
        self.assertEqual(intent_field["n"], 1)
        self.assertEqual(intent_field["median"], 2499)

        same = [stage4u.stage_metrics(_voice_run()), stage4u.stage_metrics(_voice_run())]
        grouped = stage4u.summarize(same)
        self.assertEqual(
            grouped["stt.faster_whisper + conversation.home_assistant"]["intent_ms"]["n"], 2
        )
        self.assertEqual(
            grouped["stt.faster_whisper + conversation.home_assistant"]["intent_ms"]["median"],
            100,
        )

    def test_cli_reads_hab_envelope(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "run.json"
            path.write_text(json.dumps({"data": {"events": _voice_run()}}), encoding="utf-8")
            buffer = io.StringIO()
            with redirect_stdout(buffer):
                code = stage4u.main([str(path)])
        self.assertEqual(code, 0)
        payload = json.loads(buffer.getvalue())
        self.assertEqual(payload["runs"][0]["spoken_ms"], 2000)
        self.assertIn("groups", payload)


if __name__ == "__main__":
    unittest.main()
