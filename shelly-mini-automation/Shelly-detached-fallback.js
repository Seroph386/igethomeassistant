// Shelly 1 Mini Gen4 - Detached input with HA confirm + local relay fallback
//
// Relay-state based behavior (intentional):
//   - Relay OFF on input: turn relay ON immediately.
//   - Relay ON  on input: clear confirm, start a single fallback timer.
//       - HA confirms before timeout: keep relay ON.
//       - No confirm before timeout: turn relay OFF.
//
// Scenarios preserved:
//   1) Normal: HA handles smart light and confirms; fixture power stays ON.
//   2) Unresponsive smart fixture: no HA confirm; Shelly turns relay OFF after
//      timeout; next physical input restores power for fixture reboot.
//   3) HA unavailable: no confirms arrive; relay alternates OFF/ON like a dumb
//      switch.
//
// This script intentionally does NOT use wall-switch position, requested smart
// light direction, automatic power restoration, or fixture recovery.
//
// Components:
//   input:0     - detached wall switch / button input
//   switch:0    - relay controlling fixture power
//   boolean:200 - virtual confirm boolean; HA turns ON after observed success
//
// Timeout relationship:
//   TIMEOUT_MS must be greater than HA total handling budget:
//     (confirm_timeout_seconds * 1000)
//     + HA trigger latency
//     + HA service-call execution time
//     + smart-light state update delay
//     + confirm command/network latency
//
// Conservative initial test configuration:
//   HA confirm_timeout_seconds = 5
//   TIMEOUT_MS = 8000
// Tune per device based on measured responsiveness while preserving margin.

let CONFIG = {
  SW_INPUT: 0,
  SW_OUTPUT: 0,
  CONFIRMED_ID: 200,
  TIMEOUT_MS: 8000,
  // "toggle" for toggle/rocker wall switch; "single_push" for momentary button.
  EVENTTYPE: "toggle"
};

let confirmed = Virtual.getHandle("boolean:" + CONFIG.CONFIRMED_ID);

// Single pending fallback cycle. Generation prevents stale timer callbacks from
// acting on newer switch interactions.
let pending = {
  active: false,
  generation: 0,
  timerId: null
};

function log(msg) {
  print("shelly-detached-fallback: " + msg);
}

function isConfirmed() {
  try {
    return confirmed.getValue() === true;
  } catch (e) {
    log("confirm read failed: " + JSON.stringify(e));
    return false;
  }
}

function setConfirmed(value) {
  try {
    confirmed.setValue(value === true);
  } catch (e) {
    log("confirm write failed: " + JSON.stringify(e));
  }
}

function relayIsOn() {
  let status = Shelly.getComponentStatus("switch:" + CONFIG.SW_OUTPUT);
  return !!(status && status.output);
}

function setRelay(on) {
  Shelly.call("Switch.Set", { id: CONFIG.SW_OUTPUT, on: !!on }, function (result, err) {
    if (err) {
      log("Switch.Set failed: " + JSON.stringify(err));
    }
  });
}

function clearPendingTimer() {
  if (pending.timerId !== null) {
    try {
      Timer.clear(pending.timerId);
    } catch (e) {
      // Ignore clear errors; generation guard still prevents stale action.
    }
  }
  pending.timerId = null;
}

function finishCycle(gen) {
  if (pending.active && pending.generation === gen) {
    pending.active = false;
    pending.timerId = null;
  }
  // Clear confirm after cycle completion. This reduces stale-confirm impact,
  // but cannot distinguish a delayed HA acknowledgment from a previous
  // interaction because the virtual boolean has no interaction identity.
  setConfirmed(false);
}

function startFallbackTimer(gen) {
  pending.active = true;
  pending.timerId = Timer.set(CONFIG.TIMEOUT_MS, false, function () {
    // Stale callback guard: ignore if a newer input cycle exists.
    if (!pending.active || pending.generation !== gen) {
      log("stale timer ignored gen=" + gen + " current=" + pending.generation);
      return;
    }

    if (!isConfirmed()) {
      log("no HA confirm before timeout; relay OFF fallback gen=" + gen);
      setRelay(false);
    } else {
      log("HA confirm received; keeping relay ON gen=" + gen);
    }

    finishCycle(gen);
  });
}

function handleInputEvent(ev) {
  if (!ev || ev.component !== "input:" + CONFIG.SW_INPUT) {
    return;
  }
  if (!ev.info || ev.info.event !== CONFIG.EVENTTYPE) {
    return;
  }

  // New physical interaction supersedes any previous pending fallback cycle.
  pending.generation += 1;
  let gen = pending.generation;
  clearPendingTimer();
  pending.active = false;

  // Clear stale confirm before evaluating this interaction.
  setConfirmed(false);

  let isOn = relayIsOn();
  log("input event=" + ev.info.event + " relayOn=" + isOn + " gen=" + gen);

  if (!isOn) {
    // Relay is OFF: restore power immediately. HA may also control the smart
    // light and send confirm; no fallback timer is active in this branch.
    setRelay(true);
    finishCycle(gen);
    return;
  }

  // Relay is ON: allow HA time to control smart light and confirm.
  // No confirm => local relay fallback OFF for unresponsive fixture/HA outage.
  startFallbackTimer(gen);
}

Shelly.addEventHandler(handleInputEvent);
log("loaded; timeout_ms=" + CONFIG.TIMEOUT_MS + " event=" + CONFIG.EVENTTYPE);
