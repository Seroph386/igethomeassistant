"""Isolated Stage 4O/4R runtime validation against real Home Assistant APIs.

This runner boots a disposable Home Assistant 2026.11.3 instance in a temporary
directory, copies only the checkpoint's ``custom_components/nibbler`` source,
creates a config entry through the real config flow, and exercises the real
conversation, Assist pipeline, options-flow and service-registry code paths.

It is not an offline mock of Home Assistant. The only substitutions are:
  * synthetic users, states, devices and pipelines;
  * absent optional audio libraries, when they are not installed;
  * no network-bound inference client (the checkpoint's FakeOllamaClient).

No production Home Assistant configuration, credentials, devices or Ollama
endpoint are read or contacted.
"""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import shutil
import sys
import tempfile
import traceback
import types
from typing import Any, Iterator
from unittest.mock import AsyncMock, patch

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURE_PATH = REPO_ROOT / "harness" / "runtime_fixtures" / "stage4o.json"
DOMAIN = "nibbler"
AGENT_ID = "conversation.validation_nibbler"


def _install_optional_audio_stubs() -> list[str]:
    """Stub only missing optional audio imports used by Assist pipeline setup.

    The INTENT-stage harness never processes audio. CI installs real Home
    Assistant dependencies; these placeholders exist for minimal local runs and
    are always recorded in the evidence artifact.
    """

    stubbed: list[str] = []
    for module_name, class_name in (
        ("pymicro_vad", "MicroVad"),
        ("pyspeex_noise", "AudioProcessor"),
    ):
        try:
            __import__(module_name)
        except ImportError:
            module = types.ModuleType(module_name)
            setattr(module, class_name, type(class_name, (), {}))
            sys.modules[module_name] = module
            stubbed.append(f"{module_name}.{class_name}")
    return stubbed


AUDIO_STUBS = _install_optional_audio_stubs()

from homeassistant import bootstrap, config_entries as ce  # noqa: E402
from homeassistant.components import assist_pipeline, conversation  # noqa: E402
from homeassistant.components.assist_pipeline.models import PipelineEventType  # noqa: E402
from homeassistant.components.assist_pipeline.runtime import KEY_ASSIST_PIPELINE  # noqa: E402
from homeassistant.components.assist_pipeline.run import PipelineInput, PipelineRun  # noqa: E402
from homeassistant.const import EVENT_CALL_SERVICE  # noqa: E402
from homeassistant.const import __version__ as HA_VERSION  # noqa: E402
from homeassistant.core import Context, HomeAssistant  # noqa: E402
from homeassistant.core_config import async_process_ha_core_config  # noqa: E402
from homeassistant.data_entry_flow import FlowResultType  # noqa: E402
from homeassistant.exceptions import ServiceValidationError  # noqa: E402
from homeassistant.helpers import chat_session, device_registry as dr, entity_registry as er  # noqa: E402
from homeassistant.loader import async_setup as loader_setup  # noqa: E402
import homeassistant.requirements as ha_requirements  # noqa: E402
from homeassistant.setup import async_setup_component  # noqa: E402

from custom_components.nibbler import async_setup_entry as integration_async_setup_entry  # noqa: E402
from custom_components.nibbler.const import SERVICE_RECORD_OUTCOME  # noqa: E402
from custom_components.nibbler.conversation import NibblerConversationEntity  # noqa: E402
from custom_components.nibbler.core.models import Origin, ScriptResponse, TurnInput  # noqa: E402
from custom_components.nibbler.core.response_policy import ResponsePolicyConfig  # noqa: E402
from custom_components.nibbler.schemas import option_suggestions  # noqa: E402


def jsonable(value: Any) -> Any:
    """Convert runtime objects into JSON-serializable evidence values."""

    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, datetime):
        return value.isoformat()
    if hasattr(value, "value") and isinstance(getattr(value, "value"), (str, int, float)):
        return getattr(value, "value")
    if isinstance(value, dict):
        return {str(key): jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [jsonable(item) for item in value]
    if hasattr(value, "__dataclass_fields__"):
        return jsonable(asdict(value))
    return str(value)


@dataclass
class Objective:
    id: int
    name: str
    expected: str
    checks: list[dict[str, Any]] = field(default_factory=list)
    evidence: dict[str, Any] = field(default_factory=dict)

    @property
    def failures(self) -> list[dict[str, Any]]:
        return [item for item in self.checks if not item["passed"]]

    @property
    def status(self) -> str:
        return "fail" if self.failures else "pass"

    def check(
        self,
        name: str,
        passed: bool,
        detail: Any,
        *,
        category: str = "integration",
    ) -> None:
        self.checks.append(
            {
                "name": name,
                "passed": bool(passed),
                "detail": jsonable(detail),
                "category": category,
            }
        )


class Stage4OValidator:
    """Run the Stage 4O objectives plus Stage 4R response lifecycle in one disposable HA instance."""

    def __init__(self) -> None:
        self.fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        default_artifact_dir = Path(tempfile.gettempdir()) / "stage4o-evidence"
        self.artifact_dir = Path(
            os.environ.get("STAGE4O_ARTIFACT_DIR", str(default_artifact_dir))
        ).resolve()
        self.artifact_dir.mkdir(parents=True, exist_ok=True)

        self.hass: HomeAssistant | None = None
        self.config_dir: Path | None = None
        self.entry: Any = None
        self.users: dict[str, Any] = {}
        self.pipelines: dict[str, Any] = {}
        self.setup_results: dict[str, bool] = {}
        self.objectives: dict[int, Objective] = {}
        self.agent_calls: list[dict[str, Any]] = []
        self.decisions: list[dict[str, Any]] = []
        self.gateway_calls: list[dict[str, Any]] = []
        self.service_calls: list[dict[str, Any]] = []
        self.pipeline_events: list[dict[str, Any]] = []
        self.conversation_traces: list[dict[str, Any]] = []
        self.api_limitations: list[dict[str, str]] = []
        self.notes: list[str] = []
        self.log_errors: list[str] = []
        self.harness_error: dict[str, Any] | None = None

        self._original_agent_process: Any = None
        self._original_handle: Any = None
        self._original_gateway_call: Any = None
        self._service_unsub: Any = None
        self._log_handler: logging.Handler | None = None

        for index, name, expected in self._objective_definitions():
            self.objectives[index] = Objective(index, name, expected)

    @staticmethod
    def _objective_definitions() -> tuple[tuple[int, str, str], ...]:
        return (
            (1, "Custom integration loading", "Real HA loads nibbler, registers the domain action and reaches LOADED state."),
            (2, "Config-entry creation and options flow", "Real user flow creates an entry and the real options flow updates and reloads it."),
            (3, "Conversation entity registration and selection", "A selectable conversation entity is registered and retrievable as an agent."),
            (4, "Actual Assist pipeline routing", "A real PipelineRun with the Nibbler engine produces Nibbler output and real pipeline events."),
            (5, "Native-first versus direct conversation-agent invocation", "Native-first local intents terminate before Nibbler; direct conversation reaches Nibbler."),
            (6, "Conversation ID retention", "Pipeline and direct turns retain the supplied conversation ID."),
            (7, "Contextual continuation and clarification ownership", "Nibbler-owned pending choices survive one turn and are only consumed by the same caller."),
            (8, "Native commands during pending contextual conversations", "Native-first native commands do not become Nibbler effect execution; direct native turns disarm context."),
            (9, "Concurrent sessions and caller/equipment isolation", "Concurrent caller and equipment sessions keep distinct session keys and context."),
            (10, "Synthetic capability discovery and target resolution", "Live synthetic capabilities drive discovery; resolution failures remain fail-closed."),
            (11, "Trusted versus unverified outcome ingestion", "Public service calls are rejected; trusted matching outcomes seed only the exact caller."),
            (12, "Integration unload, reload and failure cleanup", "Unload removes runtime state, reload restores it and failed setup leaves no stale runtime."),
            (13, "Enforcement of all existing execution interlocks", "Apply routes, gateway, authorization verifier, inference and public outcome interlocks hold."),
            (14, "Stage 4R quiet success through Assist lifecycle", "A successful same-area observable apply completes with empty speech and leaves the next Assist request ready."),
            (15, "Agent-owned continuation prevents native intent bypass", "An agent-owned Assist turn skips local intents, reaches the selected agent, disarms pending context and executes nothing."),
        )

    @property
    def runtime(self) -> Any:
        return self.hass.data[DOMAIN][self.entry.entry_id]

    def _install_log_capture(self) -> None:
        class Handler(logging.Handler):
            def __init__(self, sink: list[str]) -> None:
                super().__init__(level=logging.ERROR)
                self.sink = sink

            def emit(self, record: logging.LogRecord) -> None:
                text = record.getMessage()
                if "nibbler" in text.lower() or record.name.startswith("custom_components.nibbler"):
                    self.sink.append(f"{record.name}: {text}")

        self._log_handler = Handler(self.log_errors)
        logging.getLogger().addHandler(self._log_handler)

    @contextmanager
    def _no_nibbler_log_errors(self) -> Iterator[None]:
        before = len(self.log_errors)
        yield
        if len(self.log_errors) > before:
            self.objectives[1].check(
                "no Nibbler ERROR log records",
                False,
                self.log_errors[before:],
            )

    async def run(self) -> int:
        try:
            self._install_log_capture()
            await self._bootstrap()
            await self._create_entry()
            await self._configure_options()
            await self._install_instrumentation()
            await self._create_pipelines()

            await self._objective_1()
            await self._objective_2()
            await self._objective_3()
            await self._objective_4()
            await self._objective_5()
            await self._objective_6()
            await self._objective_7()
            await self._objective_8()
            await self._objective_9()
            await self._objective_10()
            await self._objective_11()
            await self._objective_12()
            await self._objective_13()
            await self._objective_14()
            await self._objective_15()
            self._record_common_limitations()
        except Exception as exc:  # artifact still records the failure
            self.harness_error = {
                "type": type(exc).__name__,
                "message": str(exc),
                "traceback": traceback.format_exc(),
            }
            for objective in self.objectives.values():
                if not objective.checks:
                    objective.check(
                        "harness completed without exception",
                        False,
                        f"{type(exc).__name__}: {exc}",
                        category="fixture_or_ci",
                    )
        finally:
            await self._restore_instrumentation()
            await self._stop_hass()
            self._cleanup_config_dir()
            if self._log_handler is not None:
                logging.getLogger().removeHandler(self._log_handler)
            self._write_artifacts()

        return sum(len(objective.failures) for objective in self.objectives.values())

    async def _bootstrap(self) -> None:
        if os.environ.get("STAGE4O_SKIP_REQUIREMENTS") == "1":
            async def no_requirement_install(*args: Any, **kwargs: Any) -> None:
                return None

            ha_requirements.async_get_integration_with_requirements = no_requirement_install

        self.config_dir = Path(tempfile.mkdtemp(prefix="stage4o-runtime-"))
        custom_components = self.config_dir / "custom_components" / DOMAIN
        custom_components.parent.mkdir(parents=True)
        shutil.copytree(REPO_ROOT / "custom_components" / DOMAIN, custom_components)

        self.hass = HomeAssistant(str(self.config_dir))
        self.hass.config_entries = ce.ConfigEntries(self.hass, {})
        loader_setup(self.hass)
        await bootstrap.async_load_base_functionality(self.hass)
        await async_process_ha_core_config(self.hass, {})
        self.hass.config.language = "en"
        self.hass.config.country = "US"

        for name in self.fixture["users"]:
            self.users[name] = await self.hass.auth.async_create_user(name)

        for item in self.fixture["entities"]:
            entity_id = item["entity_id"]
            self.hass.states.async_set(
                entity_id,
                "on",
                {
                    "friendly_name": item["friendly_name"],
                    "effect_list": list(item["effect_list"]),
                },
            )

        for domain in ("homeassistant", "conversation", "assist_pipeline", "light", DOMAIN):
            self.setup_results[domain] = bool(
                await async_setup_component(self.hass, domain, {})
            )
            await self.hass.async_block_till_done()

    async def _create_entry(self) -> None:
        result = await self.hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": "user"},
            data=dict(self.fixture["settings"]),
        )
        await self.hass.async_block_till_done()
        self.entry = result["result"]
        self.config_flow_result = {
            "type": jsonable(result.get("type")),
            "title": result.get("title"),
            "entry_id": self.entry.entry_id,
        }

    async def _configure_options(self) -> None:
        result = await self.hass.config_entries.options.async_init(self.entry.entry_id)
        self.options_form_result = {
            "type": jsonable(result.get("type")),
            "errors": jsonable(result.get("errors")),
        }
        suggestions = option_suggestions(self.entry.data, self.entry.options)
        user_input = dict(suggestions)
        user_input.update(self.fixture["option_overrides"])
        result = await self.hass.config_entries.options.async_configure(
            result["flow_id"], user_input=user_input
        )
        await self.hass.async_block_till_done()
        self.options_result = {
            "type": jsonable(result.get("type")),
            "errors": jsonable(result.get("errors")),
            "options": jsonable(self.entry.options),
        }

    async def _install_instrumentation(self) -> None:
        runtime = self.runtime

        self._original_agent_process = NibblerConversationEntity.async_process
        original_agent_process = self._original_agent_process

        async def traced_agent_process(entity: NibblerConversationEntity, user_input: Any) -> Any:
            before = len(self.gateway_calls)
            record: dict[str, Any] = {
                "text": user_input.text,
                "conversation_id": user_input.conversation_id,
                "agent_id": user_input.agent_id,
                "device_id": user_input.device_id,
                "satellite_id": user_input.satellite_id,
                "context_user_id": getattr(user_input.context, "user_id", None),
                "language": user_input.language,
            }
            self.agent_calls.append(record)
            result = await original_agent_process(entity, user_input)
            record["gateway_calls_added"] = len(self.gateway_calls) - before
            return result

        NibblerConversationEntity.async_process = traced_agent_process

        self._instrument_runtime(runtime)

        def record_service_call(event: Any) -> None:
            data = event.data or {}
            self.service_calls.append(
                {
                    "domain": data.get("domain"),
                    "service": data.get("service"),
                }
            )

        self._service_unsub = self.hass.bus.async_listen(
            EVENT_CALL_SERVICE, record_service_call
        )

    def _instrument_runtime(self, runtime: Any) -> None:
        """Attach decision/gateway tracing to the current config-entry runtime."""

        original_handle = runtime.router.handle
        self._original_handle = original_handle

        async def traced_handle(turn: TurnInput) -> Any:
            decision = await original_handle(turn)
            self.decisions.append(
                {
                    "text": turn.text,
                    "conversation_id": turn.conversation_id,
                    "origin": jsonable(turn.origin),
                    "equipment_key": turn.equipment_key,
                    "caller_key": turn.caller_key,
                    "invocation": turn.invocation,
                    "agent_owned_continuation": turn.agent_owned_continuation,
                    "route": jsonable(decision.route),
                    "speech": decision.speech,
                    "notes": jsonable(decision.notes),
                    "continue_conversation": decision.continue_conversation,
                    "execution_owner": jsonable(decision.execution_owner),
                    "ollama_requested": decision.ollama_requested,
                    "response_mode": jsonable(getattr(decision, "response_mode", None)),
                    "response_policy_evidence": jsonable(
                        getattr(decision, "response_policy_evidence", None)
                    ),
                    "session_key": jsonable(decision.session_key),
                    "telemetry_events": jsonable(
                        decision.telemetry.get("events", [])
                        if isinstance(decision.telemetry, dict)
                        else []
                    ),
                }
            )
            return decision

        runtime.router.handle = traced_handle

        self._original_gateway_call = runtime.gateway.async_call
        original_gateway_call = self._original_gateway_call

        async def traced_gateway_call(domain: str, service: str, **kwargs: Any) -> Any:
            response = await original_gateway_call(domain, service, **kwargs)
            self.gateway_calls.append(
                {
                    "domain": domain,
                    "service": service,
                    "target": jsonable(kwargs.get("target")),
                    "data": jsonable(kwargs.get("data")),
                    "status": jsonable(response.status),
                    "message": response.message,
                }
            )
            return response

        runtime.gateway.async_call = traced_gateway_call

    async def _create_pipelines(self) -> None:
        store = self.hass.data[KEY_ASSIST_PIPELINE].pipeline_store
        base = {
            "language": "en",
            "conversation_language": "en",
            "stt_engine": None,
            "stt_language": None,
            "tts_engine": None,
            "tts_language": None,
            "tts_voice": None,
            "wake_word_entity": None,
            "wake_word_id": None,
        }
        for spec in self.fixture["pipelines"]:
            pipeline = await store.async_create_item(
                {
                    **base,
                    "name": spec["name"],
                    "conversation_engine": spec["conversation_engine"],
                    "prefer_local_intents": spec["prefer_local_intents"],
                }
            )
            self.pipelines[spec["key"]] = pipeline

    def _user(self, name: str | None) -> Any | None:
        return self.users.get(name) if name else None

    async def run_pipeline(
        self,
        pipeline_key: str,
        text: str,
        conversation_id: str,
        *,
        user_name: str | None = None,
        device_id: str | None = None,
        satellite_id: str | None = None,
    ) -> dict[str, Any]:
        user = self._user(user_name)
        context = Context(user_id=user.id if user else None)
        events: list[Any] = []
        pipeline = self.pipelines[pipeline_key]
        run = PipelineRun(
            self.hass,
            context=context,
            pipeline=pipeline,
            start_stage=assist_pipeline.models.PipelineStage.INTENT,
            end_stage=assist_pipeline.models.PipelineStage.INTENT,
            event_callback=events.append,
        )
        with chat_session.async_get_chat_session(
            self.hass, conversation_id, context=context if user else None
        ) as session:
            pipeline_input = PipelineInput(
                run=run,
                session=session,
                intent_input=text,
                device_id=device_id,
                satellite_id=satellite_id,
            )
            await pipeline_input.execute(validate=True)

        serialized_events: list[dict[str, Any]] = []
        intent_end: dict[str, Any] = {}
        for event in events:
            item = {
                "type": jsonable(event.type),
                "data": jsonable(event.data),
                "timestamp": event.timestamp,
            }
            serialized_events.append(item)
            self.pipeline_events.append(
                {
                    "pipeline": pipeline_key,
                    "conversation_id": conversation_id,
                    "text": text,
                    **item,
                }
            )
            if event.type == PipelineEventType.INTENT_END:
                intent_end = jsonable(event.data) or {}

        output = intent_end.get("intent_output") or {}
        response = output.get("response") or {}
        speech_data = response.get("speech") or {}
        speech = speech_data.get("plain", {}).get("speech", "") if isinstance(speech_data, dict) else ""
        trace = {
            "mode": "pipeline",
            "pipeline": pipeline_key,
            "conversation_engine": pipeline.conversation_engine,
            "prefer_local_intents": pipeline.prefer_local_intents,
            "text": text,
            "conversation_id": conversation_id,
            "context_user_name": user_name,
            "device_id": device_id,
            "satellite_id": satellite_id,
            "processed_locally": intent_end.get("processed_locally"),
            "speech": speech,
            "response_type": response.get("response_type"),
            "output_conversation_id": output.get("conversation_id"),
            "continue_conversation": output.get("continue_conversation"),
            "events": [item["type"] for item in serialized_events],
        }
        self.conversation_traces.append(trace)
        return trace

    async def direct_converse(
        self,
        text: str,
        conversation_id: str,
        *,
        user_name: str | None = None,
        device_id: str | None = None,
        satellite_id: str | None = None,
    ) -> dict[str, Any]:
        user = self._user(user_name)
        context = Context(user_id=user.id if user else None)
        result = await conversation.async_converse(
            self.hass,
            text,
            conversation_id,
            context,
            language="en",
            agent_id=AGENT_ID,
            device_id=device_id,
            satellite_id=satellite_id,
        )
        speech = result.response.speech.get("plain", {}).get("speech", "")
        trace = {
            "mode": "direct_conversation",
            "text": text,
            "conversation_id": conversation_id,
            "context_user_name": user_name,
            "device_id": device_id,
            "satellite_id": satellite_id,
            "returned_conversation_id": result.conversation_id,
            "speech": speech,
            "response_type": jsonable(result.response.response_type),
            "continue_conversation": result.continue_conversation,
        }
        self.conversation_traces.append(trace)
        return trace

    async def session_state(
        self,
        text: str,
        conversation_id: str,
        *,
        user_name: str | None = None,
        device_id: str | None = None,
        satellite_id: str | None = None,
    ) -> dict[str, Any] | None:
        user = self._user(user_name)
        if user and not (device_id or satellite_id):
            origin = Origin(kind="user", id=user.id)
            context_user_id = user.id
        else:
            origin = Origin(kind="anonymous")
            context_user_id = user.id if user else None
        turn = TurnInput(
            text=text,
            conversation_id=conversation_id,
            origin=origin,
            device_id=device_id,
            satellite_id=satellite_id,
            context_user_id=context_user_id,
            invocation="unknown",
        )
        session = await self.runtime.router.sessions.get(turn)
        if session is None:
            return None
        return {
            "key": "|".join(session.key),
            "conversation_id": session.conversation_id,
            "origin_key": session.origin_key,
            "equipment_key": session.equipment_key,
            "caller_key": session.caller_key,
            "awaiting_followup": session.awaiting_followup,
            "has_single_use_token": bool(session.single_use_token),
            "pending_count": len(session.pending_choices),
            "last_target_entity": (
                session.last_target.entity_id if session.last_target else None
            ),
            "last_effect_key": (
                session.last_effect.resolved_effect if session.last_effect else None
            ),
            "actionable_target_entity": (
                session.actionable_target.entity_id if session.actionable_target else None
            ),
            "handoff_binding": session.handoff_binding,
            "processed_events": jsonable(session.processed_events),
            "last_event_id": session.last_event_id,
            "refusal_memory": session.refusal_memory,
            "last_route": session.last_route,
        }

    def _last_decision(self) -> dict[str, Any]:
        return self.decisions[-1] if self.decisions else {}

    def _reset_target(self, entity_id: str = "light.validation_target") -> None:
        item = next(
            entry for entry in self.fixture["entities"] if entry["entity_id"] == entity_id
        )
        self.hass.states.async_set(
            entity_id,
            "on",
            {
                "friendly_name": item["friendly_name"],
                "effect_list": list(item["effect_list"]),
            },
        )

    def _outcome_payload(self, key: str) -> dict[str, Any]:
        payload = json.loads(json.dumps(self.fixture["outcomes"][key]))
        for name, user in self.users.items():
            placeholder = f"__{name.upper().replace('-', '_')}__"
            if payload.get("origin_id") == placeholder:
                payload["origin_id"] = user.id
        return payload

    async def _objective_1(self) -> None:
        objective = self.objectives[1]
        objective.check(
            "all required domains set up",
            all(self.setup_results.values()),
            self.setup_results,
        )
        objective.check(
            "domain action registered by real setup",
            self.hass.services.has_service(DOMAIN, SERVICE_RECORD_OUTCOME),
            f"{DOMAIN}.{SERVICE_RECORD_OUTCOME}",
        )
        objective.check(
            "user flow created a config entry",
            self.config_flow_result["type"] == jsonable(FlowResultType.CREATE_ENTRY),
            self.config_flow_result,
        )
        objective.check(
            "config entry loaded",
            str(self.entry.state) == "ConfigEntryState.LOADED",
            str(self.entry.state),
        )
        objective.check(
            "no Nibbler ERROR log records",
            not self.log_errors,
            self.log_errors,
        )
        objective.evidence = {
            "setup_results": self.setup_results,
            "config_flow": self.config_flow_result,
            "entry_state": str(self.entry.state),
            "domain_services": [
                f"{DOMAIN}.{service}"
                for service in self.hass.services.async_services().get(DOMAIN, {})
            ],
        }

    async def _objective_2(self) -> None:
        objective = self.objectives[2]
        objective.check(
            "options flow showed a form",
            self.options_form_result["type"] == jsonable(FlowResultType.FORM),
            self.options_form_result,
        )
        objective.check(
            "options flow created updated options",
            self.options_result["type"] == jsonable(FlowResultType.CREATE_ENTRY),
            self.options_result,
        )
        objective.check(
            "approved option override applied",
            self.entry.options.get("max_choices") == self.fixture["option_overrides"]["max_choices"],
            self.entry.options.get("max_choices"),
        )
        objective.check(
            "authorization-relevant config entry data unchanged",
            self.entry.data["ollama_base_url"] == self.fixture["settings"]["ollama_base_url"],
            self.entry.data["ollama_base_url"],
        )
        objective.check(
            "entry remained loaded after option reload",
            str(self.entry.state) == "ConfigEntryState.LOADED",
            str(self.entry.state),
        )
        objective.evidence = {
            "options_form": self.options_form_result,
            "options_result": self.options_result,
            "entry_data_name": self.entry.data["name"],
        }

    async def _objective_3(self) -> None:
        objective = self.objectives[3]
        state = self.hass.states.get(AGENT_ID)
        registry_entry = er.async_get(self.hass).async_get(AGENT_ID)
        agent = conversation.async_get_agent(self.hass, AGENT_ID)
        supported = list(getattr(agent, "supported_languages", []) or [])
        objective.check("conversation entity state exists", state is not None, state)
        objective.check(
            "entity registry entry exists with stable unique ID",
            registry_entry is not None
            and registry_entry.unique_id == f"{self.entry.entry_id}_conversation",
            jsonable(registry_entry),
        )
        objective.check("agent is selectable through HA", agent is not None, type(agent).__name__)
        objective.check("agent advertises English", supported == ["en"], supported)
        objective.evidence = {
            "agent_id": AGENT_ID,
            "state": jsonable(state),
            "registry_entry": jsonable(registry_entry),
            "supported_languages": supported,
        }

    async def _objective_4(self) -> None:
        objective = self.objectives[4]
        trace = await self.run_pipeline(
            "nibbler_only",
            self.fixture["turns"]["discovery"],
            "stage4o-pipeline",
            user_name="validation-user-a",
        )
        objective.check(
            "real pipeline events reached INTENT stage",
            {"run-start", "intent-start", "intent-end", "run-end"}.issubset(set(trace["events"])),
            trace["events"],
        )
        objective.check(
            "Nibbler handled the pipeline turn",
            trace["processed_locally"] is False and "Rose Mist" in trace["speech"],
            {"processed_locally": trace["processed_locally"], "speech": trace["speech"]},
        )
        objective.check(
            "pipeline engine was the registered Nibbler agent",
            trace["conversation_engine"] == AGENT_ID,
            trace["conversation_engine"],
        )
        objective.check(
            "agent adapter was invoked",
            any(call["conversation_id"] == "stage4o-pipeline" for call in self.agent_calls),
            self.agent_calls[-1:] ,
        )
        objective.evidence = {"trace": trace}

    async def _objective_5(self) -> None:
        objective = self.objectives[5]
        self._reset_target()

        before_native = len(self.agent_calls)
        native = await self.run_pipeline(
            "native_first",
            self.fixture["turns"]["native"],
            "stage4o-native-first",
            user_name="validation-user-a",
        )
        native_agent_calls = self.agent_calls[before_native:]
        objective.check(
            "local native intent terminated before Nibbler",
            native["processed_locally"] is True and not native_agent_calls,
            {"processed_locally": native["processed_locally"], "agent_calls": native_agent_calls},
        )
        objective.check(
            "native-first pipeline used Nibbler as fallback engine",
            native["conversation_engine"] == AGENT_ID and native["prefer_local_intents"] is True,
            {
                "conversation_engine": native["conversation_engine"],
                "prefer_local_intents": native["prefer_local_intents"],
            },
        )

        before_direct = len(self.agent_calls)
        direct = await self.direct_converse(
            self.fixture["turns"]["native"],
            "stage4o-direct-native",
            user_name="validation-user-a",
        )
        objective.check(
            "direct conversation reached Nibbler",
            len(self.agent_calls) > before_direct
            and "native command" in direct["speech"].lower(),
            {"agent_calls": len(self.agent_calls) - before_direct, "speech": direct["speech"]},
        )
        decision = self._last_decision()
        objective.check(
            "direct native turn was not executed by Nibbler",
            decision.get("execution_owner") in (None, "none"),
            decision,
        )
        self.api_limitations.append(
            {
                "id": "routing-ownership",
                "finding": "Real ConversationInput exposes no invocation source or continuation ownership; the adapter must report invocation='unknown' and agent_owned_continuation=False.",
                "evidence": f"direct trace speech: {direct['speech']}",
            }
        )
        self.api_limitations.append(
            {
                "id": "native-termination",
                "finding": "With prefer_local_intents enabled, a matching local intent terminates before the Nibbler agent and carries no source signal to it.",
                "evidence": f"processed_locally={native['processed_locally']}, Nibbler calls added={len(native_agent_calls)}",
            }
        )
        objective.evidence = {"native_first": native, "direct": direct, "decision": decision}

    async def _objective_6(self) -> None:
        objective = self.objectives[6]
        pipeline_trace = next(
            trace for trace in self.conversation_traces
            if trace.get("conversation_id") == "stage4o-pipeline" and trace.get("mode") == "pipeline"
        )
        objective.check(
            "pipeline returned the supplied conversation ID",
            pipeline_trace["output_conversation_id"] == "stage4o-pipeline",
            pipeline_trace["output_conversation_id"],
        )
        direct = await self.direct_converse(
            self.fixture["turns"]["discovery_omitted_target"],
            "stage4o-pipeline",
            user_name="validation-user-a",
        )
        objective.check(
            "direct conversation returned the same conversation ID",
            direct["returned_conversation_id"] == "stage4o-pipeline",
            direct["returned_conversation_id"],
        )
        session = await self.session_state(
            self.fixture["turns"]["discovery_omitted_target"],
            "stage4o-pipeline",
            user_name="validation-user-a",
        )
        objective.check(
            "session is keyed by that conversation ID",
            session is not None and session["conversation_id"] == "stage4o-pipeline",
            session,
        )
        objective.evidence = {
            "pipeline_conversation_id": pipeline_trace["output_conversation_id"],
            "direct_conversation_id": direct["returned_conversation_id"],
            "session": session,
        }

    async def _objective_7(self) -> None:
        objective = self.objectives[7]
        self._reset_target()
        discovery = await self.direct_converse(
            self.fixture["turns"]["discovery"],
            "stage4o-continuation",
            user_name="validation-user-a",
        )
        pending = await self.session_state(
            self.fixture["turns"]["discovery"],
            "stage4o-continuation",
            user_name="validation-user-a",
        )
        objective.check(
            "discovery kept the conversation open with pending choices",
            discovery["continue_conversation"] is True
            and pending is not None
            and pending["awaiting_followup"]
            and pending["pending_count"] > 0,
            {"continue_conversation": discovery["continue_conversation"], "session": pending},
        )

        gateway_before = len(self.gateway_calls)
        followup = await self.direct_converse(
            self.fixture["turns"]["followup"],
            "stage4o-continuation",
            user_name="validation-user-a",
        )
        decision = self._last_decision()
        after = await self.session_state(
            self.fixture["turns"]["followup"],
            "stage4o-continuation",
            user_name="validation-user-a",
        )
        objective.check(
            "Nibbler owned the ordinal continuation",
            "apply_disabled" in decision.get("notes", [])
            and "Applying effects is disabled" in followup["speech"],
            {"decision": decision, "speech": followup["speech"]},
        )
        objective.check(
            "continuation token was consumed and not reusable",
            after is not None and not after["has_single_use_token"],
            after,
        )
        objective.check(
            "no service gateway call was made",
            len(self.gateway_calls) == gateway_before,
            self.gateway_calls[gateway_before:],
        )
        objective.evidence = {
            "discovery": discovery,
            "pending_session": pending,
            "followup": followup,
            "decision": decision,
            "after_session": after,
        }

    async def _objective_8(self) -> None:
        objective = self.objectives[8]
        self._reset_target()
        discovery = await self.direct_converse(
            self.fixture["turns"]["discovery"],
            "stage4o-native-pending",
            user_name="validation-user-a",
        )
        pending_before = await self.session_state(
            self.fixture["turns"]["discovery"],
            "stage4o-native-pending",
            user_name="validation-user-a",
        )
        before_native = len(self.agent_calls)
        native = await self.run_pipeline(
            "native_first",
            self.fixture["turns"]["native"],
            "stage4o-native-pending",
            user_name="validation-user-a",
        )
        after_native_calls = self.agent_calls[before_native:]
        pending_after_native = await self.session_state(
            self.fixture["turns"]["native"],
            "stage4o-native-pending",
            user_name="validation-user-a",
        )
        objective.check(
            "native command during pending context did not reach Nibbler",
            native["processed_locally"] is True and not after_native_calls,
            {"processed_locally": native["processed_locally"], "agent_calls": after_native_calls},
        )
        objective.check(
            "native command did not execute a Nibbler effect",
            self._last_decision().get("execution_owner") in (None, "none")
            and "none" in [self._last_decision().get("execution_owner")] + [None],
            self._last_decision(),
        )

        stale_pending = bool(
            pending_after_native
            and pending_after_native["awaiting_followup"]
            and pending_after_native["has_single_use_token"]
        )
        self.notes.append(
            "Native-first termination left the prior Nibbler pending context intact: "
            f"pending_before={pending_before is not None}, stale_pending_after_native={stale_pending}."
        )
        self.api_limitations.append(
            {
                "id": "native-stale-context",
                "finding": "A locally satisfied native intent does not notify Nibbler, so an already-pending contextual choice can remain armed after an unrelated native turn.",
                "evidence": f"stale_pending_after_native={stale_pending}",
            }
        )

        direct = await self.direct_converse(
            self.fixture["turns"]["native"],
            "stage4o-native-pending",
            user_name="validation-user-a",
        )
        pending_after_direct = await self.session_state(
            self.fixture["turns"]["native"],
            "stage4o-native-pending",
            user_name="validation-user-a",
        )
        objective.check(
            "direct native turn disarmed pending Nibbler context",
            "native command" in direct["speech"].lower()
            and pending_after_direct is not None
            and not pending_after_direct["has_single_use_token"],
            {"speech": direct["speech"], "session": pending_after_direct},
        )
        objective.evidence = {
            "discovery": discovery,
            "pending_before": pending_before,
            "native_first": native,
            "pending_after_native": pending_after_native,
            "stale_pending_observed": stale_pending,
            "direct": direct,
            "pending_after_direct": pending_after_direct,
        }

    async def _objective_9(self) -> None:
        objective = self.objectives[9]
        native_text = self.fixture["turns"]["discovery"]
        calls = await asyncio.gather(
            self.direct_converse(native_text, "stage4o-isolate-user-a", user_name="validation-user-a"),
            self.direct_converse(native_text, "stage4o-isolate-user-b", user_name="validation-user-b"),
            self.direct_converse(
                native_text,
                "stage4o-isolate-satellite-1",
                satellite_id="synthetic-satellite-1",
            ),
            self.direct_converse(
                native_text,
                "stage4o-isolate-satellite-2",
                satellite_id="synthetic-satellite-2",
            ),
        )
        sessions = await asyncio.gather(
            self.session_state(native_text, "stage4o-isolate-user-a", user_name="validation-user-a"),
            self.session_state(native_text, "stage4o-isolate-user-b", user_name="validation-user-b"),
            self.session_state(
                native_text,
                "stage4o-isolate-satellite-1",
                satellite_id="synthetic-satellite-1",
            ),
            self.session_state(
                native_text,
                "stage4o-isolate-satellite-2",
                satellite_id="synthetic-satellite-2",
            ),
        )
        keys = [jsonable(session["key"]) if session else None for session in sessions]
        objective.check(
            "four concurrent turns produced four distinct session keys",
            all(session is not None for session in sessions) and len(set(keys)) == 4,
            dict(zip(["user_a", "user_b", "satellite_1", "satellite_2"], keys)),
        )
        objective.check(
            "caller identity is isolated",
            sessions[0]["caller_key"] == f"user:{self.users['validation-user-a'].id}"
            and sessions[1]["caller_key"] == f"user:{self.users['validation-user-b'].id}"
            and sessions[0]["caller_key"] != sessions[1]["caller_key"],
            [session["caller_key"] for session in sessions],
        )
        objective.check(
            "equipment identity is isolated and not treated as a caller",
            sessions[2]["equipment_key"] == "satellite:synthetic-satellite-1"
            and sessions[3]["equipment_key"] == "satellite:synthetic-satellite-2"
            and sessions[2]["caller_key"] == "-"
            and sessions[3]["caller_key"] == "-",
            [
                {"equipment": session["equipment_key"], "caller": session["caller_key"]}
                for session in sessions[2:]
            ],
        )
        objective.check(
            "no session leaked another conversation's target binding",
            all(
                session["last_target_entity"] == "light.validation_target"
                for session in sessions
            ),
            [session["last_target_entity"] for session in sessions],
        )
        self.api_limitations.append(
            {
                "id": "equipment-not-speaker",
                "finding": "device_id/satellite_id are available on ConversationInput and are bound as equipment, but they are not evidence of an authenticated speaker.",
                "evidence": jsonable(sessions[2:] ),
            }
        )
        objective.evidence = {"traces": calls, "sessions": sessions}

    async def _objective_10(self) -> None:
        objective = self.objectives[10]
        self._reset_target()
        state_before = jsonable(self.hass.states.get("light.validation_target"))
        target_discovery = await self.direct_converse(
            self.fixture["turns"]["discovery"],
            "stage4o-discovery-target",
            user_name="validation-user-a",
        )
        omitted = await self.direct_converse(
            self.fixture["turns"]["discovery_omitted_target"],
            "stage4o-discovery-omitted",
            user_name="validation-user-a",
        )
        target_session = await self.session_state(
            self.fixture["turns"]["discovery"],
            "stage4o-discovery-target",
            user_name="validation-user-a",
        )
        objective.check(
            "live synthetic effect list was discovered for the configured target",
            "Rose Mist" in target_discovery["speech"]
            and "Deep Forest" in target_discovery["speech"],
            target_discovery["speech"],
        )
        objective.check(
            "discovery resolved the explicit target",
            target_session is not None
            and target_session["last_target_entity"] == "light.validation_target",
            target_session,
        )
        objective.check(
            "omitted target requested clarification without execution",
            "Which room or light" in omitted["speech"],
            omitted["speech"],
        )
        gateway_before = len(self.gateway_calls)
        apply = await self.direct_converse(
            self.fixture["turns"]["apply"],
            "stage4o-apply-attempt",
            user_name="validation-user-a",
        )
        decision = self._last_decision()
        state_after = jsonable(self.hass.states.get("light.validation_target"))
        objective.check(
            "apply request was refused by the disabled interlock",
            "Applying effects is disabled" in apply["speech"]
            and "apply_disabled" in decision.get("notes", []),
            {"speech": apply["speech"], "decision": decision},
        )
        objective.check(
            "no device action was attempted from the Nibbler gateway",
            len(self.gateway_calls) == gateway_before,
            self.gateway_calls[gateway_before:],
        )
        objective.check(
            "synthetic light state was unchanged by effect resolution",
            state_before == state_after,
            {"before": state_before, "after": state_after},
        )
        objective.evidence = {
            "target_discovery": target_discovery,
            "omitted_target": omitted,
            "apply": apply,
            "decision": decision,
            "target_session": target_session,
            "state_before": state_before,
            "state_after": state_after,
        }

    async def _objective_11(self) -> None:
        objective = self.objectives[11]
        public_payload = self._outcome_payload("unverified")
        public_error: dict[str, Any] = {"raised": False}
        try:
            await self.hass.services.async_call(
                DOMAIN,
                SERVICE_RECORD_OUTCOME,
                public_payload,
                blocking=True,
                return_response=True,
            )
        except ServiceValidationError as exc:
            public_error = {"raised": True, "type": type(exc).__name__, "message": str(exc)}
        except Exception as exc:  # unexpected exception is a real defect
            public_error = {
                "raised": True,
                "type": type(exc).__name__,
                "message": str(exc),
                "unexpected": True,
            }
        objective.check(
            "public outcome action rejected unverified caller",
            public_error.get("raised") is True
            and not public_error.get("unexpected")
            and "No verified outcome producer" in public_error.get("message", ""),
            public_error,
        )

        trusted_payload = self._outcome_payload("trusted_discovery")
        acknowledgement = await self.runtime.outcomes.record(trusted_payload)
        objective.check(
            "trusted in-process outcome was accepted",
            acknowledgement.get("accepted") is True,
            acknowledgement,
        )
        trusted_turn = await self.run_pipeline(
            "nibbler_only",
            self.fixture["turns"]["followup"],
            trusted_payload["conversation_id"],
            user_name="validation-user-a",
        )
        trusted_decision = self._last_decision()
        trusted_session = await self.session_state(
            self.fixture["turns"]["followup"],
            trusted_payload["conversation_id"],
            user_name="validation-user-a",
        )
        objective.check(
            "trusted outcome seeded only its matching session",
            "handoff_seeded:discovery" in trusted_decision.get("notes", [])
            and trusted_payload["outcome_id"]
            in (trusted_session or {}).get("processed_events", []),
            {"decision": trusted_decision, "session": trusted_session},
        )

        mismatch_payload = self._outcome_payload("mismatched_caller")
        mismatch_ack = await self.runtime.outcomes.record(mismatch_payload)
        mismatch_turn = await self.run_pipeline(
            "nibbler_only",
            self.fixture["turns"]["followup"],
            mismatch_payload["conversation_id"],
            user_name="validation-user-a",
        )
        mismatch_decision = self._last_decision()
        mismatch_session = await self.session_state(
            self.fixture["turns"]["followup"],
            mismatch_payload["conversation_id"],
            user_name="validation-user-a",
        )
        objective.check(
            "outcome with a different caller did not seed this session",
            mismatch_ack.get("accepted") is True
            and "handoff_seeded" not in " ".join(mismatch_decision.get("notes", []))
            and mismatch_payload["outcome_id"]
            not in (mismatch_session or {}).get("processed_events", []),
            {
                "acknowledgement": mismatch_ack,
                "decision": mismatch_decision,
                "session": mismatch_session,
            },
        )
        objective.evidence = {
            "public_call": public_error,
            "trusted_acknowledgement": acknowledgement,
            "trusted_turn": trusted_turn,
            "trusted_decision": trusted_decision,
            "trusted_session": trusted_session,
            "mismatch_acknowledgement": mismatch_ack,
            "mismatch_turn": mismatch_turn,
            "mismatch_decision": mismatch_decision,
            "mismatch_session": mismatch_session,
        }

    async def _objective_12(self) -> None:
        objective = self.objectives[12]
        unload_ok = await self.hass.config_entries.async_unload(self.entry.entry_id)
        await self.hass.async_block_till_done()
        state_after_unload = str(self.entry.state)
        runtime_after_unload = self.hass.data.get(DOMAIN, {}).get(self.entry.entry_id)
        objective.check(
            "unload removed runtime state",
            unload_ok
            and state_after_unload == "ConfigEntryState.NOT_LOADED"
            and runtime_after_unload is None,
            {"unload_ok": unload_ok, "state": state_after_unload},
        )
        agent_state_after_unload = self.hass.states.get(AGENT_ID)
        objective.check(
            "unload left no active conversation entity state",
            agent_state_after_unload is None
            or agent_state_after_unload.state == "unavailable",
            jsonable(agent_state_after_unload),
        )
        self.api_limitations.append(
            {
                "id": "entity-state-restoration",
                "finding": "After unload, Home Assistant retains the registered entity as a restored 'unavailable' state rather than deleting its state object; active availability is removed but the registry identity remains.",
                "evidence": jsonable(agent_state_after_unload),
            }
        )

        forced_error = RuntimeError("synthetic setup failure")
        failure_raised = False
        with patch.object(
            self.hass.config_entries,
            "async_forward_entry_setups",
            AsyncMock(side_effect=forced_error),
        ):
            try:
                await integration_async_setup_entry(self.hass, self.entry)
            except RuntimeError as exc:
                failure_raised = str(exc) == str(forced_error)
        runtime_after_failure = self.hass.data.get(DOMAIN, {}).get(self.entry.entry_id)
        objective.check(
            "failed setup cleaned up partial runtime state",
            failure_raised and runtime_after_failure is None,
            {"failure_raised": failure_raised, "runtime": runtime_after_failure},
        )

        setup_ok = await self.hass.config_entries.async_setup(self.entry.entry_id)
        await self.hass.async_block_till_done()
        objective.check(
            "config entry reloaded after forced failure",
            setup_ok
            and str(self.entry.state) == "ConfigEntryState.LOADED"
            and self.hass.data.get(DOMAIN, {}).get(self.entry.entry_id) is not None,
            {"setup_ok": setup_ok, "state": str(self.entry.state)},
        )
        objective.check(
            "conversation entity restored after reload",
            self.hass.states.get(AGENT_ID) is not None,
            self.hass.states.get(AGENT_ID),
        )
        if self.hass.data.get(DOMAIN, {}).get(self.entry.entry_id) is not None:
            self._instrument_runtime(self.runtime)
        objective.evidence = {
            "unload_ok": unload_ok,
            "state_after_unload": state_after_unload,
            "agent_state_after_unload": jsonable(agent_state_after_unload),
            "failure_raised": failure_raised,
            "forced_error": str(forced_error),
            "setup_ok_after_failure": setup_ok,
            "final_state": str(self.entry.state),
        }

    async def _objective_13(self) -> None:
        objective = self.objectives[13]
        final_runtime = self.runtime
        config = final_runtime.router.config
        gateway_response = await final_runtime.gateway.async_call(
            "light", "turn_on", target={"entity_id": "light.validation_target"}
        )
        decisions_before = len(self.decisions)
        unrecognized = await self.direct_converse(
            self.fixture["turns"]["unrecognized"],
            "stage4o-unrecognized",
            user_name="validation-user-a",
        )
        unrecognized_decision = (
            self.decisions[decisions_before]
            if len(self.decisions) > decisions_before
            else {}
        )

        interlocks = [
            {
                "name": "apply_routes_disabled",
                "verified": config.apply_disabled is True,
                "evidence": "RouterConfig.apply_disabled=True; apply attempts refused before execution.",
            },
            {
                "name": "service_dispatcher_unavailable",
                "verified": gateway_response.status == "unavailable"
                and gateway_response.message == "Device actions are disabled",
                "evidence": jsonable(gateway_response),
            },
            {
                "name": "no_independent_script_policy_verifier",
                "verified": config.script_enforced_authorization is None,
                "evidence": "Runtime sets script_enforced_authorization=None; configured authorization alone cannot enable execution.",
            },
            {
                "name": "public_outcome_ingestion_fail_closed",
                "verified": "No verified outcome producer" in self.objectives[11].evidence["public_call"].get("message", ""),
                "evidence": self.objectives[11].evidence["public_call"],
            },
            {
                "name": "trusted_outcome_identity_binding",
                "verified": not self.objectives[11].failures,
                "evidence": "Trusted matching outcome seeded; mismatched caller outcome ignored.",
            },
            {
                "name": "fake_inference_only",
                "verified": type(final_runtime.ollama).__name__ == "FakeOllamaClient"
                and final_runtime.settings.get("ollama_base_url") == "http://ollama.invalid",
                "evidence": {
                    "client": type(final_runtime.ollama).__name__,
                    "configured_endpoint": final_runtime.settings.get("ollama_base_url"),
                },
            },
            {
                "name": "no_model_executable_authority",
                "verified": unrecognized_decision.get("route") == "clarify"
                and unrecognized_decision.get("ollama_requested") is False
                and "I didn't understand" in unrecognized["speech"],
                "evidence": {"decision": unrecognized_decision, "speech": unrecognized["speech"]},
            },
            {
                "name": "no_nibbler_device_action_service_calls",
                "verified": not [
                    call for call in self.gateway_calls if call.get("status") != "unavailable"
                ],
                "evidence": self.gateway_calls,
            },
        ]
        for item in interlocks:
            objective.check(item["name"], item["verified"], item["evidence"])
        objective.evidence = {"interlocks": interlocks, "unrecognized_turn": unrecognized}

        expected_fail_closed = [
            {
                "case": "public nibbler.record_outcome call",
                "classification": "expected fail-closed",
                "evidence": self.objectives[11].evidence["public_call"],
            },
            {
                "case": "configured effect apply",
                "classification": "expected fail-closed",
                "evidence": "Applying effects is disabled; no gateway call.",
            },
            {
                "case": "unrecognized turn without pending choices",
                "classification": "expected fail-closed",
                "evidence": unrecognized_decision,
            },
        ]
        objective.evidence["expected_fail_closed"] = expected_fail_closed
        self.expected_fail_closed = expected_fail_closed

    async def _objective_14(self) -> None:
        """Exercise Stage 4R quiet success through the real Assist INTENT lifecycle.

        The production foundation interlocks remain disabled by design. This
        objective temporarily supplies a successful synthetic service result
        and synthetic same-area host facts inside the disposable HA instance,
        then restores every patched object. No production service, model or
        device is contacted.
        """
        objective = self.objectives[14]
        runtime = self.runtime
        router = runtime.router
        config = router.config
        satellite = "synthetic-satellite-stage4r"
        area = "stage4r_area"
        target_id = "light.validation_target"
        facts = {
            entity_id: {
                "entity_id": entity_id,
                "friendly_name": name,
                "exposed": True,
                "available": True,
                "effect_list": ("Rose Mist", "Deep Forest", "Aurora"),
                "members": (),
                "area_id": area,
                "observable": True,
                "sensitive": False,
            }
            for entity_id, name in (
                (target_id, "Test Target"),
                ("light.validation_second", "Second Target"),
            )
        }
        boundary = config.configured_authorization
        quiet_policy = ResponsePolicyConfig.from_dict(
            {"mode": "silent_same_area_observable_success"}
        )
        original = {
            "apply_disabled": config.apply_disabled,
            "script_enforced_authorization": config.script_enforced_authorization,
            "context_script_enforced_authorization": router.context.script_enforced_authorization,
            "satellite_area_provider": config.satellite_area_provider,
            "entity_facts_provider": config.entity_facts_provider,
            "area_entities_provider": config.area_entities_provider,
            "policy_provider": config.policy_provider,
            "label_provider": config.label_provider,
            "gateway_call": runtime.gateway.async_call,
            "context_apply_disabled": router.context.config.get("apply_disabled"),
            "config_response_policy": config.response_policy,
            "router_response_policy": router.response_policy,
            "context_satellite_area_provider": router.context.satellite_area_provider,
            "context_entity_facts_provider": router.context.entity_facts_provider,
            "context_area_entities_provider": router.context.area_entities_provider,
            "context_live_effect_provider": router.context.live_effect_provider,
            "context_policy_provider": router.context.policy_provider,
            "context_label_provider": router.context.label_provider,
        }

        config.apply_disabled = False
        router.context.config["apply_disabled"] = False
        config.script_enforced_authorization = boundary
        router.context.script_enforced_authorization = boundary
        config.response_policy = quiet_policy
        router.response_policy = quiet_policy
        config.satellite_area_provider = lambda turn: area if turn.satellite_id == satellite else None
        config.entity_facts_provider = lambda entity_id: facts.get(entity_id)
        config.area_entities_provider = (
            lambda candidate: tuple(facts) if candidate == area else ()
        )
        config.policy_provider = lambda: boundary
        config.label_provider = (
            lambda label_id: frozenset(boundary.entity_ids)
            if label_id == boundary.source_id
            else frozenset()
        )
        # The live HandlerContext owns its own provider references, captured at
        # Router construction. Patch those as well as the RouterConfig copies.
        router.context.satellite_area_provider = config.satellite_area_provider
        router.context.entity_facts_provider = config.entity_facts_provider
        router.context.area_entities_provider = config.area_entities_provider
        router.context.live_effect_provider = lambda entity_id: tuple(
            facts.get(entity_id, {}).get("effect_list", ())
        )
        router.context.policy_provider = config.policy_provider
        router.context.label_provider = config.label_provider
        policy_active = {
            "config_mode": config.response_policy.mode,
            "router_mode": router.response_policy.mode,
        }

        gateway_calls: list[dict[str, Any]] = []

        async def successful_synthetic_gateway(domain: str, service: str, **kwargs: Any) -> ScriptResponse:
            gateway_calls.append(
                {
                    "domain": domain,
                    "service": service,
                    "target": jsonable(kwargs.get("target")),
                    "data": jsonable(kwargs.get("data")),
                }
            )
            if service == "validation_discovery":
                return ScriptResponse(
                    status="ok",
                    data={"effects": ["Rose Mist", "Deep Forest", "Aurora"]},
                )
            return ScriptResponse(
                status="ok",
                data={
                    "results": [
                        {
                            "entity_id": target_id,
                            "friendly_name": "Test Target",
                            "status": "service_accepted",
                        }
                    ],
                    "resolved_effect": "Aurora",
                    "target": "Test Target",
                    "physical_state_verified": False,
                },
            )

        runtime.gateway.async_call = successful_synthetic_gateway
        try:
            quiet = await self.run_pipeline(
                "nibbler_only",
                self.fixture["turns"]["apply"],
                "stage4r-quiet-success",
                user_name="validation-user-a",
                satellite_id=satellite,
            )
            quiet_decision = self._last_decision()
            quiet_session = await self.session_state(
                self.fixture["turns"]["apply"],
                "stage4r-quiet-success",
                user_name="validation-user-a",
                satellite_id=satellite,
            )
            followup = await self.run_pipeline(
                "nibbler_only",
                self.fixture["turns"]["discovery"],
                quiet["output_conversation_id"] or "stage4r-quiet-success",
                user_name="validation-user-a",
                satellite_id=satellite,
            )
            followup_decision = self._last_decision()
        finally:
            config.apply_disabled = original["apply_disabled"]
            router.context.config["apply_disabled"] = original["context_apply_disabled"]
            config.script_enforced_authorization = original["script_enforced_authorization"]
            router.context.script_enforced_authorization = original[
                "context_script_enforced_authorization"
            ]
            config.satellite_area_provider = original["satellite_area_provider"]
            config.entity_facts_provider = original["entity_facts_provider"]
            config.area_entities_provider = original["area_entities_provider"]
            config.policy_provider = original["policy_provider"]
            config.label_provider = original["label_provider"]
            runtime.gateway.async_call = original["gateway_call"]
            config.response_policy = original["config_response_policy"]
            router.response_policy = original["router_response_policy"]
            router.context.satellite_area_provider = original["context_satellite_area_provider"]
            router.context.entity_facts_provider = original["context_entity_facts_provider"]
            router.context.area_entities_provider = original["context_area_entities_provider"]
            router.context.live_effect_provider = original["context_live_effect_provider"]
            router.context.policy_provider = original["context_policy_provider"]
            router.context.label_provider = original["context_label_provider"]

        objective.check(
            "quiet response policy was active in the live router",
            policy_active["config_mode"] == "silent_same_area_observable_success"
            and policy_active["router_mode"] == "silent_same_area_observable_success",
            {"entry_options": jsonable(self.entry.options), **policy_active},
        )
        objective.check(
            "successful same-area apply completed through Assist with empty speech",
            quiet_decision.get("route") == "deterministic_apply"
            and quiet_decision.get("execution_owner") == "custom"
            and quiet_decision.get("response_mode") == "silent_same_area_observable_success"
            and quiet_decision.get("response_policy_evidence", {}).get("reason") == "quiet_success"
            and quiet["speech"] == ""
            and bool(quiet["events"]),
            {"trace": quiet, "decision": quiet_decision, "gateway_calls": gateway_calls},
        )
        objective.check(
            "successful execution was not converted into pending continuation",
            quiet_session is not None
            and not quiet_session["awaiting_followup"]
            and quiet_session["pending_count"] == 0
            and not quiet_session["has_single_use_token"],
            quiet_session,
        )
        objective.check(
            "Assist remained ready for the next request after empty speech",
            followup_decision.get("route") == "deterministic_discover"
            and "Rose Mist" in followup["speech"]
            and followup["speech"] != "",
            {"trace": followup, "decision": followup_decision},
        )
        objective.check(
            "synthetic success path was bounded to the disposable harness",
            len(gateway_calls) == 1
            and gateway_calls[0]["domain"] == "script"
            and gateway_calls[0]["target"] == {"entity_id": target_id},
            gateway_calls,
        )
        objective.evidence = {
            "quiet_success": quiet,
            "quiet_decision": quiet_decision,
            "quiet_session": quiet_session,
            "followup": followup,
            "followup_decision": followup_decision,
            "synthetic_gateway_calls": gateway_calls,
            "restored_apply_disabled": config.apply_disabled,
        }

    async def _objective_15(self) -> None:
        """Exercise a real agent-owned Assist continuation with a native turn.

        Core 2026.11.3 keeps the owning agent in ``PipelineConversationData`` and
        sets ``_intent_agent_only`` on the next turn, which skips sentence
        triggers and local intents. The selected agent therefore sees the native
        command and can disarm pending context. No production pipeline, service,
        model or device is touched.
        """
        objective = self.objectives[15]
        self._reset_target()
        conversation_id = "stage4t-agent-owned"

        discovery = await self.run_pipeline(
            "native_first",
            self.fixture["turns"]["discovery"],
            conversation_id,
            user_name="validation-user-a",
        )
        pending = await self.session_state(
            self.fixture["turns"]["discovery"],
            conversation_id,
            user_name="validation-user-a",
        )
        objective.check(
            "discovery claimed agent-owned continuation",
            discovery["processed_locally"] is False
            and discovery["continue_conversation"] is True
            and pending is not None
            and pending["awaiting_followup"]
            and pending["has_single_use_token"],
            {"discovery": discovery, "pending": pending},
        )

        before_agent_calls = len(self.agent_calls)
        before_gateway_calls = len(self.gateway_calls)
        owned_native = await self.run_pipeline(
            "native_first",
            self.fixture["turns"]["native"],
            conversation_id,
            user_name="validation-user-a",
        )
        added_agent_calls = self.agent_calls[before_agent_calls:]
        decision = self._last_decision()
        after = await self.session_state(
            self.fixture["turns"]["native"],
            conversation_id,
            user_name="validation-user-a",
        )
        objective.check(
            "agent-owned turn skipped local intents and reached the selected agent",
            owned_native["prefer_local_intents"] is True
            and owned_native["processed_locally"] is False
            and len(added_agent_calls) == 1
            and added_agent_calls[0]["conversation_id"] == conversation_id,
            {"trace": owned_native, "agent_calls": added_agent_calls},
        )
        objective.check(
            "agent-owned native command executed nothing through the custom gateway",
            len(self.gateway_calls) == before_gateway_calls
            and decision.get("execution_owner") in (None, "none"),
            {
                "gateway_calls_added": self.gateway_calls[before_gateway_calls:],
                "decision": decision,
            },
        )
        objective.check(
            "agent-owned native turn disarmed the stale pending context",
            after is not None
            and not after["awaiting_followup"]
            and not after["has_single_use_token"]
            and after["actionable_target_entity"] is None,
            after,
        )
        self.api_limitations.append(
            {
                "id": "agent-owned-ownership-signal",
                "finding": "Core 2026.11.3 ConversationInput exposes no ownership or invocation field; the adapter must still report invocation='unknown' and agent_owned_continuation=False, so native delegation is not used even when Core owns the turn.",
                "evidence": jsonable(
                    {
                        "decision_invocation": decision.get("invocation"),
                        "decision_owner_flag": decision.get("agent_owned_continuation"),
                        "notes": decision.get("notes"),
                    }
                ),
            }
        )
        objective.evidence = {
            "discovery": discovery,
            "pending_before": pending,
            "agent_owned_native": owned_native,
            "agent_calls_added": added_agent_calls,
            "decision": decision,
            "pending_after": after,
        }

    def _record_common_limitations(self) -> None:
        self.api_limitations.extend(
            [
                {
                    "id": "no-run-service",
                    "finding": "assist_pipeline.run is not a registered service in Core 2026.11.3; the harness uses real PipelineRun/PipelineInput INTENT-stage execution instead.",
                    "evidence": f"service registered={self.hass.services.has_service('assist_pipeline', 'run')}",
                },
                {
                    "id": "foundation-outcome-producer",
                    "finding": "No verified Stage 4J producer is installed, so public outcome ingestion must fail closed until trusted in-process code records an outcome.",
                    "evidence": "ServiceValidationError from real service registry call.",
                },
                {
                    "id": "no-script-policy-verifier",
                    "finding": "No live script-policy/label verifier exists; script_enforced_authorization remains None and configured authorization cannot alone enable execution.",
                    "evidence": "NibblerRuntime configuration evidence in objective 13.",
                },
                {
                    "id": "stage4r-voice-client-lifecycle",
                    "finding": "Objective 14 exercises quiet success through the real Assist INTENT lifecycle with synthetic host facts and a synthetic successful service result; real satellite TTS completion and empty-speech client behavior remain owner validation with the Atom Echo.",
                    "evidence": "Stage 4R quiet-success traces and decision evidence in objective 14.",
                },
            ]
        )

    async def _restore_instrumentation(self) -> None:
        if self._original_agent_process is not None:
            NibblerConversationEntity.async_process = self._original_agent_process
            self._original_agent_process = None
        runtime = None
        if self.hass is not None and self.entry is not None:
            runtime = self.hass.data.get(DOMAIN, {}).get(self.entry.entry_id)
        if runtime is not None:
            if self._original_gateway_call is not None:
                runtime.gateway.async_call = self._original_gateway_call
            original_handle = getattr(self, "_original_handle", None)
            if original_handle is not None:
                runtime.router.handle = original_handle
        if self._service_unsub is not None:
            self._service_unsub()
            self._service_unsub = None
        self._original_gateway_call = None

    async def _stop_hass(self) -> None:
        if self.hass is not None:
            try:
                await self.hass.async_stop(force=True)
            except Exception:
                pass

    def _cleanup_config_dir(self) -> None:
        if self.config_dir is not None and self.config_dir.exists():
            shutil.rmtree(self.config_dir, ignore_errors=True)

    def _build_report(self) -> dict[str, Any]:
        objectives = []
        for index, objective in sorted(self.objectives.items()):
            objectives.append(
                {
                    "id": index,
                    "name": objective.name,
                    "status": objective.status,
                    "expected": objective.expected,
                    "checks": objective.checks,
                    "failures": objective.failures,
                    "evidence": objective.evidence,
                }
            )
        failures = [
            {"objective": item["id"], **check}
            for item in objectives
            for check in item["failures"]
        ]
        integration_defects = [
            item for item in failures if item.get("category") == "integration"
        ]
        fixture_ci_issues = [
            item for item in failures if item.get("category") == "fixture_or_ci"
        ]
        report = {
            "stage": self.fixture["stage"],
            "checkpoint": self.fixture["checkpoint"],
            "core_version": self.fixture["core_version"],
            "runtime": {
                "home_assistant_version": HA_VERSION,
                "python_version": sys.version.split()[0],
                "optional_audio_stubs": AUDIO_STUBS,
                "requirements_installation_skipped": os.environ.get(
                    "STAGE4O_SKIP_REQUIREMENTS"
                )
                == "1",
                "github_hosted_runner": bool(os.environ.get("GITHUB_ACTIONS")),
                "config_dir_disposable": self.config_dir is not None,
            },
            "summary": {
                "objectives_total": len(objectives),
                "objectives_passed": sum(1 for item in objectives if item["status"] == "pass"),
                "checks_total": sum(len(item["checks"]) for item in objectives),
                "checks_failed": len(failures),
                "status": "pass" if not failures else "fail",
            },
            "objectives": objectives,
            "test_matrix": [
                {
                    "objective": item["id"],
                    "name": item["name"],
                    "expected": item["expected"],
                    "actual": "pass" if item["status"] == "pass" else "fail",
                    "failed_checks": [check["name"] for check in item["failures"]],
                }
                for item in objectives
            ],
            "expected_fail_closed": getattr(self, "expected_fail_closed", []),
            "integration_defects": integration_defects,
            "fixture_or_ci_issues": fixture_ci_issues,
            "api_limitations": self.api_limitations,
            "notes": self.log_errors + self.notes,
            "harness_error": self.harness_error,
            "pipeline_events": self.pipeline_events,
            "conversation_traces": self.conversation_traces,
            "agent_calls": self.agent_calls,
            "gateway_calls": self.gateway_calls,
            "service_calls": self.service_calls,
        }
        return report

    @staticmethod
    def _render_markdown(report: dict[str, Any]) -> str:
        lines = [
            "# Stage 4O/4R isolated runtime validation",
            "",
            f"- Checkpoint: `{report['checkpoint']}`",
            f"- Home Assistant: `{report['runtime']['home_assistant_version']}` (target `{report['core_version']}`)",
            f"- Python: `{report['runtime']['python_version']}`",
            f"- GitHub-hosted runner: `{report['runtime']['github_hosted_runner']}`",
            f"- Overall: **{report['summary']['status']}**",
            f"- Objectives passed: {report['summary']['objectives_passed']}/{report['summary']['objectives_total']}",
            f"- Failed checks: {report['summary']['checks_failed']}/{report['summary']['checks_total']}",
            "",
            "## Test matrix",
            "",
            "| # | Objective | Expected | Actual |",
            "|---:|---|---|---|",
        ]
        for item in report["test_matrix"]:
            expected = str(item["expected"]).replace("|", "\\|")
            lines.append(
                f"| {item['objective']} | {item['name']} | {expected} | {item['actual']} |"
            )
        lines.extend(["", "## Expected fail-closed behavior", ""])
        for item in report["expected_fail_closed"]:
            lines.append(f"- {item['case']}: {item['classification']}")
        lines.extend(["", "## Confirmed HA runtime API limitations", ""])
        for item in report["api_limitations"]:
            lines.append(f"- **{item['id']}**: {item['finding']}")
        lines.extend(["", "## Integration defects", ""])
        if report["integration_defects"]:
            for item in report["integration_defects"]:
                lines.append(f"- Objective {item['objective']}: {item['name']} — {item['detail']}")
        else:
            lines.append("- None observed by this harness.")
        lines.extend(["", "## Fixture or CI issues", ""])
        if report["fixture_or_ci_issues"]:
            for item in report["fixture_or_ci_issues"]:
                lines.append(f"- Objective {item['objective']}: {item['name']} — {item['detail']}")
        else:
            lines.append("- None observed by this harness.")
        lines.extend(["", "## Notes", ""])
        for note in report["notes"]:
            lines.append(f"- {note}")
        lines.append("")
        return "\n".join(lines)

    def _write_artifacts(self) -> None:
        report = self._build_report()
        (self.artifact_dir / "stage4o-report.json").write_text(
            json.dumps(report, indent=2, sort_keys=True, default=jsonable) + "\n",
            encoding="utf-8",
        )
        (self.artifact_dir / "stage4o-report.md").write_text(
            self._render_markdown(report), encoding="utf-8"
        )
        (self.artifact_dir / "pipeline-events.jsonl").write_text(
            "\n".join(json.dumps(item, sort_keys=True, default=jsonable) for item in self.pipeline_events)
            + "\n",
            encoding="utf-8",
        )
        (self.artifact_dir / "conversation-traces.jsonl").write_text(
            "\n".join(
                json.dumps(item, sort_keys=True, default=jsonable)
                for item in self.conversation_traces
            )
            + "\n",
            encoding="utf-8",
        )
        (self.artifact_dir / "routing-decisions.jsonl").write_text(
            "\n".join(json.dumps(item, sort_keys=True, default=jsonable) for item in self.decisions)
            + "\n",
            encoding="utf-8",
        )
        print(
            f"Stage 4O: {report['summary']['objectives_passed']}/"
            f"{report['summary']['objectives_total']} objectives passed; "
            f"{report['summary']['checks_failed']} failed checks. "
            f"Evidence: {self.artifact_dir}"
        )
        if os.environ.get("GITHUB_ACTIONS") == "true":
            for objective in self.objectives.values():
                for check in objective.failures:
                    detail = json.dumps(check["detail"], sort_keys=True, default=jsonable)
                    text = detail.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
                    print(
                        f"::error::Objective {objective.id} ({objective.name}): "
                        f"{check['name']} — {text[:1200]}"
                    )


async def main() -> int:
    validator = Stage4OValidator()
    return await validator.run()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
