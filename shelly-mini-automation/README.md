# Shelly Detached Switch + Smart Light Fallback

This folder contains a paired Home Assistant blueprint and Shelly Gen4 script for
detached wall-switch control of smart lights.

The design keeps smart-light control in Home Assistant when possible, but uses
the Shelly relay as a local fallback based on **physical relay state**. It does
**not** use wall-switch position or requested smart-light direction to decide
relay fallback.

## Files

| File | Purpose |
|---|---|
| `Shelly-detached-switch.yaml` | Canonical Home Assistant blueprint (HA control + confirm). |
| `Shelly-detached-fallback.js` | Canonical Shelly Gen4 script (local relay fallback). |
| `Shelly-Detatched-Switch-Fall-Back.yaml` | Legacy/alternate blueprint retained for reference only. |
| `README.md` | Operating, configuration, and test documentation. |

## Operating scenarios

### 1. Normal operation (HA available, smart fixture responsive)

1. Physical switch is operated.
2. Shelly script receives the detached input event.
3. If relay is OFF, Shelly turns relay ON immediately.
4. If relay is ON, Shelly clears confirm and starts one fallback timer.
5. Home Assistant receives the explicit input state transition, checks responsiveness, sends `light.turn_on` or `light.turn_off` for the expected opposite state, and waits for the light to reach that state.
6. HA rechecks responsiveness and turns ON the Shelly confirm virtual boolean only after observing success.
7. Shelly sees confirm before timeout and keeps relay ON. Fixture power remains continuous.

### 2. Unresponsive smart fixture

1. Physical switch is operated.
2. HA attempts smart control, but the light/responsiveness entity is unresponsive or the light does not reach the expected state before timeout.
3. HA does **not** send confirm.
4. Shelly fallback timer expires and turns relay OFF, disconnecting fixture power.
5. The next physical switch interaction restores relay power immediately, allowing the fixture to reboot.
6. HA is not required to recover the fixture.

### 3. HA unavailable

1. Physical switch is operated.
2. No HA confirmation is received.
3. Shelly uses relay state only:
   - Relay OFF -> turn ON immediately.
   - Relay ON -> wait fallback timeout, then turn OFF.
4. The result is traditional dumb-switch behavior (alternating circuit power), independent of HA.

## Configuration requirements

### Shelly device

- Shelly Gen4 device with detached input configuration.
- Relay controls fixture power.
- Detached input reports the physical wall switch/button event used by the script.
- Virtual boolean component `boolean:200` (or configured ID) exists and is exposed to Home Assistant as a switch entity.
- Shelly script installed, enabled, and configured to start automatically on boot.

### Shelly script configuration

Edit `CONFIG` in `Shelly-detached-fallback.js` per device:

| Constant | Meaning | Typical value |
|---|---|---|
| `SW_INPUT` | Shelly input component ID | `0` |
| `SW_OUTPUT` | Shelly relay/switch component ID | `0` |
| `CONFIRMED_ID` | Virtual boolean ID for HA confirm | `200` |
| `TIMEOUT_MS` | Local fallback timeout in milliseconds | `8000` |
| `EVENTTYPE` | Input event to handle | `"toggle"` for wall switch, `"single_push"` for momentary button |

### Home Assistant blueprint inputs

| Input | Required | Default | Description |
|---|---:|---|---|
| `switch_input` | Yes | - | Shelly detached input binary sensor. |
| `light_target` | Yes | - | Smart light entity. For fan lights, use the light entity, not the fan entity. |
| `confirm_switch` | Yes | - | HA switch entity mapped to Shelly confirm virtual boolean. |
| `confirm_timeout_seconds` | No | `5` | HA wait for expected light state. |
| `responsiveness_entity` | No | empty | Optional health/status entity. If unresponsive, HA will not confirm. |

### Momentary button support

Momentary button support is currently limited to the Shelly script (`EVENTTYPE = "single_push"`). The HA blueprint uses binary sensor `off -> on` and `on -> off` state transitions. If momentary button/event-based HA control is needed, implement a corresponding HA event-based trigger path before using this blueprint for that case.

## Timeout relationship

Shelly fallback timeout must be greater than the total HA handling budget:

```text
TIMEOUT_MS > (confirm_timeout_seconds * 1000) + HA_execution_margin_ms
```

`HA_execution_margin_ms` must cover:

- HA automation trigger latency
- HA action/service-call execution time
- smart light/integration state update delay
- confirm command delivery to Shelly
- network jitter/retries

**Conservative initial test configuration:**

- `confirm_timeout_seconds = 5`
- `TIMEOUT_MS = 8000`

Tune per device based on measured responsiveness. For slow cloud lights, increase both values while preserving margin. Do not set Shelly timeout equal to or below the HA confirm timeout.

## Stale confirmation limitation

The Shelly script uses a generation counter to prevent stale fallback timer callbacks from acting on newer switch interactions. However, the virtual boolean protocol cannot distinguish a delayed HA acknowledgment from a previous interaction. The script clears the confirm boolean at input start and cycle completion to reduce impact, but the boolean protocol remains simple/best-effort by design. Do not add HA fixture recovery or automatic power restoration to compensate for this limitation.

## Installation steps

1. **Shelly setup**
   - Put the Shelly input in detached mode.
   - Create/confirm virtual boolean `boolean:200` ("Confirm") or your chosen ID.
   - Install `Shelly-detached-fallback.js` in Shelly Scripts.
   - Set `CONFIG` values for the device.
   - Enable automatic script startup on boot.
   - Save and start the script.

2. **Home Assistant blueprint**
   - Copy `Shelly-detached-switch.yaml` to `/homeassistant/blueprints/automation/Seroph386/Shelly-detached-switch.yaml`.
   - For the Game Room pilot, use a temporary HA-only blueprint filename to avoid upgrading Master Bedroom through the shared canonical reference (see deployment plan).

3. **Create or update automation from blueprint**
   - Select `switch_input`.
   - Select `light_target`.
   - Select `confirm_switch`.
   - Set `confirm_timeout_seconds` (default `5`).
   - Optionally set `responsiveness_entity` (recommended for Govee status sensors).

4. **Validation**
   - Test normal ON/OFF with responsive light.
   - Test unresponsive smart fixture behavior.
   - Test HA unavailable/dumb-switch behavior.
   - Run the expanded failure-mode matrix below.

## Failure-mode test matrix

Perform tests during a maintenance window; relay fallback may briefly cut fixture power.

| Test | Setup | Expected result | Pass/Fail |
|---|---|---|---|
| Normal toggle | Smart light responsive; HA available | HA sends explicit on/off command, observes expected state, rechecks responsiveness, sends confirm; Shelly does not cut relay power. | |
| Already expected state | Light already in opposite-of-initial expected state while responsive | HA confirms only after responsiveness checks pass; no fallback. | |
| Unresponsive light entity | `light_target` unavailable/unknown | HA does not confirm; Shelly cuts relay OFF after timeout; next press restores relay power. | |
| Optional responsiveness entity bad | `responsiveness_entity` Missing/Unknown/unavailable | HA does not confirm, including when light already appears correct; Shelly fallback may act based on relay state. | |
| Slow light response | Light responds after HA confirm timeout | If no confirm before Shelly timeout, fallback occurs. Tune both timeouts with margin; do not make Shelly timeout <= HA confirm timeout. | |
| HA unavailable | HA unavailable/disconnected for the device path | Shelly alternates relay power on physical presses like a dumb switch. | |
| HA restart | Restart HA during/around switch interactions | No HA confirm during outage unless HA recovers in time; Shelly local behavior remains relay-state based. After restart, validate automation/entity availability before concluding. | |
| Shelly reconnection | Temporarily disconnect/reconnect Shelly from network | Shelly script continues local relay-state fallback behavior; HA control resumes only when entities become responsive. | |
| Instantaneous light state change | Light updates state before HA wait begins | `wait_template` observes current state and confirms without missing the change. | |
| Shelly reboot with automatic script startup | Reboot Shelly device | Script starts automatically; detached fallback behavior is restored after boot. | |
| External light control | Change light via app/HA UI/another automation between switch flips | Next switch flip uses current light state as `initial_state` and toggles to opposite expected state; confirm only on observed success. | |
| Rapid switch flips during HA outage | Flip switch repeatedly while HA unavailable | Rapid interactions may be coalesced because each new interaction cancels and restarts the pending fallback timer. Relay OFF occurs after the timeout from the latest interaction when no HA confirmation is received. | |
| Delayed/stale confirm | Confirm arrives late from prior interaction/window | Generation/timer guard prevents stale callback action; boolean protocol limitation is documented and simple protocol retained. | |

## Pilot acceptance

- Game Room pilot acceptance status, evidence, and remaining test procedures: [PILOT-ACCEPTANCE.md](./PILOT-ACCEPTANCE.md).

## Notes

- Do not add automatic power restoration or fixture recovery in HA.
- Do not use direction-aware relay fallback.
- For Govee devices, an optional status sensor can be used as `responsiveness_entity` when the light entity alone is not a reliable health signal.
- After changing YAML blueprints/automations, reload automations with approval. Reload stops currently running automation actions.
- GitHub `devl` branch under `shelly-mini-automation/` is the source of truth for these canonical files.
