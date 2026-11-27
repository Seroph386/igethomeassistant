# Shelly Detached Switch v2 - Pilot Acceptance

This document records Game Room pilot acceptance evidence, rollout acceptance criteria, and remaining deferred/optional test procedures for the Shelly detached-switch + HA-confirmation v2 design.

## Rollout acceptance decision

**Game Room v2 pilot: ACCEPTED for rollout.**

The required pilot evidence for normal smart-light operation, external control compatibility, controlled no-confirm fallback behavior, and recovery has passed. Remaining unexecuted tests are **deferred or optional/nonblocking** and are **not marked as passed**. They may be validated during naturally occurring outages or future maintenance.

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
| Normal smart-light operation (initial pilot) | **Completed - PASS** | 4/4 physical inputs triggered HA automation, changed `light.game_room_light`, and produced virtual confirm. Confirm latency 128-216 ms (HA entity-state). Relay continuously energized; responsiveness `Available`. |
| External smart-light control compatibility (IKEA BILRESA Matter scroll wheel) | **Completed - PASS** | Matter/scroll-wheel automation changed light state between physical wall-switch interactions; subsequent Shelly interactions correctly toggled current light state without cutting fixture power. |
| Previously completed fallback/responsiveness incident test (Govee `Missing`/no HA confirm) | **Completed - PASS (incident-context)** | Two relay power disconnections ~8.1s after relay-on interactions without HA confirm; immediate relay restoration on subsequent physical switch interactions (~54 ms, HA entity history). Govee recovered after manual power cycling. **Distinct from controlled/complete HA outage tests.** |
| Controlled independent fallback (temporary automation disable) | **Completed - PASS** | 3/3 successful power cycles without HA confirmation. Average HA-observed OFF latency **8.131s**; average restoration latency **52ms**. Zero HA confirmations. |
| Recovery after reenabling Game Room automation | **Completed - PASS** | 11/11 successful smart-light operations and confirmations after re-enable. Zero relay power cuts; responsiveness `Available` throughout. |
| Rapid switching with HA available | **Completed - PASS** | Multiple physical interactions occurred within the eight-second fallback window during recovery validation without unintended relay power cuts. |
| Rapid switching without HA confirmation | **Optional - Nonblocking** | Not executed. Sub-timeout coalescing may be validated during naturally occurring outages or future maintenance. Do not mark as passed. |
| Complete HA outage testing | **Deferred - Not required for rollout acceptance** | Not executed. Deferred due to disruption of the household's HA environment. May be validated during naturally occurring outages or future maintenance. Do not mark as passed. |
| Shelly reboot and automatic script startup | **Deferred - Not required for rollout acceptance** | Not executed. Deferred due to disruption associated with power cycling the circuit. May be validated during naturally occurring outages or future maintenance. Do not mark as passed. |
| Shorter fallback timeout tuning (`confirm_timeout_seconds=2`, `TIMEOUT_MS=4000`) | **Optional - Nonblocking** | Not executed. Do not apply to canonical defaults until additional reliable testing establishes timing. |

**Combined normal-operation results (initial pilot + recovery):** **15/15** successful confirmations; confirmation latency range **103-1029 ms** (HA entity-state). The 1.029-second confirmation demonstrates the risk of the original 1000 ms Shelly fallback timeout and supports keeping the conservative canonical defaults.

## Completed evidence

### 1) Normal smart-light operation pilot - PASS

- **Window (UTC):** `2026-11-27T19:35:29Z` to `2026-11-27T19:45:29Z` (read-only HA history/logbook).
- **Automation:** `automation.game_room_shelly_detached_switch_smart_light_event_confirm` (Game Room pilot, temporary v2 pilot blueprint; unchanged).
- **Result:** 4/4 physical inputs passed.

| # | Physical input | HA trigger | Light change | Confirm ON | Input→Light (HA) | Input→Confirm (HA) | Relay | Responsiveness | Result |
|---:|---|---|---|---|---:|---:|---|---|---|
| 1 | 19:44:07.754861Z `off→on` | 19:44:07.755591Z | 19:44:07.918766Z `off→on` | 19:44:07.970398Z | 0.164s | 0.216s | continuous ON | Available | Pass |
| 2 | 19:44:20.878383Z `on→off` | 19:44:20.879148Z | 19:44:20.952987Z `on→off` | 19:44:21.006635Z | 0.075s | 0.128s | continuous ON | Available | Pass |
| 3 | 19:44:45.454129Z `off→on` | 19:44:45.454880Z | 19:44:45.531241Z `on→off` | 19:44:45.587479Z | 0.077s | 0.133s | continuous ON | Available | Pass |
| 4 | 19:45:21.850107Z `on→off` | 19:45:21.850820Z | 19:45:21.974959Z `on→off` | 19:45:22.027150Z | 0.125s | 0.177s | continuous ON | Available | Pass |

### 2) External smart-light control compatibility - PASS

- `light.game_room_light` had two `off→on` transitions not caused by the Shelly detached-switch automation:
  - `2026-11-27T19:44:38.773866Z` - logbook: `automation.game_room_ikea_bilresa_scroll_wheel`, triggered by `state_changed`.
  - `2026-11-27T19:45:15.738761Z` - logbook: `automation.game_room_ikea_bilresa_scroll_wheel`, triggered by `state_changed`.
- User confirmed Matter button/scroll wheel testing. Subsequent Shelly interactions correctly toggled current light state without cutting fixture power. No fallback signature.

### 3) Previously completed fallback/responsiveness incident test - PASS (incident-context)

- **Window (UTC):** `2026-11-27T19:30:54Z` to `2026-11-27T19:31:29Z`; light recovery `19:31:41.557Z`.
- 4 input transitions triggered automation; no HA confirm observed. Responsiveness `Missing`/unresponsive during incident.
- Two relay power disconnections ~**8.1s** after relay-on interactions without HA confirm: `switch.shelly_game_room` `on→off` at `19:31:02.376Z`, `19:31:22.228Z`.
- Immediate relay restoration on subsequent physical switch interactions: `off→on` at `19:31:05.427Z`, `19:31:29.370Z`; restoration ~**54 ms** (HA entity history).
- Govee availability recovered following manual power cycling.
- **Distinct** from controlled independent HA outage/automation-disabled acceptance test.

### 4) Controlled independent fallback (automation disabled) - PASS

- **Window (UTC):** automation disabled `2026-11-27T19:58:33.974732Z`; evidence inspected through `20:00:08Z`; re-enabled `20:00:14.641415Z`.
- **Method:** Temporary disable of `automation.game_room_shelly_detached_switch_smart_light_event_confirm` only (approved, reversible). **Not a complete HA outage test.**
- **Result:** 3/3 successful power cycles without HA confirmation. Zero HA confirmations (`switch.shelly_game_room_switch` had 0 events; automation had no triggers while disabled).

| Cycle | Relay ON input | Relay OFF (fallback) | HA-observed OFF latency | Relay ON restore input | Relay ON (restore) | HA-observed restore latency |
|---:|---|---|---:|---|---|---:|
| 1 | 19:59:04.831018Z `off→on` | 19:59:12.954736Z | 8.124s | 19:59:15.206335Z `on→off` | 19:59:15.257977Z | 0.052s |
| 2 | 19:59:17.980792Z `off→on` | 19:59:26.118887Z | 8.138s | 19:59:27.416119Z `on→off` | 19:59:27.471572Z | 0.055s |
| 3 | 19:59:28.779630Z `off→on` | 19:59:36.909936Z | 8.130s | 19:59:38.431928Z `on→off` | 19:59:38.480735Z | 0.049s |

- **Averages (HA-observed):** OFF latency **8.131s**; restoration latency **52ms**.
- **Responsiveness:** `sensor.game_room_light_status` remained `Available`.
- **Rapid-switch sub-timeout coalescing:** Not explicitly exercised in this window; remains **optional/nonblocking**.

### 5) Recovery after re-enabling Game Room automation - PASS

- **Window (UTC):** `2026-11-27T20:00:14Z` onward (inspected through `20:03:03Z`).
- **Result:** 11/11 successful smart-light operations and confirmations. Zero relay power cuts (`switch.shelly_game_room` 0 changes). Responsiveness `Available` throughout.

| # | Input | Trigger | Light | Confirm ON | Input→Light (HA) | Input→Confirm (HA) |
|---:|---|---|---|---|---:|---:|
| 1 | 20:01:49.098024Z `off→on` | 20:01:49.098689Z | 20:01:49.174518Z `on→off` | 20:01:49.226767Z | 0.077s | 0.129s |
| 2 | 20:01:57.818433Z `on→off` | 20:01:57.819087Z | 20:01:57.967983Z `off→on` | 20:01:58.019244Z | 0.150s | 0.201s |
| 3 | 20:02:00.319778Z `off→on` | 20:02:00.320552Z | 20:02:00.365971Z `on→off` | 20:02:00.440558Z | 0.046s | 0.121s |
| 4 | 20:02:02.951916Z `on→off` | 20:02:02.952660Z | 20:02:03.095002Z `off→on` | 20:02:03.140440Z | 0.143s | 0.189s |
| 5 | 20:02:13.131593Z `off→on` | 20:02:13.132365Z | 20:02:14.107832Z `on→off` | 20:02:14.160577Z | 0.976s | 1.029s |
| 6 | 20:02:14.738531Z `on→off` | 20:02:14.739310Z | 20:02:14.901330Z `off→on` | 20:02:14.948182Z | 0.163s | 0.210s |
| 7 | 20:02:16.761575Z `off→on` | 20:02:16.762353Z | 20:02:16.864273Z `on→off` | 20:02:16.921965Z | 0.103s | 0.160s |
| 8 | 20:02:18.343188Z `on→off` | 20:02:18.343958Z | 20:02:18.388952Z `off→on` | 20:02:18.446092Z | 0.046s | 0.103s |
| 9 | 20:02:19.814685Z `off→on` | 20:02:19.815411Z | 20:02:19.860463Z `on→off` | 20:02:19.935310Z | 0.046s | 0.121s |
| 10 | 20:02:21.178171Z `on→off` | 20:02:21.178916Z | 20:02:21.263958Z `off→on` | 20:02:21.314254Z | 0.086s | 0.136s |
| 11 | 20:02:28.453298Z `off→on` | 20:02:28.454044Z | 20:02:28.586108Z `on→off` | 20:02:28.631198Z | 0.133s | 0.178s |

- **Rapid switching with HA available:** PASSED. Multiple interactions occurred within the eight-second fallback window without unintended relay power cuts.
- **Latency note:** Confirmation latency range in recovery was 103-1029 ms (HA entity-state). The 1.029s confirmation demonstrates the risk of the original 1000 ms Shelly fallback timeout and supports keeping conservative canonical defaults (`confirm_timeout_seconds=5`, `TIMEOUT_MS=8000`).

### 6) 20:00:04Z light ON event - not conclusively attributed

- `light.game_room_light` turned `on` at `2026-11-27T20:00:04.464729Z` during the controlled fallback window.
- Logbook shows no user/automation/trigger context. No correlated Shelly input, no Game Room detached-switch automation trigger (disabled), no confirm, no relay transition. `sensor.game_room_light_status` was `Available`.
- **Assessment:** Consistent with fixture recovery or an integration-originated state update after relay restoration, but **not conclusively attributed**. Not a pilot automation action and not a fallback event.

## Deferred / optional tests (prepared; not executed, not required for rollout acceptance)

These tests are **not marked as passed**. They may be validated during naturally occurring outages or future maintenance.

### A. Complete HA outage testing - DEFERRED (not required for rollout acceptance)

- **Status:** Deferred due to disruption of the household's HA environment.
- **Purpose:** Validate local Shelly relay-state fallback during true HA unavailability, not just automation-disabled.
- **Method distinction:** More disruptive than automation disable. Requires approved maintenance window and explicit rollback plan.
- **Expected:** Shelly behaves as local dumb relay-state fallback: relay OFF->ON immediately on input; relay ON->OFF after `TIMEOUT_MS` from latest interaction with no HA confirmation. After HA recovery, normal smart-light operation resumes only after entities/automation are healthy and responsiveness checks pass.
- **Evidence to capture:** HA availability/outage window, Shelly/relay/input/light/confirm/status histories, post-recovery normal-operation confirmation.

### B. Shelly reboot and automatic script startup - DEFERRED (not required for rollout acceptance)

- **Status:** Deferred due to disruption associated with power cycling the circuit.
- **Purpose:** Verify Shelly script auto-start and detached relay-state fallback after reboot.
- **Preconditions:** Script configured for auto-start on boot; approved maintenance window.
- **Expected:** After reboot, Shelly reconnects and script runs automatically; detached relay-state fallback behavior restored. HA control resumes only when entities responsive.
- **Evidence to capture:** Shelly availability timeline, post-reboot input test, relay/confirm/light/responsiveness history, script/startup errors if exposed.

### C. Rapid switching without HA confirmation - OPTIONAL / NONBLOCKING

- **Status:** Optional, nonblocking. Not executed.
- **Purpose:** Validate Shelly generation/timer behavior when multiple physical inputs occur within `TIMEOUT_MS` while no HA confirmation is delivered.
- **Preconditions:** Approved maintenance window; controlled no-confirm method (temporary Game Room automation disable, or approved equivalent). Distinct from complete HA outage.
- **Expected:** Each new input clears confirm and restarts fallback timer; rapid interactions may be coalesced. Relay OFF occurs after timeout from the **latest** interaction when no HA confirmation is received. No stale timer from prior interaction should cut power early/late unexpectedly.
- **Evidence to capture:** Input timestamps, relay OFF timing relative to latest input, confirm absence, relay ON restoration on next input, responsiveness/errors.

### D. Shorter fallback timeout tuning - OPTIONAL / NONBLOCKING

- **Candidate:** `confirm_timeout_seconds = 2`, `TIMEOUT_MS = 4000`.
- **Status:** Optional, nonblocking. **Do not apply to canonical defaults** until additional reliable testing establishes timing.
- **Constraints:** Preserve `TIMEOUT_MS > (confirm_timeout_seconds * 1000) + HA execution margin`. The observed 1.029s recovery confirmation indicates tight 1s fallback budgets are risky.
- **Canonical defaults remain:** `confirm_timeout_seconds = 5`, `TIMEOUT_MS = 8000`.

## Maintenance-window procedure (prepared; do not execute without approval)

This combines deferred/optional tests A, C, and recovery validation. Run only in an approved maintenance window; not required for rollout acceptance.

### Phase 0 - Preconditions and approval
- Confirm no Master Bedroom/canonical/default/script/blueprint changes.
- Identify rollback: restore HA connectivity/service; re-enable Game Room automation; verify entities healthy.
- Capture baseline states: automation, input, light, relay, confirm, responsiveness, Shelly availability.
- Announce test start timestamp (UTC).

### Phase 1 - Complete HA outage / no-confirm fallback (Deferred)
1. **Create outage by approved method** (e.g., controlled HA/service/network isolation appropriate for the environment). Do not use destructive config changes.
2. Verify HA is unavailable/unreachable from the test perspective; record timestamp.
3. Physical switch test A: relay ON at input -> expect no HA confirm, relay OFF after ~8s from latest interaction.
4. Physical switch test B: relay OFF at input -> expect immediate relay ON restoration.
5. Record observations and timestamps.

### Phase 2 - Rapid switching without HA confirmation (Optional/nonblocking)
1. While outage/no-confirm condition persists and relay is ON, perform rapid physical inputs within `TIMEOUT_MS` (e.g., 2-4 flips over 2-6 seconds).
2. Expected: coalesced timer behavior; relay OFF occurs after timeout from **latest** interaction; no stale early cutoff. Next input restores relay ON immediately.
3. Record exact physical input times as best possible; correlate with HA/Shelly entity histories after recovery.

### Phase 3 - Recovery
1. Restore HA connectivity by approved method; record restoration timestamp.
2. Confirm HA Core/entities stable; `sensor.game_room_light_status` Available; Shelly entities responsive.
3. Ensure `automation.game_room_shelly_detached_switch_smart_light_event_confirm` is enabled.
4. Perform normal physical switch tests (at least 3-4). Expected: HA trigger, light reaches expected state, confirm ON/OFF, relay continuously energized, no fallback.
5. Inspect history/logbook and record pass/fail.

### Phase 4 - Shelly reboot / auto-start (Deferred; can be same or separate maintenance window)
1. Capture baseline; confirm Shelly script auto-start enabled in Shelly config (read-only check where possible).
2. Reboot Game Room Shelly by approved method; record reboot timestamp.
3. Wait for reconnection; verify Shelly entities return.
4. Perform physical input test: relay-state fallback works locally; after HA/entities healthy, normal confirm path works.
5. Verify no unintended config drift; no Master Bedroom impact.

### Evidence checklist
- UTC timestamps for outage start/end, reboot, and each physical interaction.
- `binary_sensor.shelly_game_room_input_0`, `switch.shelly_game_room`, `switch.shelly_game_room_switch`, `light.game_room_light`, `sensor.game_room_light_status`, automation triggers/logbook.
- HA-observed latency calculations labeled as entity-state timing.
- Any errors from HA Core/Shelly/Govee logs.
- Explicit pass/fail per phase. Do not mark unexecuted tests as passed.

## Separate workstream

Govee connectivity/responsiveness root-cause investigation is separate. It should not block Shelly rollout unless normal smart-light confirmation fails while the fixture is healthy. The v2 responsiveness gate, Shelly script, blueprint, and automation configuration remain unchanged.