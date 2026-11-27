# Shelly Detached Switch v2 - Pilot Acceptance

This document records Game Room pilot acceptance evidence, status, and remaining test procedures for the Shelly detached-switch + HA-confirmation v2 design.

## Scope and guardrails

- **Baseline implementation commit (tested):** `98e1e13192cd58eaba489a821cc8ef7221652406` (`devl`, not merged to `main`).
- **Architecture unchanged:** Shelly fallback is relay-state based (not wall-switch/requested-light-state/direction-aware). No automatic fixture recovery/power restoration. No extra HA dependencies for local switch operation.
- **Canonical defaults unchanged:** HA `confirm_timeout_seconds=5`, Shelly `TIMEOUT_MS=8000`.
- **Live changes:** No JavaScript, blueprint, canonical timeout defaults, live HA configuration, or Shelly devices modified by this documentation update. No automations reloaded, no Master Bedroom migration, no merge to `main`.

## Measurement note

**HA entity-state response times** reported here are measured from Home Assistant recorder/entity-state timestamps (`last_changed`/history values as observed through HA). They include HA state processing/integration reporting latency and are not the same as independently measured physical device response times (wall-switch actuation, relay contact closure, fixture power/light emission, or network-path timing measured at the device). Where physical timing is not independently measured, it is explicitly labeled as HA-observed/entity-history timing.

## Acceptance status

| Test | Status | Evidence / Notes |
|---|---|---|
| Normal smart-light operation (Game Room pilot, 4 physical inputs) | **Completed - PASS** | All 4 inputs triggered HA automation, changed `light.game_room_light`, and produced virtual confirm. Confirm latency 128-216 ms (HA entity-state). Relay continuously energized; responsiveness `Available`. |
| External smart-light control compatibility (IKEA BILRESA Matter scroll wheel between switch interactions) | **Completed - PASS** | Matter/scroll-wheel automation changed light state between physical wall-switch interactions; subsequent Shelly interactions correctly toggled current light state without cutting fixture power. No fallback signature. |
| Previously completed fallback/responsiveness incident test (no HA confirmation during Govee `Missing`/unresponsive period) | **Completed - PASS (incident-context)** | Two relay power disconnections ~8.1s after relay-on interactions without HA confirm; immediate relay restoration on subsequent physical switch interactions (~54 ms, HA entity history). Govee recovered after manual power cycling. **Distinct from outstanding independent HA outage test.** |
| Independent Shelly relay operation without HA confirmation (controlled, automation-disabled initial method) | **Pending** | Procedure prepared below; not yet executed as controlled acceptance test. |
| Return to normal smart-light operation after HA connectivity restored | **Pending** | Execute after controlled independent fallback test/recovery. |
| Shelly reboot and automatic script startup | **Pending** | Verify script auto-start and detached fallback behavior after reboot. |
| Optional per-device timeout tuning (`confirm_timeout_seconds=2`, `TIMEOUT_MS=4000`) | **Optional - Not executed** | Do not apply to canonical defaults until additional reliable testing establishes timing. |

## Completed evidence

### 1) Normal smart-light operation pilot - PASS

- **Date/window (UTC):** `2026-11-27T19:35:29Z` to `2026-11-27T19:45:29Z` (read-only HA history/logbook inspection).
- **Automation:** `automation.game_room_shelly_detached_switch_smart_light_event_confirm` (Game Room pilot, temporary v2 pilot blueprint; unchanged).
- **Result:** 4/4 physical switch interactions passed normal smart-light path.

| # | Physical input (`binary_sensor.shelly_game_room_input_0`) | HA automation trigger | Smart light (`light.game_room_light`) | Virtual confirm (`switch.shelly_game_room_switch`) | Input → light (HA entity-state) | Input → confirm (HA entity-state) | Relay (`switch.shelly_game_room`) | Responsiveness (`sensor.game_room_light_status`) | Result |
|---:|---|---|---|---:|---:|---:|---|---|---|
| 1 | `off→on` 19:44:07.754861Z | 19:44:07.755591Z | `off→on` 19:44:07.918766Z | `off→on` 19:44:07.970398Z; `on→off` 19:44:15.788625Z | 0.164s | 0.216s | No change; continuously energized | Available | Pass |
| 2 | `on→off` 19:44:20.878383Z | 19:44:20.879148Z | `on→off` 19:44:20.952987Z | `off→on` 19:44:21.006635Z; `on→off` 19:44:28.905447Z | 0.075s | 0.128s | No change; continuously energized | Available | Pass |
| 3 | `off→on` 19:44:45.454129Z | 19:44:45.454880Z | `on→off` 19:44:45.531241Z | `off→on` 19:44:45.587479Z; `on→off` 19:44:53.487243Z | 0.077s | 0.133s | No change; continuously energized | Available | Pass |
| 4 | `on→off` 19:45:21.850107Z | 19:45:21.850820Z | `on→off` 19:45:21.974959Z | `off→on` 19:45:22.027150Z; `on→off` 19:45:29.883074Z | 0.125s | 0.177s | No change; continuously energized | Available | Pass |

**Observations:**
- HA virtual confirmation latency: **128 ms to 216 ms** (HA entity-state measurements).
- Physical relay remained continuously energized (`switch.shelly_game_room` had 0 state changes in the 10-minute window; current/on).
- Responsiveness sensor remained `Available` for all recorded values in the window.
- No unexpected fallback events.

### 2) External smart-light control compatibility - PASS

- During the same pilot window, `light.game_room_light` had two `off→on` transitions not caused by the Shelly detached-switch automation:
  - `2026-11-27T19:44:38.773866Z` - logbook context: `automation.game_room_ikea_bilresa_scroll_wheel`, triggered by `state_changed`.
  - `2026-11-27T19:45:15.738761Z` - logbook context: `automation.game_room_ikea_bilresa_scroll_wheel`, triggered by `state_changed`.
- User confirmed these correspond to Matter button/scroll wheel testing.
- **Assessment:** The IKEA BILRESA Matter scroll wheel automation successfully changed light state between physical wall-switch interactions. Subsequent Shelly interactions correctly toggled the *current* light state and produced normal HA confirmations without cutting fixture power. No relay fallback signature.

### 3) Previously completed fallback/responsiveness incident test - PASS (incident-context)

This was observed during the earlier Game Room pilot incident when the Govee responsiveness status was `Missing`/unresponsive and HA confirmation was not provided. It is **not** the same as the outstanding controlled independent HA outage test.

- **Window (UTC):** `2026-11-27T19:30:54Z` to `2026-11-27T19:31:29Z` (input transitions/automation triggers observed); light recovery at `19:31:41.557Z`.
- **Observed behavior:**
  - 4 input transitions triggered `automation.game_room_shelly_detached_switch_smart_light_event_confirm`.
  - No HA confirm observed (`switch.shelly_game_room_switch` cleared/stayed off during incident window).
  - Two successful relay power disconnections occurred after approximately **8.1 seconds** without HA confirmation (relay-on interactions): `switch.shelly_game_room` `on→off` at `19:31:02.376Z` and `19:31:22.228Z`.
  - Immediate relay power restoration occurred on subsequent physical switch interactions: `switch.shelly_game_room` `off→on` at `19:31:05.427Z` and `19:31:29.370Z`; restoration timing approximately **54 ms** based on HA entity history (HA-observed/entity-state measurement, not independently measured physical relay timing).
  - `light.game_room_light` remained unchanged until `19:31:41.557Z`, consistent with responsiveness gate preventing confirm/command path as designed.
  - Govee availability recovered following manual power cycling (as reported/observed during incident recovery).
- **Assessment:** Relay-state fallback behaved as intended for the no-confirm/unresponsive-responsiveness condition. This validates fallback behavior in incident context; it does **not** replace a controlled HA-unavailable/automation-disabled outage acceptance test.

## Pending acceptance tests (prepared)

### A. Independent Shelly relay operation without HA confirmation (controlled)

- **Purpose:** Validate local Shelly relay-state fallback when HA confirmation is intentionally unavailable, independent of Govee responsiveness behavior.
- **Method distinction:** Initial controlled test uses **temporary disabling of the Game Room automation** (approved, reversible HA action). This is **not** a complete HA outage test; HA Core, network, and other entities may remain available. A complete HA outage test is a separate, later scenario.
- **Preconditions:** Game Room Shelly v2 script installed; relay responsive; no unrelated maintenance; user approval before any HA change.
- **Expected:**
  - Relay OFF at input: Shelly turns relay ON immediately.
  - Relay ON at input: Shelly clears confirm and turns relay OFF after `TIMEOUT_MS` from latest interaction if no HA confirmation received.
  - Rapid interactions may be coalesced; relay OFF occurs after timeout from latest interaction.
  - Next physical input restores relay power immediately.
  - No HA automatic fixture recovery/power restoration.
- **Evidence to capture:** physical input times, `binary_sensor.shelly_game_room_input_0`, `switch.shelly_game_room`, `switch.shelly_game_room_switch`, `light.game_room_light`, automation state/logbook, errors. Clearly label HA entity-state timings.

### B. Return to normal smart-light operation after HA connectivity restored

- **Purpose:** Confirm normal v2 smart-light/confirm path resumes after the controlled no-confirm test.
- **Preconditions:** Test A complete; Game Room automation re-enabled with approval; entities responsive.
- **Expected:** input triggers HA automation; light reaches expected state; HA sets confirm only after responsiveness checks; relay remains continuously energized; no fallback.
- **Evidence:** input/trigger/light/confirm timestamps, input-to-light/input-to-confirm HA entity-state latency, relay continuity, responsiveness state, errors.

### C. Shelly reboot and automatic script startup

- **Purpose:** Verify Shelly local fallback script auto-starts and detached behavior is restored after reboot.
- **Preconditions:** Shelly script configured for automatic startup; approved maintenance window.
- **Expected:** Shelly reboots/reconnects; script runs automatically; detached relay-state fallback behavior restored. HA control resumes only when entities/responsiveness are healthy.
- **Evidence:** Shelly availability/reconnect timeline, post-reboot input behavior, relay/confirm/light/responsiveness history, any script/startup errors exposed.

## Optional test (not executed)

### Optional per-device timeout tuning

- **Candidate:** `confirm_timeout_seconds = 2`, `TIMEOUT_MS = 4000`.
- **Status:** Optional only. **Do not apply to canonical defaults** until additional reliable testing establishes timing.
- **Constraints:** Preserve `TIMEOUT_MS > (confirm_timeout_seconds * 1000) + HA execution margin`. Test representative conditions; watch for false relay cutoffs/late confirmations.
- **Canonical defaults remain:** `confirm_timeout_seconds = 5`, `TIMEOUT_MS = 8000`.

## Separate workstream

Govee connectivity/responsiveness root-cause investigation is separate. It should not block Shelly rollout unless normal smart-light confirmation fails while the fixture is healthy. The v2 responsiveness gate, Shelly script, blueprint, and automation configuration remain unchanged.