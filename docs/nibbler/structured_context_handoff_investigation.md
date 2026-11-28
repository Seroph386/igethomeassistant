# Structured context handoff investigation

Status: **design finding from offline source review and harness replay**. No
Home Assistant configuration was changed and no live conversation was run.

## Question

Can the deterministic Stage 4J-style lighting automation pass structured
context to a future Nibbler conversation entity, so a follow-up such as “use
the second one” can be resolved without asking the user to repeat the target?

Can an internal Home Assistant event, or another supported mechanism, carry
that context into the next turn?

## Home Assistant 2026.11.3 evidence

| Source | Finding |
|---|---|
| `homeassistant/components/conversation/trigger.py` | Sentence-trigger payload includes `sentence`, `details`, `slots`, `device_id`, `satellite_id` and `user_input.as_dict()`, which includes `conversation_id`. |
| `homeassistant/components/conversation/__init__.py` | `async_set_agent` registers a `ConversationEntity` as a selectable agent. `async_handle_sentence_triggers` and `async_handle_intents` are separate public helpers. |
| `homeassistant/components/assist_pipeline/default_pipeline.py` | For a non-default agent, sentence triggers run before local intents and the selected agent. A trigger match sets `processed_locally: true`. |
| `homeassistant/components/assist_pipeline/default_pipeline.py` | Agent-owned continuation sets `_intent_agent_only`, routing the next turn only to that agent and skipping sentence triggers/local intents. |
| `homeassistant/components/conversation/chat_log.py` / `conversation/util.py` | `ChatLog.continue_conversation` is derived from the last assistant message ending in `?`, `;` or `？`, and `ConversationResult` can carry `continue_conversation`. |
| `homeassistant/components/assist_pipeline/default_pipeline.py` | The trigger-matched branch constructs `ConversationResult` without `continue_conversation`, so a sentence-trigger reply ending in `?` does **not** reserve the next turn. |
| `homeassistant/helpers/chat_session.py` | Chat sessions expire after five minutes and check the owning user; anonymous shared satellites have no speaker identity. |
| Event-bus behavior | Home Assistant events are delivered to listeners present at fire time. There is no event replay for a later conversational turn. |

## Conclusion

A sentence-trigger automation can preserve **original wording**, resolved
target and numbered options, but only if it writes them somewhere structured.
`set_conversation_response` alone is not enough: it carries speech text, not a
typed handoff, and the trigger path does not claim continuation.

The future custom agent can own continuation once it is selected and returns
`continue_conversation: true`. However, that is a different path from the
Stage 4J trigger: once the agent owns the next turn, sentence triggers and
ordinary local intents are skipped. The agent must explicitly delegate native
commands during a reserved turn.

**Session-state handoff is not `continue_conversation`.** A handoff supplies
advisory context to a later turn; `continue_conversation` reserves that turn for
the agent. A handoff alone neither reserves nor extends satellite listening,
and this investigation does not claim continuous listening.

## Transport evaluation replayed in the harness

| Transport | Feasibility | Decision |
|---|---|---|
| **In-memory state inside the same custom agent** | Best for follow-ups after the agent owns the turn. Lost on restart. | Use for native agent-to-agent continuity. |
| **Helper entity used as a keyed handoff bus** | Can bridge a Stage 4J-style automation to the future agent. Must be keyed by conversation ID plus caller/origin, expire quickly and be single-use. | Recommended for a later, separately approved automation change. |
| **Internal Home Assistant event carrying a Stage 4J outcome** | Useful to notify a listener at the same instant. Not replayable; an event fired before a listener exists, or while none is attached, is missed. | Useful as notification only; unsuitable as the primary replayable handoff. |
| **Machine-readable marker in assistant chat-log text** | Round-trips, but the marker is user-visible and depends on a private text convention. | Rejected for normal use; retained only as a feasibility test. |
| **Generic event-bus handoff read on a later turn** | No replay. | Rejected as a primary handoff. |

## Structured outcome contract

The harness models four Stage 4J outcome kinds:

- `command`: records the target and effect already accepted by a script;
- `discovery`: records the target and available ordered options;
- `clarification`: records ordered pending choices and the original prompt;
- `refusal`: invalidates all actionable context.

Every envelope has an `event_id`, `conversation_id`, caller/origin key, prompt
text and TTL. Duplicate event IDs are ignored. Missing, mismatched, expired or
dropped events seed nothing. The router never parses assistant response text
or LLM conversation history to recover handoff state.

## Required invariants

- Handoff records are advisory context, never authority to act.
- Every execution re-checks authorization through the existing scripts.
- Explicit targets always override handoff or remembered targets.
- Invalid or unauthorized explicit targets never fall back to remembered context.
- Conversation ID alone is not sufficient on anonymous shared satellites;
  ordinal choices must be refused there.
- All handoff state is short-lived and single-use.
- Refusal and authorization failure invalidate actionable context.
- Native and custom paths cannot both execute the same request.

The harness implements these invariants in `harness/handoff.py`,
`harness/stage4j.py`, `harness/session.py` and `harness/router.py`, with
synthetic fixtures covering matching, mismatched, duplicate, missing, dropped
and expired outcomes.
