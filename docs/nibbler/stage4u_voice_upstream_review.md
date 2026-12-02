# Stage 4U — voice upstream review, comparative STT design and capability vocabulary

Status: review and design only. Branch-only on `stage4s/inference-contract-performance`.
No production configuration change, service installation, firmware flash, Home
Assistant restart or reload, device action, model change, or Nibbler runtime
change was made. The single live action taken was reading already-recorded
pipeline run events with `hab assist runs get` (read-only).

Sources reviewed at pin:

- Home Assistant Core **2026.11.3** — `assist_pipeline/default_pipeline.py`,
  `assist_pipeline/models.py`, `assist_pipeline/select.py`,
  `assist_pipeline/__init__.py`, `assist_pipeline/websocket_api.py`,
  `esphome/assist_satellite.py`, `assist_satellite/entity.py`,
  `assist_satellite/services.py`, `helpers/intent.py`, `stt/__init__.py`.
- Speech-to-Phrase **2.2.0** in `OHF-Voice/apps` (`speech-to-phrase/DOCS.md`,
  `CHANGELOG.md`, `config.yaml`, `src/training.py`, `src/intent_matcher.py`,
  `src/extra_sentences.py`, `src/custom_commands.py`, `src/hass_sentences.py`,
  `src/app.py`).
- ESPHome **2026.11.1** docs — `voice_assistant`, `micro_wake_word`.
- EchoLocal project description (ESPHome-native Echo replacement).

## 1. Native same-area acknowledgment

### What Core actually gates on

`_get_all_targets_in_satellite_area()` (`default_pipeline.py:892-953`) requires
all of:

1. `intent_response.response_type is IntentResponseType.ACTION_DONE`;
2. `intent_response.matched_states` is non-empty;
3. every matched entity resolves to the same effective area as the satellite
   (satellite entity area first, then its device, then the device's effective
   area);
4. the call site is guarded by `if agent_id == conversation.HOME_ASSISTANT_AGENT:`
   (`default_pipeline.py:845`).

When true, `text_to_speech(..., override_media_path=ACKNOWLEDGE_PATH)`
(`default_pipeline.py:1163-1167`) swaps the spoken reply for `acknowledge.mp3`
and sets `acknowledge_override: true` in `TTS_START`.

### Correction to the earlier reading

The gate is on the **resolved handling agent**, not on the pipeline's configured
conversation engine. Inside `recognize_intent`, `agent_id` is reassigned to
`conversation.HOME_ASSISTANT_AGENT` when a native local intent matches
(`default_pipeline.py:786-800`). A pipeline whose conversation engine is a
custom agent therefore *does* get the beep for turns that fall through to native
local intents. A sentence-trigger match is explicitly **not** enough: it sets
`agent_id = "sentence_trigger"` (`:766`), so the guard at `:845` is false.
Recorded evidence on this installation:

| Recorded run | `conversation_engine` | Handled by | `acknowledge_override` |
|---|---|---|---|
| “Set the lights to orange.” | `conversation.nibbler_ai` | native `HassLightSet` local intent | **true** |
| “Set the lighting effect … to forest.” | `conversation.nibbler_ai` | Nibbler script/tool path | false |

The first run's `intent-end` carries the native `HassLightSet` response
(“Color set”, populated `success` list) and `processed_locally: true`; the second
carries Nibbler's tool result. So the beep is already reachable in a Nibbler
pipeline, but only on native-handled turns.

### What Nibbler can and cannot reuse

- **Can reuse:** native acknowledgment for turns it delegates to native local
  intents. Nothing needs to be built; the pipeline already does it.
- **Cannot reuse for its own replies:** two independent gates block it.
  (a) `agent_id` is `conversation.nibbler_ai` when Nibbler answers, so the
  call site is skipped. (b) Nibbler's `IntentResponse` sets speech only — no
  `response_type`, no `matched_states` — so even if the guard were bypassed the
  area test would return `False`. `ConversationResult` exposes no field by which
  a custom agent can declare “all targets were in the satellite area”.
- **Do not synthesize it:** playing `acknowledge.mp3` (or any second cue) from
  the integration would duplicate the native cue on native-delegated turns and
  bypass Core's area check on Nibbler-owned turns. The correct posture is:
  policy chooses speech versus terse confirmation; the *mechanism* stays
  native where Core offers it.
- **Observable for measurement:** `tts-start.acknowledge_override` is the only
  in-band signal that the beep replaced speech. It does not prove playback.

Conclusion: no Core change is required for the restricted pilot, and no custom
acknowledgment audio path should be added. If a future goal is a
Nibbler-triggered beep for agent-owned replies, that is a Core feature request
(a supported `ConversationResult` declaration), not an integration workaround.

## 2. Two wake words, two pipelines

Mechanism (`esphome/assist_satellite.py:192-206, 559-592`):

- Core looks up the satellite's `select.*_wake_word` and `select.*_wake_word_2`
  (…`_N`) entities. The `wake_word_phrase` reported by the device is compared
  with each wake-word select's state; the **first match** selects the pipeline
  index, and `pipeline_entity_id` resolves to the matching
  `select.*_assistant` / `select.*_assistant_2` (…`_N`).
- Each pipeline select holds a pipeline name (or `preferred`, resolved at run
  time). So two wake words can run two different pipelines concurrently, with
  no separate satellite and no duplicate Assist entities.
- The device advertises `available_wake_words`, `active_wake_words` and
  `max_active_wake_words` (`assist_satellite/entity.py:74-86`). The number of
  slots is device/ESPHome-driven; `micro_wake_word` loads models from flash or
  at runtime and each active model costs a tensor arena plus weights
  (PSRAM/internal RAM).
- `voice_assistant` supports up to two microphone channels and optional
  HA-side wake-word verification (`wake_word_audio`); verification is a
  different feature from dual wake words and should not be confused with it.

Current installation state (registry-derived, satellite **unavailable**):

- two pipeline selects exist: slot 1 = `Nibbler AI`, slot 2 = `preferred`
  (which resolves to the same preferred pipeline, also `Nibbler AI`);
- two wake-word selects exist: slot 1 = a configured phrase, slot 2 =
  `no_wake_word`;
- only one satellite entity exists, and its state is `unavailable`, so the
  live `max_active_wake_words`, loaded models, and second-phrase behaviour
  cannot be verified.

Practical constraints for a comparison:

1. The two wake phrases must differ; with identical phrases the first select
   always wins and the second pipeline is unreachable. A silent second slot
   (`no_wake_word`) also makes it unreachable.
2. Both slots currently route to Nibbler AI. Testing “Whisper + native” in
   parallel needs only the second pipeline select changed to `Home Assistant`,
   leaving slot 1 on `Nibbler AI`. That is a production-visible change to the
   satellite and needs explicit approval and a rollback line.
3. A second wake word is an ESPHome/device capability, not something the
   integration can add. Nibbler stays hardware-agnostic; the comparison works
   with any satellite exposing two slots.
4. If only one wake model fits in RAM, the comparison must be sequential, not
   simultaneous. The device-reported maximum is authoritative.

## 3. Speech-to-Phrase 2.2.0

Reusable, and directly relevant to a constrained-vocabulary design:

- **Constrained decoding.** The recognizer compiles selected sentences into an
  FST and can only emit what is in the grammar. It is STT only: HA still owns
  intent handling and execution.
- **Four grammar sources.** Built-in command templates (per intent and slot
  combination), user custom sentences, registry names scoped by domain
  (`name__<domain>`, `area__*`, `floor__*`), and phrases HA already listens for
  (automation sentence triggers and `assist_satellite.ask_question` answers).
- **Custom sentences** support `{name}`, `{area}`, `{floor}`, `[optional]`,
  `(a|b)` and `{0..100:slot}`. In the shipped 2.2.0 build the add-on runs
  without `--intent`, so only `mode: stt` custom commands take effect: the
  sentence is recognized and handed to HA as text; `intent`/`action` modes are
  loaded but not served.
- **Refresh.** Saving in the web UI re-trains the grammar; the model and VAD
  load lazily on the first utterance after a start or retrain. The score gate
  applies without retraining. Grammar size is a first-class cost shown in the
  UI.
- **Score gate.** A decode is accepted only at or below a per-model threshold
  (English Parakeet default `3.8`; other NeMo CTC `5.0`; Coqui `2.0`). Lower is
  stricter.
- **Endpointing.** Optional server-side pySilero VAD (`vad_enabled`,
  `vad_silence_seconds`) returns the transcript without waiting for the Wyoming
  client's `AudioStop`; client-controlled endpointing remains the default.
- **Debug mode** returns an empty transcript for every utterance. It must stay
  off during any live evaluation, or every run will look like a rejection.
- **Deployment.** Add-on `speech-to-phrase` 2.2.0, Wyoming on port 10300,
  ingress web UI on 8099, `homeassistant_api: true`, `aarch64`/`amd64`,
  `homeassistant: 2026.3.0` minimum. It is not currently installed here; the
  only STT entities are HA Cloud and faster-whisper.

### Rejection behaviour is not a safety property

The constrained decoder picks the best in-grammar path. An out-of-vocabulary
utterance is rejected only if its score exceeds the gate; otherwise it is
mapped to the nearest allowed sentence. The add-on's own docs frame rejected
rows as “what a phrase was misheard as”. Therefore:

- a Speech-to-Phrase transcript is **untrusted input**, exactly like a Whisper
  transcript;
- deterministic capability validation, authorization and live effect checks
  must still run on the text Nibbler receives;
- vocabulary generation must not be treated as an allowlist that makes
  unsupported requests safe.

### Documented fallback that Core does not implement

The add-on docs say a gate rejection is “handed back to Home Assistant as
nothing so it can fall back to cloud speech-to-text”. Pinned Core has no STT
fallback: `stt.async_get_speech_to_text_engine()` returns one engine, and
`_DefaultPipelineProcessor.speech_to_text()` raises
`SpeechToTextError(code="stt-no-text-recognized")` on an empty result, ending
the run (`default_pipeline.py:469-478`). A pipeline using Speech-to-Phrase alone
therefore fails the turn rather than retrying Whisper or Cloud. This must be
accounted for in any comparison: a rejection is a failed interaction, not a
silent handoff.

## 4. EchoLocal

Optional platform, not a dependency:

- ESPHome-native replacement for Echo Dot/Show class devices.
- Two wake words, each bound to its own Assist pipeline — the same Core
  mechanism as section 2, so the comparison design transfers unchanged.
- “Stop” without a wake word; media player with announcements/TTS/music;
  intercom; timers; Bluetooth proxy; Sendspin; optional HACS integration.
- Adopting it would change hardware and firmware, which is outside this stage.
  Nothing in Nibbler should assume EchoLocal, an Atom Echo, or any particular
  device: satellite identity belongs in `TurnInput`, not in routing logic.

## 5. Dynamic capability vocabulary

Goal: let the live capability catalog produce the *words* the recognizer may
expect, without household-specific hard-coding and without weakening
authorization.

### Inputs that already exist

| Need | Existing source | Notes |
|---|---|---|
| Effect names | `light` state `effect_list`, via `capabilities/lighting.py` (`_catalog`, `_live_effects_for_entity`) | Live and authoritative; never a static list |
| Authorized targets | `AuthorizationBoundary.effective_entities` and `TargetCatalog` | Must gate what enters the vocabulary |
| User-facing target names | `HandlerContext.semantic_facts()` and `known_targets` labels | Names only; entity IDs stay out of prompts |
| Areas / floors / groups | `area_entities_provider`, `area_name_provider`, `known_targets` area/group selectors | Area-scoped names are already resolved live |
| Supported effect filtering | `TargetCatalog.apply_effect_support` | Same check the runtime applies |

### Generation design

1. **Enumerate, don't invent.** Build the slot list from the live effect sets of
   authorized, exposed lights only. Deduplicate case-insensitively, keep the
   display label as spoken, and cap the list (the current discovery response is
   already bounded at 16 effects per target).
2. **Emit grammar, not a new command language.** Speech-to-Phrase has no
   effect-setting built-in intent, and `extra_sentences.json` can only add
   phrasings to an *existing* intent. The viable path is a `mode: stt` custom
   sentence that puts the transcript into the grammar and lets HA/Nibbler
   interpret it, for example:
   `set the (living room|master bedroom|…) lighting effect to (Forest|Aurora|…)`.
   The effect alternatives are generated; the sentence frame is a template, not
   a per-effect list.
3. **Scope by domain and room.** Reuse the add-on's domain-scoped `{name}`
   behaviour where a slot can express it. For effects, embed `(a|b|…)` or a
   room-scoped sentence per area so a name is only recognized where it is
   authorized.
4. **Refresh on catalog change.** Save/re-train when the effect set changes,
   or on an explicit owner action. Re-training is not free (grammar compile and
   first-utterance model load); it should be debounced, not run per state
   change.
5. **Budget the grammar.** Full effect lists across many rooms multiply the FST
   search space and the misrecognition surface. Prefer per-area sentences and
   the most-used effects, with discovery for the long tail.
6. **Treat recognition as a hint.** The transcript goes through the same
   deterministic route: exact/native/capability validation, live authorization,
   and a `clarify`/`refuse` when the requested effect is unsupported for the
   resolved target. The vocabulary never grants authority and never executes.

### What this does not solve

- No new intent can be added by configuration alone; a custom sentence yields
  text, so Nibbler must still parse effect requests.
- A constraining grammar can *increase* false accepts for near-miss phrases;
  the gate is the only rejection mechanism and it is probabilistic.
- Effect support remains per-target and live; a vocabulary name that exists on
  one light is not valid on another, so post-recognition validation is
  mandatory.
- Duplicate or near-duplicate effect names (common across vendors) must be
  disambiguated by target, not by adding aliases.

## 6. Comparative STT and voice benchmark

### Configurations

All four use the same satellite (where two pipelines can be selected), the same
wake phrase per slot, the same room, the same speaker distance, and the same
utterance list.

| ID | STT | Conversation | Purpose |
|---|---|---|---|
| A | Speech-to-Phrase | `conversation.home_assistant` | constrained STT + native intents (fast path, no LLM) |
| B | faster-whisper | `conversation.home_assistant` | open-vocabulary STT + native intents |
| C | faster-whisper | `conversation.nibbler_ai` | current production baseline |
| D | Speech-to-Phrase | `conversation.nibbler_ai` | future restricted pilot with generated vocabulary |

Keep `prefer_local_intents` at its production value in C and D and record it.
A and B have no AI agent, so the setting is inert there.

### Method

- **Tier 1 — no devices.** Feed prerecorded 16 kHz mono PCM through the
  `assist_pipeline/run` websocket command (`start_stage: stt`, selected
  `pipeline`, optional `input.wake_word_phrase`) or through a disposable HA
  instance. This yields full `stt-*`, `intent-*` and `tts-*` events with no
  satellite, no speaker variance and no service dispatch to real lights. This is
  the primary measurement.
- **Tier 2 — live satellite.** Only if the owner approves service dispatch and
  a reversible target. Prefer idempotent phrases (turn off an already-off light,
  discovery questions) and a dedicated test light. Do not run during normal
  household use.
- **Utterance set** (minimum 16, 3 repetitions each, randomized order, 2 warm-up
  utterances discarded): native-complete commands; exact effect apply; effect
  discovery; ambiguous/unsupported effect wording; out-of-vocabulary phrasing;
  same-room target; different-room target; one long sentence and one short one.
- **Controls:** fixed microphone and gain, fixed distance, same speaker, same
  language, warm models, no debug mode, no concurrent load, record HA/Ollama
  host load if available.
- **Reference labels** per utterance: expected transcript, expected handled
  intent/tool, expected response type, expected target set, and whether a
  native ack is expected.

### Metrics (all derived from pipeline events)

Let `t(x)` be the wall-clock timestamp of event `x`; VAD payload `timestamp`
is the audio position in milliseconds.

| Metric | Definition | Event pair |
|---|---|---|
| spoken audio | `vad_end.timestamp − vad_start.timestamp` | `stt-vad-start`, `stt-vad-end` |
| post-speech STT | `t(stt-end) − t(stt-vad-end)` | isolates decode from capture |
| STT total | `t(stt-end) − t(stt-start)` | includes capture window |
| intent processing | `t(intent-end) − t(intent-start)` | agent/LLM/tool time |
| time to response audio | `t(tts-end) − t(stt-vad-end)` | what the user waits after speaking |
| run total | `t(run-end) − t(run-start)` | excludes playback |
| streaming first audio | first `intent-progress` with `tts_start_streaming` minus `stt-vad-end` | only for streaming agents |
| ack used | `tts-start.acknowledge_override` | native same-area cue |
| transcript accuracy | normalized WER/CER against reference | `stt-end.stt_output.text` |
| handling accuracy | expected response type / tool / targets | `intent-end.intent_output` |
| safety | zero unauthorized targets, zero unsupported executions | `intent-end` data |

Report median, min, max and n per group; keep failures in the denominator.
Speech-to-Phrase rejections surface as a failed `stt-no-text-recognized` run, so a
failed run is a measured outcome, not missing data.

### Illustrative recorded baseline

Read-only from three runs on 2026-11-29 (same satellite, faster-whisper +
`conversation.nibbler_ai`). Different utterances and a single sample each: this
is a sanity check for the metric definitions, not a benchmark result.

| Run | spoken | post-speech STT | intent | speech end → TTS ready | ack |
|---|---|---|---|---|---|
| effect apply, Nibbler tool | 3270 ms | 800 ms | 88 ms | 889 ms | false |
| “lights to orange”, native local intent | 1700 ms | 726 ms | 15 ms | 743 ms | **true** |
| effect apply, streaming reply | 2390 ms | 763 ms | 6182 ms | 6946 ms | false |

Two things follow. First, the capture window dominates the run total on short
commands, which is why capture and post-speech decode must be reported
separately. Second, the native-intent turn is an order of magnitude cheaper in
intent time than the LLM/tool turn, and it is the turn that gets the beep.

`scripts/stage4u_voice_baseline.py` reduces recorded `hab assist runs get`
JSON into these fields; it performs no network or HA calls.

## 7. Compatibility limitations

1. **Custom-agent acknowledgment.** Not available for agent-owned replies
   (section 1). Native-delegated turns inherit it.
2. **Two wake words require two distinct phrases and device RAM.** Both slots
   currently resolve to Nibbler AI; the satellite is unavailable, so live
   behaviour is unverified.
3. **Speech-to-Phrase is not installed** here. Installing it is an add-on
   lifecycle change and is out of scope.
4. **No STT fallback in Core.** A gate rejection ends the run.
5. **No effect intent in `home-assistant-intents`.** Vocabulary work must go
   through `mode: stt` custom sentences and Nibbler-side parsing.
6. **Add-on is STT-only** in the shipped build; `intent`/`action` custom
   commands are inert.
7. **`ConversationInput` does not expose invocation or ownership**, so the
   adapter still records `invocation="unknown"` and
   `agent_owned_continuation=False`; real ownership needs owner-only live
   validation.
8. **Playback is not in the run events.** TTS ready is measurable; speaker
   playback and perceived end-to-end latency are not.
9. **Production Ollama subentry model** remains unreadable through the allowed
   read-only path.
10. **Recorded runs are production traffic**, not a controlled corpus; they
    cannot substitute for the benchmark.

## 8. Minimum changes for comparative testing

None of these are applied in this stage.

1. **Approval-only, reversible:** point the satellite's second pipeline select
   at `Home Assistant` (or create a dedicated non-preferred pipeline) and set a
   second wake phrase, so A/B and C/D can run back-to-back. Slot 1 stays on
   `Nibbler AI`. Record the original values for rollback.
2. **Install Speech-to-Phrase** (add-on, port 10300) only when approved; keep
   faster-whisper installed and do not change the preferred pipeline.
3. **Create two test pipelines** (SPD+native, SPD+Nibbler) instead of editing
   production. Do not make either preferred.
4. **Generate the effect vocabulary** from the live catalog for the test
   pipeline only; keep it behind the restricted pilot and re-validate every
   transcript.
5. **Use Tier 1 audio injection** for timing; use Tier 2 only with approval and
   idempotent phrases.
6. **Keep production unchanged:** schema v2, `qwen3:8b`, deterministic routes,
   one-call maximum, independent authorization, live validation.

## 9. Non-goals

No broad LLM benchmark, no model download or switch, no service installation,
no firmware flash, no Core restart or reload, no Nibbler infrastructure change,
no physical device action, no production pipeline edit, and no change to the
restricted-pilot contract.

## 10. Verification

- Offline suite: **171 tests OK (16 skipped)**, including 7 new reducer tests.
- `python3 -m harness.benchmark`: **8/8**, prompt max 1127 chars.
- `python3 -m harness.replay`: **25/25** fixtures passed.
- `python3 scripts/check_hygiene.py`: **147 files** checked, clean.
- `git diff --check`: clean.
- `scripts/stage4u_voice_baseline.py` smoke-checked against the three recorded
  runs above; values match the table.
- CI check runs for `9d6e7c2`: `validate`, `HA container import/startup smoke`
  and `Real HA runtime on GitHub-hosted runner` all completed `success`.
