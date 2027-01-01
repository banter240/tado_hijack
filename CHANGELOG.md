## [5.15.0-dev.12](https://github.com/banter240/tado_hijack/compare/v5.15.0-dev.11...v5.15.0-dev.12) (2027-01-01)

### 🐛 Bug Fixes

* fix(schedule): keep AUTO without a temperature and COOL/HEAT modes

  AUTO runs without a target temperature on a classic AC zone as well, and
  every reported AC mode belongs on the canonical block so a write sends it
  back. Keeping the mode for DRY and FAN only dropped it from COOL and HEAT
  blocks, which turned a round trip into a plain ON block.

  The AC mode list now lives in one const tuple; the capability helper and
  the schedule helpers derive from it. ON blocks with AUTO, DRY or FAN need
  no temperature, COOL and HEAT still do, and a block given only a mode is
  an ON block.

## [5.15.0-dev.11](https://github.com/banter240/tado_hijack/compare/v5.15.0-dev.10...v5.15.0-dev.11) (2027-01-01)

### 🐛 Bug Fixes

* fix(schedule): keep AC DRY and FAN blocks without a temperature

  Classic AC timetables and Hops room schedules contain ON blocks in DRY or
  FAN mode that carry no target temperature. Parsing skipped them, so the
  saved plan lost those blocks on every fetch.

  Canonical blocks carry a mode key only for DRY and FAN (ON); it round-trips
  through blocks_as_service and parse_blocks. The classic and X payload
  builders emit the mode in the API setting, and the schedule helper path
  keeps data.mode.

  AC modes and their temperature rule live in one const pair shared with the
  overlay validator. Parsing accepts what the API reports; the zone gate sits
  at the write boundary (ensure_zone_can_run_modes), so classic non-AC zones
  are refused while Tado X rooms and AC zones pass.

  PlanSpan carries the mode, so plan_span_mode reports DRY/FAN instead of
  HEATING and _setting_key sees a DRY to FAN transition.
* fix(windows): drop a room's offline resume when its local pause starts

  A window reopen drops the queued linked resume, but OfflineFallback kept
  its own pending schedule resume for that room. If the cloud or quota fails
  while the window is open, recovery replays that resume into the open
  window.

  discard_resume forgets the pending schedule resume and clears the room
  from the dirty set when it still follows the schedule. A pending manual
  overlay is promoted to the dirty manual state instead, so a flush racing
  its queued failure cannot lose it. async_flush skips zones that stopped
  being dirty before the batch reached them and reads mode and setpoint
  live, and async_paint_cached_block returns the episode guard result so a
  stale paint does not mark the zone dirty.

  In-flight requests and startup ordering are left unchanged.

## [5.15.0-dev.10](https://github.com/banter240/tado_hijack/compare/v5.15.0-dev.9...v5.15.0-dev.10) (2026-12-31)

### 🐛 Bug Fixes

* fix(tadox): detect open windows from a future expiry on X rooms

  The hops rooms poll reports openWindow with activated=false while a
  detection is still projected to end in the future (projectedExpiry ISO
  stamp, expiryInSeconds Unix epoch). open_window_detected only read
  activated, so binary_sensor.cloud_open_window stayed off for the whole
  detection. Treat a future expiry as open as well.

  The raw openWindow debug line now prints the derived flag (open: ...)
  instead of the activated field, so one line shows the sensor outcome.

  Fixes #232
* fix(tadox): keep a single room's timer at the boost temperature

  When the only active heating room is set to the boost temperature with a
  TIMER termination, the executor inferred quickActions/boost, which carries
  neither the room ID nor the requested duration. Keep that command on
  manualControl; explicit house boosts and multi-room folding are unchanged.
* fix(windows): cancel a delayed linked resume when the window reopens

  A close hands its resume to LinkedResume after the batch flush. Reopening
  the window before that delayed resume fires turned the room off again while
  the old hold could still queue a RESUME_SCHEDULE.

  Drop the zone's linked-resume hold when the local off runs. A hold carries
  a token: the drop revokes it so a resume already queued for it is skipped by
  the api manager instead of landing after the off, a dispatched timer
  callback only finishes the hold that armed it, and the optimistic schedule
  preview shown by the hold is cleared while it was never sent. The token is
  not persisted with held commands, so a resume restored after a restart is
  not mistaken for a revoked one.

  Work is tied to its snapshot and epoch: a batch flush that finishes after
  the window reopened neither records the resume against the new episode nor
  retries on it, a superseded local restore stops between thermostat calls and
  skips the recovery capture, and a cached-block paint stops writing once the
  window reopened.
* fix(windows): capture schedule while an arrival resume is still pending

  The cloud may still report the room's old manual overlay after a resume
  was queued or handed to the linked-resume hold. A window opening in that
  gap captured that stale reading as its pre-state, so the close restored
  the manual setpoint and never queued a resume (#252).

## [5.15.0-dev.9](https://github.com/banter240/tado_hijack/compare/v5.15.0-dev.8...v5.15.0-dev.9) (2026-12-28)

### 🐛 Bug Fixes

* fix(ac): show requested mode while power is pending

  A power-changing overlay for a metered Classic AC zone now shows the
  requested HVAC mode as soon as it is queued, instead of waiting for the
  meter to catch up. The attributes report power_command_confirmation
  pending with the requested target while observed_power stays on the
  measured state. A pending start shows idle until the unit is observed
  on. A rejected, timed-out or finished write falls back to the meter.

  The api manager exposes the latest pending command, including writes held
  while Tado is offline, and refreshes listener state on queuing and
  finishing overlays that set a monitored zone's power. Power is resolved
  through the shared overlay power helper, so temperature-only overlays
  still count as a power request.

## [5.15.0-dev.8](https://github.com/banter240/tado_hijack/compare/v5.15.0-dev.7...v5.15.0-dev.8) (2026-12-27)

### ✨ New Features

* feat(ac): observe Classic AC power with a local meter

  Adds opt-in power feedback per Classic air-conditioning zone. A Home
  Assistant power sensor with hysteresis thresholds and a settling period
  updates the climate's physical on/off state, including changes made with
  the original remote. The mode, target temperature and fan settings keep
  coming from Tado, and the feature never sends a power command of its own.

  After Tado accepts a power-changing overlay, only a meter report newer
  than that acceptance confirms it. A failed request and an unconfirmed
  transition stay visible as api_error and unconfirmed. A command for a
  metered direction starts no confirmation unless the opposite one is in
  flight.

  The sensor select, thresholds and confirmation timeout are config
  entities on Classic AC zones. Power sensors only qualify with a supported
  power unit, and the select republishes when sensors appear or disappear.

### 🐛 Bug Fixes

* fix(ac): apply swing fields only where the mode declares them

  Classic AC overlays carried swing fields the selected mode does not
  declare. tadoasync's Capabilities mode models have no single-toggle
  swing field, so from_dict dropped that list. The coordinator then sent a
  hardcoded swing OFF into modes without swing, and the settings path sent
  axis swing fields for modes without caps, and tado rejected the whole
  overlay with setting.notSupported.

  Capabilities now keep each mode's swing list on fetch and across the
  stored cache. Records written before this change are dropped once on
  restore so a zone refetches instead of running with an ambiguous swing.
  The swing fields are one shared builder for the overlay, the AC setting
  path, and the FAN-only path: axes win where a mode declares them,
  single-toggle swing is sent only where it is declared, and a mode with no
  swing capability sends none.

  A vertical swing selection drives the single-toggle field on models that
  only expose it, in the settings path, the climate entity and the select.
  Swing mode and swing options read the capabilities of the mode running
  on the zone instead of every mode at once. Single-toggle swing has its
  own optimistic key so a selection is visible until the poll confirms it.

  A capabilities fetch that fails on a transient error is retried after a
  cooldown instead of caching the failure for good.

## [5.15.0-dev.8](https://github.com/banter240/tado_hijack/compare/v5.15.0-dev.7...v5.15.0-dev.8) (2026-12-27)

### 🐛 Bug Fixes

* fix(ac): apply swing fields only where the mode declares them

  Classic AC overlays carried swing fields the selected mode does not
  declare. tadoasync's Capabilities mode models have no single-toggle
  swing field, so from_dict dropped that list. The coordinator then sent a
  hardcoded swing OFF into modes without swing, and the settings path sent
  axis swing fields for modes without caps, and tado rejected the whole
  overlay with setting.notSupported.

  Capabilities now keep each mode's swing list on fetch and across the
  stored cache. Records written before this change are dropped once on
  restore so a zone refetches instead of running with an ambiguous swing.
  The swing fields are one shared builder for the overlay, the AC setting
  path, and the FAN-only path: axes win where a mode declares them,
  single-toggle swing is sent only where it is declared, and a mode with no
  swing capability sends none.

  A vertical swing selection drives the single-toggle field on models that
  only expose it, in the settings path, the climate entity and the select.
  Swing mode and swing options read the capabilities of the mode running
  on the zone instead of every mode at once. Single-toggle swing has its
  own optimistic key so a selection is visible until the poll confirms it.

  A capabilities fetch that fails on a transient error is retried after a
  cooldown instead of caching the failure for good.

  Refs #244

## [5.15.0-dev.7](https://github.com/banter240/tado_hijack/compare/v5.15.0-dev.6...v5.15.0-dev.7) (2026-12-27)

### 🐛 Bug Fixes

* fix(coordinator): import generation handlers at module load

  The Tado X mapper was pulled in lazily inside the coordinator constructor,
  which runs on the event loop. Its `from pydantic import ValidationError`
  goes through pydantic's module __getattr__, and that first access imports
  pydantic_core - Home Assistant's loop protector reports the import_module
  call as blocking on every restart.

  The mapper, its v3 twin, the action providers and the Hops API client
  have no runtime dependency on the coordinator, so they move to module
  level and resolve during component import in the executor.

  Fixes #243

## [5.15.0-dev.6](https://github.com/banter240/tado_hijack/compare/v5.15.0-dev.5...v5.15.0-dev.6) (2026-12-23)

### ✨ New Features

* feat(logging): log the raw openWindow field on the Tado X room poll

  The Classic path logs the raw openWindowDetected/openWindow pair in
  TadoHijackClient.get_zone_states() so #242 reporters can tell whether
  the cloud sets the flag without Auto-Assist. Tado X had no equivalent,

## [5.15.0-dev.5](https://github.com/banter240/tado_hijack/compare/v5.15.0-dev.4...v5.15.0-dev.5) (2026-12-22)

### ✨ New Features

* feat(freshness): confirm cloud room modes only when they can speak for the room

  A local thermostat change (HomeKit/Matter) could leave a cached cloud
  Schedule/Manual state standing as the zone_mode sensor value and as the
  proxy's "on plan" verdict, even though the device had moved on or gone
  offline. Adapted from PR #237 by @weltenseglr, reworked to house
  conventions.

  The room mode is confirmed per zone in TadoDataManager: per-zone fetch
  timestamps plus a revision counter. invalidate_zone_mode() clears the
  confirmation and is called from four places:

  - availability_tracker: local mode/setpoint changes (a projection over
    old/new state, so pure temperature readings never invalidate);
    device remaps retire both the old and the new room; transitions
    through unavailable also drop it (a reconnect needs a fresh poll)
  - api_manager: overlay/resume/quick-action/open-window/schedule/
    timetable commands, on queue AND finish so a poll between the two
    cannot confirm what the command is about to replace. The command
    object's zone_id is used, not a parse of the queue key; home-level
    commands and device-setting writes (offset, child lock, early start,
    identify) never invalidate (_ZONE_MODE_COMMANDS whitelist next to
    _READ_COMMANDS)
  - data_manager._fetch_zones: snapshots revisions and pending keys
    around the await, so a fetch racing an invalidation or a command
    loses and cannot smuggle an outdated mode back in as confirmed

  zone_utils.cloud_zone_data_is_live() is the single gate combining
  fetch freshness, poll success, room connection (Classic link.state vs
  Tado X connection_state) and, in linked setups, setpoint agreement
  between the cloud target and every linked local climate. zone_mode
  reports unknown instead of a stale mode; the proxy's schedule and
  hvac_action verdicts use the same gate. The staleness formula lives
  once in zone_states_max_age_s(); the zone_mode sensor derives its
  new cloud_data_fetched_at / cloud_data_connected /
  cloud_data_max_age_seconds attributes from it.

  HomeKit and Matter never say whether the same target was set manually
  or by the schedule, so a manual change to exactly the scheduled
  setpoint still reads as schedule - matching targets alone cannot
  prove which mode is active.

  21 tests pin the gate, the invalidation triggers, both fetch races,
  the initial-scan bootstrap, full-cloud exemption and the sensor
  behaviour.
* feat(services): expose Classic device-override defaults

  Physical device and HomeKit changes on Tado Classic follow a
  room-level default termination the Tado app hides. Three services
  expose it: set_device_override_default (manual, next_block, timer
  with a positive duration_seconds), get_device_override_default
  (response service, in-memory cache unless refresh: true spends one
  read per room), and the earlier manual-only set_default_manual_
  duration as a compat alias. Adapted from PR #237 by @weltenseglr,
  reworked to house conventions.

  TadoHijackClient gains set_zone_default_overlay, a PUT of
  terminationCondition to the v2 defaultOverlay surface - the missing
  write half of the existing read.

  The service vocabulary (manual / next_block / timer) and the API
  termination types translate through DEVICE_OVERRIDE_MODES /
  DEVICE_OVERRIDE_MODE_BY_TERMINATION in const.py; TADO_MODE and
  NEXT_TIME_BLOCK both read back as next_block.

  The coordinator holds the cache with a per-zone asyncio.Lock, so a
  legacy room-default read cannot interleave with a service write and
  competing writes queue in order. Writes discard the cache first - a
  timed-out request may still land on the server, so a stale cached
  value must not survive the failure - then store the accepted
  condition without a readback. Reads validate the TIMER shape and
  raise instead of guessing a duration.

  Services validate the whole selection before the first cloud call:
  unresolvable entities, a spanned Tado X home (defaultOverlay is
  v2-only) and bad vocabulary abort with zero writes issued. Duplicate
  entity_ids resolving to one room deduplicate to one write.

  19 tests: gateway payload, vocabulary mapping, validation gates,
  cache lifecycle, serialization, dedup. Translations en/de/cs;
  services.yaml; README documents the actions including the quota
  cost and the readback limitation.

### 🐛 Bug Fixes

* fix(schedule): keep the virtual hot-water zone out of classic fetches

  Classic homes logged "404 zone (9001) ... not found for
  /schedule/activeTimetable" on every poll. The cloud lists the Tado
  X-only virtual hot-water zone 9001 in classic homes too, where
  get_zone_type(None) defaults it to HEATING, so it slipped into the
  weekly plan rotation and the classic v2 endpoint rejected it.

  zone_supports_schedule() now rejects 9001 on classic, and the timetable
  path keys off one predicate, zone_has_classic_timetable(), shared by
  compatible_zone_ids() and both timetable refresh entry points.

  Debug logging in get_zone_states() records the raw openWindowDetected
  and openWindow pair so #242 reporters can capture whether the cloud flag
  arrives without Auto-Assist.

### 📚 Documentation

* docs(logging): document both debug logging switches and precedence

  The README only showed a logger: block in configuration.yaml, but the
  integration also sets the custom_components.tado_hijack and tadoasync
  loggers from its own Log Level option at setup. Document both switches
  and note that HA's logger overrides win: HA's HassLogger ignores
  setLevel() for loggers in its override table, so a logger: block or the
  Enable debug logging button keeps its level over the integration option.

## [5.15.0-dev.4](https://github.com/banter240/tado_hijack/compare/v5.15.0-dev.3...v5.15.0-dev.4) (2026-12-13)

### ✨ New Features

* feat(sensors): expose mountingState for Tado X devices (#236)

  The mounting_state diagnostic sensor existed for classic only. Tado X
  carries the same information in the roomsAndDevices metadata snapshot,
  but TadoXDevice did not parse it, so an X valve that lost or redid its
  calibration was invisible in Home Assistant (#236) — the reporter
  watched a head self-recalibrate (full motor travel, wrench icon) with
  normal battery, connection and Matter uptime throughout.

  TadoXDevice gains mounting_state (alias "mountingState"), a plain
  string on X (e.g. "CALIBRATED"), unlike classic's
  mountingStateWithError {value, timestamp} object. _get_mounting_state
  is now generation-aware — classic keeps reading
  mounting_state_with_error, X reads mounting_state — and the sensor
  registration opens to GEN_X. Zero extra API calls: the field rides the
  existing metadata snapshot; the 24 h sync cadence stays, and the docs
  now mention automating the existing metadata refresh button to catch
  short recalibrations (one call per press).

  Pydantic previously dropped the field silently, so older payloads
  simply leave the entity unsupported; no migration needed. Dummy-device
  duck typing yields None and stays unsupported as before.

  Reporter-documented caveat: non-CALIBRATED sample values are not yet
  captured by anyone — the reporter's head recalibrates unprompted and
  he could not observe a non-CALIBRATED value in HA before this change.
  The value is displayed raw either way; if the live API turns out to
  send an object instead of a string, TadoXDevice parsing rejects it and
  the entity reports unsupported rather than lying.

### 📚 Documentation

* docs(boost): tighten the isBoost comments and ignore the lumo workspace

  Pure wording on comments introduced with the boost write (#218):
  overlay_builder states the room_id discriminator rule in two lines
  above the branch it explains, the executor drops the redundant
  "issue #218" tag (the commit references it), services says what the
  fallback does instead of restating the flag semantics. No code
  change.

  .gitignore learns the .lumo AI workspace directory, next to the
  existing opencode.jsonc entry.

## [5.15.0-dev.3](https://github.com/banter240/tado_hijack/compare/v5.15.0-dev.2...v5.15.0-dev.3) (2026-12-13)

### ✨ New Features

* feat(tadox): optional native single-zone boost write (untested, hardware-gated)

  Opt-in behind the tado_hijack.set_mode service flag `boost: true`
  (Tado X heating rooms only; ignored gracefully elsewhere):

  - tadox_api: async_set_manual_control gains keyword-only `is_boost`;
    ON-power normal path keeps `isBoost: false` byte-identical, boost
    sends `isBoost: true`; OFF always sends `isBoost: false` (recorded
    shape, never a boost with power OFF)
  - overlay_builder/coordinator: thread `is_boost` into the merged
    overlay setting (`isBoost`) so the Tado X executor can act on it;
    the builder enforces the X-only room_id discriminator, so classic
    (v3) overlay bodies never carry the key
  - tadox executor: pass is_boost through to manualControl, skip the
    optimistic manual-overlay paint for boost writes (avoids a
    Manual->Boost flicker; read-back should show boostMode), and never
    fold isBoost zones into house-wide quickActions/boost — the quick
    action would silently replace the requested TIMER/MANUAL termination
  - services: `boost` service field (boolean selector); defaults the
    temperature to 30C (TEMP_MAX_HEATING_X) when unset, keeps an explicit
    temperature as a mixed overlay with an info log; debug log when the
    flag is set but not applicable
  - translations (en/de/cs), README set_mode docs, TADO_API.md 4.2
    (marks client-set isBoost as UNVERIFIED against the live API)
  - tests: payload shapes incl. key order, executor passthrough,
    quick-action exclusion, X-only builder gate, service gating

### 🐛 Bug Fixes

* fix(resume): make the linked-resume hold visible and loggable (#235)

  Two compounding causes made the per-zone "resume schedule" button look
  dead on a HomeKit-linked setup (nothing in the log, no API call):

  1. Broken log inheritance. get_redacted_logger pinned INFO on every
     child logger at import time, so logger.set_level on the integration
     domain never reached helpers.* — debug lines were structurally
     invisible. Only the domain root (and tadoasync) pins a level now;
     set_redacted_log_level additionally releases levels pinned by the
     previous code so upgraded installs recover inheritance.

  2. Silent linked-resume holds. The deliberate 120 s delay (design,
     #157) before the cloud resume was announced only at DEBUG, and a
     hold that expired before the resume was ever sent dropped without
     any trace — the zone stayed on its overlay indefinitely. The hold
     announcement is now INFO, and an expired-without-send drop warns
     with an actionable hint (press resume again / lower
     linked_resume_delay_s). Hold semantics themselves are unchanged.

  Six tests pin the visibility contract and the inheritance behaviour.

  Refs #235

## [5.15.0-dev.2](https://github.com/banter240/tado_hijack/compare/v5.15.0-dev.1...v5.15.0-dev.2) (2026-12-07)

### ✨ New Features

* feat(sensors): read boiler flow temperature from the Internet Bridge

  Classic homes normally report the measured boiler flow temperature in
  activityDataPoints.boilerFlowTemperature of the regular zone-states
  poll, but boilers on proprietary buses (Bosch EMS, eBUS) never deliver
  that field. Those homes sit without a flow reading even though the
  Tado app shows one.

  The app reads the value from the bridge-scoped API surface instead:
  GET /api/v2/homeByBridge/{serial}/boilerWiringInstallationState,
  authenticated with the authKey printed on the Internet Bridge rather
  than the OAuth token, so the call sits outside the cloud quota. New
  lib/bridge_wiring_api.py wraps it in the TadoXApi style: plain GET,
  10 s timeout, defensive parse into a frozen BridgeWiringState, with
  credential rejections (401/403/404) mapped to TadoCredentialError and
  everything transient to TadoCommunicationError.

  Opt-in via feature_bridge_flow_temp (default off) plus bridge_auth_key
  in the options flow; the serial resolves from regular device metadata
  and is never typed. The poll rides the classic slow track with a five
  minute floor and zero quota cost, latches off after one credential
  warning, and keeps the last state on transient errors - the same
  semantics as the Tado X flow-temp fetch. Classic only; Tado X never
  schedules it.

  _find_boiler_flow_temp falls back to the wiring state (zone poll wins
  when present) and two diagnostics arrive with the first state:
  boiler_therm_interface (OPENTHERM/UBA_BUS, unknown values warn once)
  and boiler_wiring_connected. The authKey is redacted at every layer -
  URL and JSON log patterns, hard-redact keys, the HA config redaction
  list - and a poison regression test walks the full diagnostics
  pipeline in both casings. Translations en/de/cs; README, FEATURES,
  TADO_API updated.

## [5.15.0-dev.1](https://github.com/banter240/tado_hijack/compare/v5.14.1-dev.2...v5.15.0-dev.1) (2026-12-06)

### ✨ New Features

* feat(window): rescue classic openWindowDetected with auto-clear timeout

  Adapted from PR #230 (https://github.com/banter240/tado_hijack/pull/230),
  reworked to house conventions.

  Without Auto-Assist, classic homes report openWindowDetected: true with

### 🐛 Bug Fixes

* fix(window): keep restored pre-state until a fresh cloud poll (#229)

  A quick close -> re-open -> close sequence after a local-only restore
  could capture the integration's own window-off as the new pre-state:
  the restore cleared the optimistic state and popped the snapshot, so the
  re-open fell back to a stale cloud poll that still showed the zone OFF
  (from our own window off). Every later close then 'restored' the zone to
  OFF indefinitely.

  - _async_finish_local/_async_resume (local, no cloud resume): mark the
    snapshot restored=True instead of popping it
  - _async_ensure_off: reuse a restored snapshot on re-open instead of
    capturing fresh (and possibly stale) state
  - _capture_pre_state_guarded: never accept our own window-off as a
    pre-state while an episode is active
  - note_fresh_cloud_data (after each successful full fetch): drop
    restored snapshots once the cloud mirrors reality again
  - restored flag round-trips through persistence (HA restart mid-flap)

## [5.14.1-dev.2](https://github.com/banter240/tado_hijack/compare/v5.14.1-dev.1...v5.14.1-dev.2) (2026-12-05)

### 🐛 Bug Fixes

* fix(quota): back off on transient fetch errors and honor zero window when throttled

  API calls could spike and exhaust the daily quota overnight (#226):

  1. Transient fetch errors (TimeoutError, TadoError, aiohttp ClientError)
     returned cached data without adjusting update_interval, so a fast
     interval from before the error kept firing until HA was restarted.
     Failed fetches now escalate an exponential backoff (300 s doubling,
     capped at 40 min); a successful fetch resets it.

  2. The throttled priority in _calculate_auto_quota_interval locked the
     interval to THROTTLE_RECOVERY_INTERVAL_S (900 s), bypassing an active
     0-polling window. An active zero window now wins over throttling and
     sleeps to the window end.

  Consolidations:
  - _active_zero_window_conf/_zero_window_sleep_seconds are the shared
    predicate for the zero window (fetch skip, economy handler, throttle
    path)
  - async_update_interval_local delegates to _adjust_interval_for_auto_quota
    so proxy jitter applies at every call site

  Adds tests/test_polling_intervals.py covering the backoff escalation,
  cap and reset, the throttled-vs-zero-window priority, and the predicate.

## [5.14.1-dev.1](https://github.com/banter240/tado_hijack/compare/v5.14.0...v5.14.1-dev.1) (2026-12-03)

### 🐛 Bug Fixes

* fix(tadox): create flow-temp entities while maxFlowTemperature is null

  The settings endpoint answers `"maxFlowTemperature": null` until a
  maximum has been set once, but the model required a float, so the fetch
  failed validation, was swallowed as transient at DEBUG and the number /
  auto-adaptation entities never appeared (#225).

  - `TadoXFlowTempSettings.max_flow_temperature` accepts `None`; the
    number entity then reports unknown instead of hiding
  - `_optional_float` is the SSOT None-safe read for the number value and
    the auto-adapted flow sensor
  - a ValidationError at the flow-temp fetch now logs a warning (like the
    hot-water fetch) instead of sinking the feature silently
  - non-numeric values still fail validation loudly

  Fixes #225

## [5.14.0](https://github.com/banter240/tado_hijack/compare/v5.13.0...v5.14.0) (2026-12-02)

### ✨ New Features

* feat(binary_sensor): expose open-window detection on both generations

  The Tado X zone generator ignored the heating/AC include filter that
  classic honors, so device discovery considered every room regardless
  of the requested zone types. Both generators now apply the same
  include set.
* feat(sensor): expose boiler flow, adapted flow temp and mounting state

  Two new flow-temperature sensors plus the device mounting state:

  - `boiler_flow_temperature` (classic): OpenTherm-connected classic
    boilers report the measured flow temperature in
    `activityDataPoints.boilerFlowTemperature` inside the regular
    zoneStates poll, but tadoasync's ActivityDataPoints drops the
    field. `TadoHijackClient.get_zone_states` rescues it onto the zone
    state and the sensor surfaces the first zone that reports it —
    no extra API call. On Tado X the field never appears, so the
    sensor is not created there.
  - `current_flow_temperature` (Tado X): the auto-adapted flow
    temperature from `autoAdaptation.maxFlowTemperature` in the same
    optimization-settings poll — the value the Tado app shows while
    auto adaptation lowers the configured maximum. Stays unknown while
    adaptation is off (the effective value then equals the configured
    maximum).
  - `mounting_state` (classic): diagnostic device sensor carrying the
    raw `mountingStateWithError` string. A valve that slipped off the
    stem still reports normal battery and connection, so this is the
    only field that surfaces it.

  The generic device-scope sensor class supports these device entities;
  translations updated (en/de/cs).
* feat(sensor): expose override timing, zone temperature and overlay attributes

  The api_manager carried a private `_get_command_key` that
  reconstructed the debounce key of an already-queued command from its
  fields, and the queue accepted bare commands while the action queue
  tracked keys separately. The queue now carries (key, command) tuples
  and `_pending_commands` holds the in-flight commands themselves, so
  the reconstruction helper and the schedule/timetable key lookups it
  needed could go entirely.

  Overlay merging in the command merger keeps the first rollback
  context per zone (a merged later write must not discard the original
  pre-write state) and merges overlays as shallow dict unions with the
  nested setting merged on top.

  A zone write in flight protects `manual_control_termination` on
  Tado X, where the overlay timer lives, in addition to the classic
  `overlay`/`overlay_active`/`setting` fields, so the poll merge cannot
  wipe the optimistic Tado X timer before the server confirms (#196).

  `state_patcher.override_timing_attributes` exposes the termination
  kind, expiry, and remaining seconds of an active override for both
  generations, dispatched by model shape (Classic nests it under
  overlay with `type_skill_based_app`, Tado X keeps it on
  `manual_control_termination` with `remainingTimeInSeconds`).

### 🐛 Bug Fixes

* fix(climate): cap Tado X setpoints at 30C and respect the advertised step

  The advertised target temperature step was ignored: setpoints were
  rounded to whole degrees even though Tado X advertises `0.5` on some
  homes, so a 21.5 °C target sent to the cloud became 22 °C (#217).
  Writes now round to the nearest multiple of the advertised step, with
  a 1.0 fallback when no step is reported.

  Tado X caps heating setpoints at 30 °C instead of the classic 25 °C
  TRV hardware limit, so the climate's max no longer clips X targets.
  A boost overlay bypasses the cap and uses the entity maximum.

  The heating-power read moved to the shared `parse_heating_power_pct`
  helper and the hvac mode list is per-instance like the rest of the
  integration.
* fix(hot-water): treat any BOOST programmer state as an active boost

  The tado X mobile app writes `BOOST` to the hot water programmer state
  while its boost runs, while integration-initiated boosts read back
  `BOOST_ON`. The exact match on `BOOST_ON` left app-initiated boosts
  mapped to operation mode `off`. Parse by prefix instead (`BOOST*`,
  except the forced-off `BOOST_OFF`), so both clients map to heat and
  future boost renames stay covered.

  Redundancy checks also no longer suppress an overlay write that
  carries a timer: a matching setpoint with a fresh countdown still
  needs the write, so only a double `MANUAL` with the same power and
  setpoint is dropped.

  Fixes #201
* fix(link): match devices by cloud serials and drop deprecated DeviceInfo writes

  Device linking matched the HomeKit/Matter serial against the cloud
  serial with an exact equality. Old RU units (fritzzetiks' ST01, issue
  #210) report a 22-character factory serial to the cloud while
  `shortSerialNo` and HomeKit carry the 12-character tail, so no device
  ever matched: battery, connection, child lock, and mounting state all
  fell through.

  `update_serial_aliases` builds a map from each long cloud serial to
  its `shortSerialNo` after every metadata sync, merged across config
  entries so each entry's coordinator only contributes its own serials;
  `_serial_candidates` matches the needle itself plus its alias.
  `serial_equals` guards against empty needles. The v3 mapper keys
  `devices_meta` by the full `serial_no` like the Tado X side, so both
  lookup styles agree.

  Zone-scoped entities resolve their parent `via_device_id` through the
  shared `get_zone_device_link` helper instead of querying the registry
  inline. Mypy-wise the common entity class declares the `_attr_*` and
  zone/serial attributes it sets in `__init__` so subclass narrowing
  holds under the 2026.11 stubs.

  Fixes #210
* fix(polling): log restored plan cache and warn on unknown enum values

  Unrecognized enum strings degraded silently to defaults: an unknown hot
  water programmer state read as off, an unknown presence fell back to
  home, an unknown connection state to disconnected. API drift like the
  #201 BOOST rename therefore stayed invisible until a user noticed wrong
  entity states.

  `warn_unknown_enum` in logging_utils warns once per field/value pair
  per process: the first unknown value is loud, repeats stay quiet. The
  Tado X mapper audits zone states (connection, termination type, setting
  power), devices (connection), presence, and the hot water programmer
  state; the classic mapper audits presence. Both audit at the parse
  boundary, so each generation only checks the vocabulary it actually
  receives.

  Validation failures on the hot water fetch surface as a warning instead
  of hiding among transient network errors.
* fix(proxy): show HVAC action on clones and harden local sensor proxies

  A Tado X Wireless Temperature Sensor reports no hvac action over
  Matter, so the reverse-linked climate clone never showed heating or
  idle (#207). When the source reports no action, the clone now reads it
  from the zone poll: power off is off, heating power above 0 is
  heating, 0 is idle. A valid source action still wins, so HomeKit and
  Matter devices that report one are unchanged. The fallback only
  applies while the room states are live: older than two zone polls, at
  least five minutes and at most four hours. A failed poll keeps the old
  states but stops the clock, so a cloud outage or throttle pause shows
  no action instead of holding the last one. An unknown source and
  air-conditioning zones show no action.

  Local sensor proxies got two hardening fixes: disabling proxy mode now
  removes the leftover proxy copies from the entity registry instead of
  leaving stale entities behind, and proxied date/timestamp states are
  parsed instead of passed through raw, so temperature sensors copied
  from a Matter source report their actual value instead of an unparsed
  ISO string.

  The data manager records when room states last arrived and the
  coordinator exposes `zone_states_age()` for the liveness gate. Heating
  power and zone settings are read through the shared parser helpers
  (`parse_heating_power_pct`, `zone_setting_power_temp`, `zone_state`).
* fix(quota): detect resets from real headers and learn the drifting window

  Reset detection compared the simulated limit/remaining fed by the
  experimental "Simulated Daily Limit" option, so changing that setting
  counted as a reset at a random hour and the pattern-break trim wiped the
  history (#203). Detection now reads the real quota headers through
  header_limit/header_remaining; the simulation only shapes the polling
  budget.

  Detection stamped the wall clock of the detection poll, not the moment
  the quota actually reset. The tracker now learns from the intersection
  of each day's honest observation window — from the last header read
  that still saw the old quota through the detection — as minutes of the
  daily cycle. The learned time is the midpoint of the intersected arc
  (provably minimax: the true reset lies in every window), rounded to
  :00/:30, which also keeps learning possible when the reset straddles an
  hour boundary and wraps across midnight. A gradual drift sheds the
  stale oldest entries once the all-history intersection empties instead
  of freezing on the default. The coordinator stamps the observation only
  on a real fetch (a local sync may still read the previous response) and
  persists last_observed with the quota counters.

  Fixes #203
* fix(tadox): honor manual-control rules, boost display and flow-temp writes

  Three issues hit the same Tado X surface: a manual control write could
  be rejected by the cloud, the water heater showed app-boosted hot water
  as off, and written flow temperatures reverted to stale values.

  Manual control writes validate the termination type first and fall back
  to MANUAL with a warning when the API would reject the value.

  The tado X mobile app writes `BOOST` to the hot water programmer state
  while its boost runs, while integration-initiated boosts read back
  `BOOST_ON`. Parse by prefix instead of exact match (`BOOST*`, except
  `BOOST_OFF`), so both clients map to heat (#201).

  On a flow temperature write, the executor now folds the written fields
  into the cached settings after the PATCH succeeds (#215). The regular
  poll never re-reads the flow endpoint, so the entities would otherwise
  revert to the pre-write value once the optimistic grace expires. The
  optimistic-apply helper is shared between success and rollback paths.

  `open_window_detected` on a Tado X room state now tolerates the parsed
  dict shape pydantic keeps for the `Any`-typed `openWindow` field.

  Devices ending in "05" (second-generation sensors such as SU05) count
  as Tado X devices; only "04" was accepted before.

  Fixes #215
* fix(windows): keep window holds alive through dropouts and re-opens

  An unreachable contact during an active window episode lifted the hold:
  the re-off watchdog stopped, the offline fallback painted the plan back
  onto the room, and the episode was erased, so a sensor reconnecting
  still open re-heated the room (#212).

  zone_window_guards_writes keeps guarding while an episode is active
  unless the contact reports closed — unknown/unavailable is no evidence
  the window closed. The event handler re-evaluates active episodes on
  the first state after an HA restart or sensor re-registration, commits
  the off when the contact turns unreachable mid-delay, and keeps both
  released and pending snapshots when a new open arrives so a queued
  resume cannot land on top of the new off.

  Fixes #212

### 📚 Documentation

* docs: align design, architecture and compatibility docs with the current code

  Bring design, architecture, and compatibility docs back in line with
  the code after the feature wave: the reset tracker documents the
  observation-window learning with arc midpoints (instead of the old
  same-hour confirmation), the data manager lists the away-config
  track, device linking documents the shortSerialNo alias map, and the
  lib overview names tadox_models.py. COMPATIBILITY notes that upstream
  tadoasync 0.2.3 now also normalizes empty sensorDataPoints (the patch
  chains safely).
* docs: deduplicate guidance across readme and guides

  The same guidance existed twice: README intro paragraphs repeated
  near-verbatim sections of FEATURES and ARCHITECTURE, and several
  phrases drifted from their linked targets. Replaced with one-line
  summaries and working links (installation, several homes, window
  handler, reverse linking), so each statement lives in exactly one
  guide and the links resolve.
* docs(features): note classic-only mounting sensor, X config fusion and enum warnings

  Three doc gaps the README and FEATURES left after the sensors landed:
  the mounting state is created only on classic devices (a Tado X room
  snapshot carries no such field), child lock and temperature offset can
  fuse into one PATCH on Tado X when the offset is queued, and unknown
  enum warnings are now part of the troubleshooting story — a one-line
  pointer to the logs when a new Tado feature seems missing.
* docs: publish Tado X API collection and clarify cloud-mode costs

  There is no official Tado X API documentation, so the collection
  records verified Hops request bodies plus the classic v2 and EnergyIQ
  endpoints a LINE_X home also accepts. Published as
  docs/tadox_api_collection.json, based on
  gedhi/tadox-postman-collection (GPL-3.0), extended with recorded
  payload fixtures, verified write endpoints (manualControl resume, room
  schedule, quick actions, fused device patch, flow temperature
  optimization), and the 2026-10-15 empty-homes GET probe.

  TADO_API.md clarifies the API cost of full cloud mode: budget planning
  counts a Tado X zone poll as one call, but the poll adds one
  programmer/domesticHotWater/state request when hot water is installed.
* docs(readme): document flow-temp sensors, new diagnostics and service fields

  Document the new entities and service fields in the README tables:
  boiler and current flow temperature sensors, the flow-temperature and
  recovery/log/version feature switches, window-resume batching and
  offset-calibration tuning diagnostics, split outdoor temperature and
  humidity source entities, and the zone-level offset-calibration
  overrides (interval select with `inherit`, spread-threshold number).
  The quota reset sensor rows describe the :00/:30 normalization and the
  window-intersection confidence; auto_target_temperature is documented
  as climate-only (the hot-water entity never carried it); the
  generation sensor says "Classic".
* docs(readme): fix broken anchors and align api table with the code

  Anchor and wording fixes in the README API table: the generation
  anchor linked from three places no longer existed; the X zone poll
  row hides the domesticHotWater detail row instead of duplicating it;
  AC Pro says "Classic only"; Matter matching documents the
  `SERIAL_`-prefixed identifiers and device-name paths that were
  already implemented.

## [5.13.0](https://github.com/banter240/tado_hijack/compare/v5.12.0...v5.13.0) (2026-11-04)

### ✨ New Features

* feat: drop rooms the cloud no longer lists

  A stale zone sample stayed behind, and rooms that left the cloud stayed
  as devices.

  - Boiler drivers are read with the metadata poll.
  - On the next setup, rooms this home no longer lists are removed.
* feat(gh-actions): auto-assign gen:* labels from issue form generation dropdown

  Adds a GitHub Actions workflow that reads the selected value from the
  "Tado Generation" dropdown in bug_report.yml and feature_request.yml and
  applies the corresponding label (gen:tado-v2, gen:tado-v3, gen:tado-x, gen:all).
  Empty selections (not sure/not generation-specific) result in no label being added.

  Refs: auto-label-issue
* feat(humidity): allow outdoor sensors instead of a weather entity

  The ventilation and absolute-humidity maths read outdoor temperature and
  relative humidity from a weather entity only. Users with their own outdoor
  temperature and humidity sensors get more accurate values than a forecast.

  Add two optional config fields (outdoor_sensor_temp, outdoor_sensor_humidity)
  that take priority over the weather entity. _get_outdoor_conditions() resolves
  the sensor pair first and falls back to the weather entity; _has_outdoor_source()
  gates the indoor absolute humidity and ventilation sensors on either source.
  Diagnostic sensors and en/de/cs labels cover the new fields.
* feat: keep a linked climate on the cached plan

  A heating resume paints the cached block on a reachable HomeKit or
  Matter climate, then queues the cloud resume. While Tado cannot be
  called, that climate keeps following the cached week. Auto is one of
  the modes the local climate accepts.

  - Off turns the climate off. Heat sets the block temperature. An empty
    plan, a gap, an open window, full cloud mode, and an unreachable
    climate do not write.
  - Two transport failures, one failed command, remaining 0, or HTTP 429
    hold cloud calls. A hand change or a manual setpoint leaves the plan.
  - set_schedule updates the cached week before Tado accepts it. A zone
    on the plan moves to the block that covers now. A refused day is
    restored.
* feat: limit the window contact picker to opening sensors

  The add-contact select listed every binary sensor. A home with
  hundreds of them could not scroll to the right contact. The list
  is door, window, and opening. A garage door is not a room contact.
  A lock reports unlocked as on, and this handler treats on as open.
  A contact that is already stored stays selectable.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  ✨ ADDED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - the window contact select offers door, window, and opening
  - temperature and humidity source selects use the same class filter
* feat(multi-home): fix number entity collisions for multiple Tado homes

  Number entities (away_temperature, target_temp, open_window_timeout,
  temperature_offset x2) used unprefixed unique ids (e.g. zone_1_away_temperature)
  so a second Tado home with overlapping zone numbers caused collisions and
  its entities were dropped at startup.

  - Remove use_legacy_unique_id_format from the five affected definitions.
  - Update all internal unique-id lookups in data_manager.py and offset_calibrate.py
  to the modern format {entry_id}_{suffix}_{context}.
  - Add migration v13 that renames legacy ids to the modern format, preserving
  entity ids and history for single-home installs while fixing multi-home setups.
  - Bump config entry version to 13.
* feat(quota): add a simulated daily limit for quota testing

  The experimental limit clamps the header budget. Consumed calls still
  come from the real headers.

  - The readme marks each entity as cloud, local, or hybrid.
* feat(quota): back off when Tado returns HTTP 429

  A 429 used to fail the poll and ignore Retry-After on the response.

  - Parse Retry-After and clamp it to 30 seconds through 24 hours. A
    missing or invalid header uses the 15 minute recovery interval.
  - The coordinator marks the budget empty, sets the poll interval to
    that delay, and uses the daily reset slot for the same wait.
  - Cached data gets that interval too, because Home Assistant applies
    retry_after only when the update fails.
* feat(quota): persist daily polling counters across restarts

  A restart zeroed the day's poll count and forgot the last remaining
  value, so the adaptive interval and the reset detection started from
  scratch.

  - Restore _polling_calls_today and _last_remaining from storage when
    the coordinator starts.
  - A rise in remaining against that stored baseline still counts as
    the daily reset, including a reset while Home Assistant was down.
* feat: resume a linked climate after its setpoint upload

  The cloud resume waits so the previous heating setpoint can be uploaded
  first. A repeated echo of that setpoint is resumed once more.

  - A Tado X room that is on its plan reports heating.
  - A HomeKit setpoint is kept, and the room overlay is what the climate
    follows.

### 🐛 Bug Fixes

* fix(api): release pending keys and drop poisoned batch on worker loop error

  One unexpected exception in _worker_loop() left the batch populated and
  the pending keys in flight, so the same poisoned batch was reprocessed
  forever and every subsequent write was silently dropped until a config
  entry reload. The error path now discards the pending keys of the batch
  commands and clears the batch before the debounce sleep.
* fix(climate): use native temperature properties with a legacy shim

  Home Assistant 2026.11 reads native temperature properties. Older
  releases still read the legacy names.

  - Climate, hot water, and the local proxy implement the native
    properties.
  - Before 2026.11 a mixin forwards the legacy names. On 2026.11 and
    newer the mixin adds nothing.
* fix(docs): describe the reset pattern confidence states

  The readme listed low, medium, high and confirmed. The sensor only
  reports default until two consecutive resets share a UTC hour, then
  learned.

  - The readme names those two states.
  - The unused single observation label is removed from the en, de and
    cs translations.
* fix(hot water): follow the room overlay instead of MANUAL

  Hot water heat, off, and temperature used a MANUAL overlay, so the
  zone never returned to the schedule on its own.

  - The room defaultOverlay is used unless a duration or mode was set.
  - The readme covers that, the outdoor sensors, and ids for more than
    one home.
* fix(offset-cal): restrict measuring devices to climate zones

  On V3 Classic a thermostat can appear in both hot-water zone 0 and a
  heating zone. Device discovery deduplicates by serial number while
  iterating zones in order, so the device was retained with zone 0 and
  manual calibration for the heating zone found no candidate ("no device
  needed a write"). measuring_devices() now passes
  include_zone_types={ZONE_TYPE_HEATING, ZONE_TYPE_AIR_CONDITIONING} to
  yield_devices(), mirroring the zone types that carry climate entities
  and zone temp source selects; Tado X ignores the filter and is
  unaffected.
* fix(quota): show the simulated limit and keep stored polls

  The mock was only a config value, and stored capabilities and weekly
  plans were refetched on a fixed clock.

  - sensor.simulated_daily_limit shows the configured value. 0 is off.
  - Capabilities follow the hardware sync until the new interval is set.
    Plan age 0 still refetches every zone after a reset. 604800 seconds
    is the stretch for a 100-call day.
  - The offset reserve counts one write per linked device and its own mode.
  - docs/QUOTA_100.md counts a 14-zone classic day.
* fix(select): show mixed schedule mode on the bridge

  The all-zones schedule select lived on its own home device and reported
  unknown whenever the rooms did not share one timetable.

  - The select sits on the Internet Bridge with the other home controls.
    An empty home device is removed on the next setup.
  - Disagreeing rooms show mixed. Unknown stays until a timetable is
    cached. Choosing mixed does not write.
* fix: send power OFF for a Tado X room with no temperature

  HVAC off is stored as power OFF and no temperature. The Tado X
  executor only read the temperature, so a missing one became power
  ON. Hops rejects that with HTTP 400, and the room stays heating.
  Both generation executors read that overlay through one helper.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🐛 FIXED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - explicit power OFF is sent as OFF, without a temperature
  - the magic off temperature still turns the room off
  - a heating setpoint is unchanged
* fix(sensor): show the reset window in local time

  The learned instant stayed in UTC, but the window text was always
  printed in Europe/Berlin. A London home saw 18:30 for a 17:30 UTC reset.

  - The window string uses the Home Assistant time zone.
  - The stored hour stays UTC, and the minute stays :30.
* fix: stop offset calibration while the inside reading is unchanged

  Threshold mode wrote a new offset about once a minute. The inside
  temperature already includes the offset, so a second pass against
  the same reading adds the same gap again. That climbed to the clamp.
  A later pass waits until that reading moves, or the offset is no
  longer the one just written. The hold sits next to the offset math.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🐛 FIXED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - one threshold write while the TRV inside temperature stays put
  - a new inside reading is calibrated again
  - a manual calibration is not held back
* fix(tadox): create flow temperature entities from the metadata poll

  The only caller of _fetch_flow_temp_safe() was async_fetch_unified_data(),
  which nothing drives. The DataManager fetches through async_fetch_zones()
  and async_fetch_metadata(), so the flow temperature GET never ran,
  _flow_temp_cached stayed empty, and the max flow temperature number and
  the auto adaptation switch were never created.

  - Fetch the settings inside async_fetch_metadata() and pass the cache
    through UnifiedTadoData.flow_temp.
  - A 404 is remembered, so a home without OpenTherm pays for one call.

### 📚 Documentation

* docs: fix "no retry/backoff" statements to reflect actual 429 handling

  Three documentation files claimed there was no retry/backoff loop. Updated
  docs/FEATURES.md, docs/ARCHITECTURE.md and docs/COMPATIBILITY.md to describe
  the real HTTP 429 path: Retry-After is parsed (clamped 30s-24h; 15 min
  fallback), quota treated as empty, and the next poll waits the delay
  instead of retrying.
* docs(readme): add AI development disclosure and release channel overview

  Adds a badge linking to a new "Development Process & AI Disclosure" section
  stating that most code is written by AI agents under human review, with the
  same CI quality gates as any other contribution. Includes a table of the
  release channels (stable/rc/dev/alpha) and where ai/** branches fit in.

## [5.12.0](https://github.com/banter240/tado_hijack/compare/v5.11.1...v5.12.0) (2026-10-24)

### ✨ New Features

* feat: delay a window and link several contacts

  Each zone can wait before it turns off, and again before it resumes.
  The wait is its own timer. The open-window timeout starts only after
  the zone has turned off. A flap cancels the wait, so nothing is sent
  until the contact stays in that state. Default 0 acts at once.
  A zone stores up to 8 contacts. It is open while any contact is open,
  and closed only when all of them are closed. The delays follow that
  combined edge. One diagnostic sensor lists the linked contacts.
  The add select shows that sensor when one contact is linked, none when
  the list is empty, and multiple when several are linked. Choosing
  multiple does nothing and is not stored. None unlinks the one contact.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  ✨ ADDED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - per-zone open delay and close delay, in seconds, default 0
  - the delay timer stays separate from the open-window timeout
  - add and remove selects for several contacts on one zone
  - the zone is open while any linked contact is open
  - a diagnostic sensor lists the linked contacts
  - several linked contacts show multiple on the add select
* feat: resume the schedule after a window closes

  A linked climate gets its stored setpoint at once. When the
  schedule was running before the window, the resume joins the
  existing cloud batch. A manual setpoint stays manual.

  The zone switch is on by default. Off keeps the restored setpoint.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  ✨ ADDED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - per-room switch to resume the schedule after close
  - local setpoint is restored before that batched cloud resume
  - rooms that close inside the batch window still share one flush

### 🐛 Bug Fixes

* fix: remove empty foreign devices outright

  A HomeKit or Matter shell can keep this config entry after its
  entities moved onto the serial device. Home Assistant will not
  delete that shell while the entry is listed, and it retired
  remove_config_entry_id. A device belongs to one config entry, so
  an empty shell is removed with async_remove_device.

  A device that still has any entity stays, including disabled entities
  and reverse-linked copies. Bridge devices stay too.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🐛 FIXED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - empty foreign devices are removed without the deprecated call
  - devices with entities stay, including reverse-linked copies
  - bridge devices stay, even before an entity is on them
  - home, zone, and serial identifiers come from one helper
* fix: run the plan edge refresh on the event loop

  The block-boundary timer called a plain function. Home Assistant
  ran it in the executor, and the listener update left the loop.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🐛 FIXED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - the plan edge callback stays on the event loop
  - schedule sensors still refresh when the next block starts
* fix: stop a local proxy climate calling itself

  set_temperature forwards the service data, including entity_id.
  That id came last and replaced the source, so the proxy called
  itself until it recursed.

  The source entity is set after the target fields are dropped.
  Those fields are the ones Home Assistant uses for a service target.
  Every proxied write uses that path, including off, identify,
  humidity and horizontal swing.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🐛 FIXED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - a proxied climate no longer calls itself on set_temperature
  - device, area, floor, and label targets are dropped the same way
  - off, identify, humidity and horizontal swing call the source entity

## [5.11.1](https://github.com/banter240/tado_hijack/compare/v5.11.0...v5.11.1) (2026-10-23)

### 🐛 Bug Fixes

* fix: drop the extra type field on classic overlays

  Timer and manual overlays sent type next to typeSkillBasedApp.
  Classic rejects that pair. The window hold still uses duration and
  overlay mode.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🐛 FIXED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - timed overlays no longer send termination.type
  - manual overlays no longer send termination.type
  - the overlay validator rejects the pair before the call

## [5.11.0](https://github.com/banter240/tado_hijack/compare/v5.10.0...v5.11.0) (2026-10-22)

### ✨ New Features

* feat: proxy local devices on Hijack

  Attach to the local device stays on by default. A second option, default
  off, proxies every HomeKit or Matter entity for that serial onto the
  Hijack device while attach is off. Unique ids use the Tado serial and
  a stable role so automations keep the same entity after a reload.
  Availability follows the local source, including recovery.

  The climate proxy sets Celsius and a 5 to 30 degree range itself, and
  reports supported features as climate flags. A button stays available
  while its source rests at unknown. Select options pass straight through.
  Room name sync looks the device up on this config entry.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  ✨ ADDED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - Attach to HomeKit / Matter can be turned off after a reload
  - proxy local devices on Hijack puts climate, sensors, buttons and
    the rest on the Hijack device when attach is off
  - proxies use tado_{home}_{serial}_local_{role} entity ids
  - unavailable on HomeKit or Matter is unavailable on the proxy
  - diagnostic sensors report both options

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🐛 FIXED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - device lookup uses this config entry
  - climate unit, range, and supported features are set on the proxy
  - a button at unknown stays available
  - select options pass through unchanged

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🌐 TRANSLATIONS
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - en, de, and cs for the options, sensors, and proxy names
* feat: reverse-link HomeKit and Matter by default

  The heating climate stays created in HomeKit Device (V3) or Matter
  (Tado X). Those integrations stay installed. New setups, and entries
  still on the old attach default, copy those entities onto the Hijack
  device. Attaching cloud entities onto the local TRV stays off unless
  that switch is turned on.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  ✨ CHANGED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - reverse linking is the default for V3 and Tado X
  - attach to HomeKit / Matter is off unless turned on
  - a setup that already saved a different combination keeps it
* feat(schedule): write the hot water week and cache the plan

  Tado X hot water already had boost and resume. The weekly ON/OFF
  blocks were missing. One PUT per weekday goes to
  programmer/domesticHotWater/schedule. Power is ON or OFF and has no
  temperature. The zone calendar and the fetch button use the same
  plan cache as the heating rooms. A write updates that cache only
  after Tado accepts it.

  The four planning sensors followed the zone poll. During a manual
  overlay Tado omits the next schedule change, so they stayed unknown.
  They now read the same week cache as the calendar. A local timer
  refreshes them when the next block starts.

  General polling can fetch every zone plan once after the quota reset.
  The fetch is off by default. One call per zone. Classic uses two calls
  until the timetable id is known. Those GETs stay in the daily background
  reserve. The option text does not spell that out.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🔧 CHANGED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - set_schedule on the hot water entity writes one weekday per call
  - the zone calendar shows ON blocks without a temperature
  - a fetch button reads the week on demand
  - the programmer check, the zone list, and the week endpoint share
    one helper each
  - README, FEATURES, COMPATIBILITY, and TADO_API describe the week

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🐛 FIXED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - next schedule change, temperature, mode, and the next block start
    read the cached week
  - a local timer refreshes them at the next block boundary
  - classic and Tado X share one sensor each

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  ✨ ADDED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - checkbox under general polling intervals, default off
  - the reset poll fetches plans once, with a 20 hour gap
  - auto quota counts those GETs in the daily background reserve

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🌐 TRANSLATIONS
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - en, de, and cs say the hot water blocks take power ON or OFF
* feat: set up each home on one Tado account

  Setup logs in, lists the free homes, and you pick one. Settings
  belong to that home. The generation form opens on what the home
  reports. Add the integration again for the next home. A home that
  is already set up is left out, and a duplicate still aborts.

  Each add is its own device login and stores its own refresh token.
  Tado invalidates a refresh token when it is used, so a copied token
  fails the other home on the next refresh.

  A repeated room name is shown with the home name in front. Two homes
  with the same name get separate entry titles, and that title is the
  entity id prefix. HomeKit and Matter keep the linked valve names.

  The readme names V2, V3 Classic, and Tado X in the header and lists
  several homes as a feature.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  ✨ ADDED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - home picker when the account returns more than one home
  - already set up homes are left out of that list
  - entry title suffix when two homes share a name
  - home name on a room device when that room exists in another home

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🔧 CHANGED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - startup uses the home stored on the entry
  - login comes before the home list, then that home's settings
  - service routing text no longer calls this multi-account
* feat: ship the brand images with the integration

  Home Assistant 2026.3 reads icons and logos from the integration
  brand folder. These are the images already published for Tado Hijack.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  ✨ ADDED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - icon and logo, including the high-resolution versions

### 🐛 Bug Fixes

* fix: accept a disconnected Tado X room

  A room from GET rooms can send sensorDataPoints null. The zone model
  accepts that, and temperature and humidity stay unknown. A Hops 404
  returns the stand-in the models already parse. roomsAndDevices uses
  otherDevices.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🐛 FIXED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - TadoXZoneState.sensor_data_points is optional
  - temperature and humidity stay unknown when that block is missing

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🔧 CHANGED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - the 404 log names the endpoint
  - the roomsAndDevices stand-in uses otherDevices
  - TADO_API matches the stand-in the client returns
* fix(capabilities): restore AC modes from the stored cache

  tadoasync writes Python field names and reads API aliases. A cache
  saved by 5.10.0 came back with cool, heat, dry and fan empty, so the
  climate kept only off and auto. One helper renames the names on save
  and on load, including a cache that is already stored. The log-level
  loop copies the logger map before it walks it.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🐛 FIXED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - stored capabilities round-trip through with_api_aliases
  - a 5.10.0 cache still loads, and the next save writes the API names
  - set_redacted_log_level no longer walks loggerDict while it changes
* fix(early-start): keep a known switch state across metadata refresh

  Classic early start was write-only. tadoasync Zone has no field, so a
  metadata refresh rebuilt the zone and the switch fell back to off.
  The switch state is the value. A GET runs only when that state is
  unknown, or on a full refresh. Writes stay in the command batch, one
  PUT per zone.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🐛 FIXED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - a known early start is copied back onto the zone after metadata
    replace. Unknown stays unknown and is not treated as off
  - the cloud is read only when no local state is known, and on a full
    refresh. The daily hardware sync does not reserve those GETs
  - a failed PUT restores the previous value
  - README, FEATURES, ARCHITECTURE, and TADO_API describe that read
* fix(proxy): name a dead API proxy instead of dumping its error page

  A dead reverse proxy answers with its own HTML error page, the Synology
  502 page. The setup retry showed that page as the Tado
  error, and the reporter had to find the cause himself.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🐛 FIXED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - a proxy 5xx with an HTML body raises a clear proxy-down error
  - a JSON body is a Tado error the proxy passed through, unchanged path
  - every 4xx keeps the auth and payload handling
  - setup matches a [tado-api-proxy-down] marker instead of substrings

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🔧 CHANGED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - the proxy-down log carries a short response excerpt
  - timeouts and auth errors keep their existing branches
* fix(window): hold a linked climate off while the window is open

  A linked HomeKit or Matter climate stays off locally for the whole
  open window. If it leaves off, it is turned off again. Close and the
  timeout restore the stored setpoint. No Tado call. A zone with no
  linked climate, including full cloud mode, sends one manual cloud off.
  Direct has no end. Timeout sends that zone's open-window duration.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🐛 FIXED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - local open, close, and timeout stay on the linked climate
  - a climate that leaves off while the window is open is turned off again
  - full cloud mode and a zone with no climate send one manual cloud off
  - turn off all stays an unlimited manual overlay
  - cloud resumes still batch when that hold is on

### 📚 Documentation

* docs: say the Hijack entities are the clone

  The entities live on the Hijack device. Removing the Tado HomeKit
  or Matter integration removes the clone with it.

## [5.10.0](https://github.com/banter240/tado_hijack/compare/v5.9.0...v5.10.0) (2026-10-11)

### ✨ New Features

* feat: batch window resumes, threshold offsets, and bridge placement

  Window closes share one cloud resume, offset calibration can write as
  soon as the deviation is large enough, and home controls sit on the
  Internet Bridge. The options form and the translations match that.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🔧 CHANGED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - A window close or timeout holds the cloud resume (default 120 s) so
    nearby rooms leave as one batch. The setpoint from before the window
    opened is set on the linked climate at once. If no schedule was running,
    only that local climate is restored.
  - Offset calibration can watch the linked sensor and write when the
    deviation reaches the threshold, then wait. An open window is ignored
    until the room has settled. Clock intervals are unchanged.
  - A zone with no stored interval stays on inherit and shows Default
    (Bridge), Standard (Bridge), or Výchozí (Bridge). Clock, threshold,
    and the quota estimate still use the bridge interval.
  - Temperature and humidity source Automatic is now Device. Stored
    Automatic, Auto, and Device values are cleared on setup.
  - Hijack always registers its Internet Bridge. Home controls stay on it.
    When HomeKit or Matter already has that bridge, they move there and
    the Hijack device stays empty.
  - Config and options share one layout: polling, economy window, quota,
    windows, offset, recovery, features, advanced. Stored keys are the
    same. Diagnostics cover the options that had no sensor.
  - README, FEATURES, and ARCHITECTURE describe the window hold and the
    threshold mode.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🐛 FIXED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - All-zones schedule mode stays on the home device. A bridge has no
    schedule.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🌐 TRANSLATIONS
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - Fixed en, de, and cs, including both the config and options copies.
  - German and Czech are real sentences now, not English left in place.
    English names that existed only in Czech are filled in.
  - Offset inherit is Default (Bridge), Standard (Bridge), Výchozí (Bridge).
  - Window mode is Immediate, Sofort, Ihned, and Timeout. No window sensor
    is None, Keiner, Žádný.
  - The quota section is a reserve, not safety. Recovery no longer says
    cloud-only. The resume refresh text says air conditioning and hot
    water are read once, and heating is skipped.

  Translations: en, de, cs.
* feat(core): auto-calibrate TRV offset on a clock interval

  Home select offset_cal_interval. Only zones with a linked
  zone_temp_source (third-party thermostat). Offset is
  thermostat minus TRV raw, then held.

  Slots from local 00:00 in 3h steps (3h..24h), or on_reset
  when remaining jumps up. 1 PUT per measuring device, no bulk.
  Auto Quota subtracts those PUTs from the polling budget
  (offset_cal_total). 3h slots have no cooldown; on_reset
  fires at most once per detected reset.

  Remaining is synced from the newest v2 or Hops headers,
  including remaining=0.
* feat(entity): attach bridge entities like TRVs

  Bridge entities follow the same rule as valves. If HomeKit or Matter
  already has the Internet Bridge, the entities are created on that
  device. If it does not, Hijack creates its own Internet Bridge device.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  📊 DEVICE
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - TadoBridgeEntity attaches via the local device linker. A match returns
    no device_info, so HA keeps the entity on the HomeKit or Matter bridge
  - without a match, device_info is an Internet Bridge device: serial,
    model and firmware from BridgeInfo
  - the home device no longer collects bridge serials into its own
    identifiers. Home controls stay on the home device
* feat(home-mode): list rooms behind a mixed home mode

  Home mode stays mixed. The sensor attributes name which heating and
  AC rooms are still on the schedule and which left it. Both lists are
  read from the zone state already in memory.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🔧 CHANGED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - a mixed home mode lists on_schedule rooms and maps each other room
    in off_schedule to manual, off, or boost
  - the split uses the same cached zone state as the mixed check, so it
    does not add an API call
  - README describes the two attributes
* feat(hot-water): expose Tado X schedule as on or off

  The Tado X water heater is auto while the programmer follows the
  plan, whether the current block is on or off. The same programmer
  poll already has SCHEDULE_ON and SCHEDULE_OFF. A binary sensor on
  the hot water device is on for a scheduled-on block and off
  otherwise, including during a boost.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🔧 CHANGED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - Tado X hot water gets binary_sensor.hot_water_schedule
  - the sensor is on only while the programmer is SCHEDULE_ON
  - the water heater attribute schedule_on is that same value
  - dummy and real 9001 share one zone list
  - README, FEATURES, and TADO_API describe the on/off split

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🌐 TRANSLATIONS
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - en Schedule, de Zeitplan, cs Plán

  Translations: en, de, cs.
* feat(offset-cal): per-zone interval and threshold overrides

  Offset calibration compares a linked room sensor with the TRV and writes
  the difference back as the Tado offset, so HomeKit and Matter show the
  real room temperature. The bridge setting is the default. A room can
  run tighter, or only once a day.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  ⚙️ CONFIGURATION
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - home select and number are the master interval and spread threshold
  - each heating zone can override the interval, or pick inherit
  - a zone threshold of 0 clears the override and falls back to the master
  - offsets are written only when the delta is above that threshold

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  📊 SCHEDULER
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - one timer at the union of every configured hour
  - a tick calibrates only the zones whose own interval includes that hour
  - 24h is midnight only, 3h is every three hours
  - still one PUT per measuring device that actually changes. No bulk
    offset endpoint

  Translations: en, de, cs.
* feat(pr04): discover PR04 Wireless Receiver X as Tado X bridge

  PR04 is its own device, with serial, firmware, and cloud connectivity.
  The name and model come from the device type map, Wireless Receiver X.
  Tado X home controls stay on the home device. Each Bridge X and
  Wireless Receiver only carries its name, firmware, serial, and
  connection. Classic home controls stay on the Internet Bridge.

  Bridge serials are uppercase. The object id is slugified before the
  entity id is set, so the id stays within Home Assistant's lowercase
  form.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🔧 CHANGED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - bridge device types live in one place and both mappers use them
  - a PR04 entity id includes the serial
  - connectivity reads the connection state value
  - README and FEATURES name the Wireless Receiver X
  - Tado X home entities no longer attach to the Internet Bridge
  - README and FEATURES describe that split
  - entity object ids are lowercase, including bridge serials
* feat(presence): split presence mode from effective home/away state

  The presence select used to follow geofencing, so AUTO was invisible.
  Tado reports two different things: who is in control, and whether anyone
  is home. Keep both.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  📊 PRESENCE
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - mappers keep the full HomeState, including presence_locked, for v3 and
    Tado X
  - presence_mode stays on AUTO, HOME or AWAY. It does not flip when
    geofencing changes the effective state
  - new presence_state binary sensor: on = home, off = away

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🔧 PIPELINE
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - switching to AUTO queues a presence refresh on the normal debounce
    pipeline, no extra immediate call
  - while a presence command is pending, polls cannot overwrite presence
    or presence_locked
  - rollback restores both. Both executors pass old_locked through
* feat(recovery): replay the intended state when a local TRV returns

  Cloud commands are still sent. A HomeKit or Matter valve that was
  unavailable missed the local update. Remember the last intent and apply
  it when that climate entity is reachable again. Do not spend an extra
  API call unless the intent is a schedule resume and the option is on.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  📊 REPLAY
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - AvailabilityTracker reads the current state when it maps a serial, and
    picks up climate entities that appear later
  - only unavailable serials are queued. A newer intent replaces the old
    one. trv_serials() is shared with the queue
  - a temperature or off is applied on the local climate entity, not via
    another cloud call
  - an expired window-off or timer becomes a schedule resume instead of a
    stale overlay
  - resume is cloud-only. With recovery_cloud_replay it is queued through
    the normal merger, one resume per zone, so several zones still batch
  - TRVs that return within 0.2 s are handled as one batch
  - bulk resume, boost and all-off capture the same way
  - Tado X hot water captures only after the programmer call succeeds.
    That zone has no TRV serials, so nothing is stored unless a local
    device is mapped

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🔧 ALSO
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - RECOVERY_BATCH_DEBOUNCE_S and PROTECTION_MODE_TEMP live in const.py
  - window-off in timeout mode stores the open-window duration as the
    intent expiry
  - Czech strings for presence state and flow temperature

  Translations: en, de, cs.
* feat(schedule): control the timetable and edit the weekly plan

  Per-zone and home-wide selects switch a classic zone between one day,
  three day, and seven day. The same plan can be written from Home
  Assistant and shown on a read-only calendar per zone.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  📅 TIMETABLE
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - GET and PUT homes/{id}/zones/{zid}/schedule/activeTimetable
  - queue SET_TIMETABLE like other zone properties; rollback stores the id
  - persist timetable_cache across restarts
  - the home select shows a value only when every cached zone agrees
  - heating and hot-water zones; refresh is on demand and spends quota
  - select options come from TIMETABLE_TYPE_TO_ID
  - home and zone selects share the translation key timetable_type
  - an empty batch is skipped the same way as other merged commands
  - a write that would not change the type is dropped, same as early start
  - refresh buttons go through debounce and linger instead of a direct GET
  - unique zone ids in one batch are refreshed together, PUT then GET
  - full_manual_poll and manual_poll type all fetch timetable types
  - debounce keys, payloads, and the zone-id collection live in
    helpers/timetable.py and are shared by the coordinator, the API
    manager, and the command merger
  - a timetable failure logs the generation on set, refresh, the executor,
    and rollback, next to the HTTP status the request handler already logs

  Tado X rooms are pointed at that same classic URL in this commit. That
  URL is not part of Tado X; the later fix removes the schedule-mode select.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  📅 SET SCHEDULE
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - one service, with all_days or a days list
  - payload is a block list or a schedule helper
  - the day picker follows the active timetable: one_day has no selection
    (tuesday errors), three_day is monday_to_friday, saturday, or sunday,
    seven_day is any weekdays. There is no remapping between plans
  - classic PUT per dayType; Tado X POST Hops rooms/{id}/schedule
  - debounced per zone, timetable, and day
  - the cache updates only after Tado accepts the write. A failed write
    leaves the previous plan

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  📅 WEEKLY PLAN
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - read-only calendar per schedule-capable zone, on the zone device
    (Tado <room> Weekly Plan). ON heat windows only
  - attributes timetable, day, blocks, and plan match set_schedule, so the
    calendar can be copied into the service
  - opening the calendar is cache-only and costs no API call
  - fetch with the per-room Fetch weekly plan button, the home Fetch all
    weekly plans button, or full_manual_poll / manual_poll type all or
    schedule
  - 1 GET per zone when the timetable type is cached, otherwise 2
  - debounced and coalesced. Not part of the periodic poll
  - classic GET .../timetables/{id}/blocks returns all days in one call
  - Tado X GET Hops rooms/{id}/schedule. The cache is persisted in storage

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🐛 SERVICES
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - the last config entry unload removes set_schedule with the other services
  - set_mode, set_mode_all_zones, and set_water_heater_mode leave temperature
    empty, so auto and off reach the handler
  - a classic hot-water heat call that omits temperature uses 30°C
* feat(tadox): add flow temperature optimization for OpenTherm homes

  Tado X homes with an OpenTherm boiler control can read and set the max
  flow temperature and auto adaptation. Off unless the option is enabled,
  so homes without that hardware do not spend quota.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  📊 API
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - GET and PATCH settings/flowTemperatureOptimization on the Hops client
  - pydantic models for the settings and the min/max constraints
  - 404 is cached as "not installed". A later transient error keeps the
    last good settings

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🛠️ ENTITIES
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - max flow temperature number, min/max taken from the API
  - auto adaptation switch
  - created only for GEN_X, and only after a successful fetch

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🔧 PIPELINE
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - both writes use SET_FLOW_TEMP and the shared flow_temp queue key
  - a second edit inside the debounce window is merged field by field,
    so temperature and auto adaptation survive together in one PATCH
  - rollback keeps the first server value per field and reads
    autoAdaptation.enabled

  Translations: en, de.
* feat(water_heater): add hot water boost control for Tado X

  The Tado X water heater can be boosted from Home Assistant. heat turns
  the boost on, off forces hot water off, auto resumes the schedule and
  that cancels a running boost.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🔧 PATH
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - direct Hops programmer calls, same path as the existing Tado X hot
    water off and resume. Not the zone overlay queue
  - optimistic state, redundancy check and overlay validator before the
    call
  - dummy handler covers the same three actions for test setups
* feat(window): external window sensors with direct or timeout mode

  A zone can use an external contact sensor as its window. Open turns the
  zone off through the command queue. Close resumes the schedule. The
  mode is per zone.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  📊 BEHAVIOUR
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - direct: off on open, resume on close
  - timeout: off on open, and if the window is still open when the zone's
    open-window timer ends, heating resumes anyway. A dead sensor cannot
    hold the room off. The next cycle starts only on close -> open
  - a window that is already open at startup, or when the sensor is first
    linked, is applied immediately
  - if open-window detection is disabled, timeout behaves like direct

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🔧 FILES
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - const.py: CONF_ZONE_WINDOW_ENTITIES, CONF_ZONE_WINDOW_MODES
  - helpers/window_controller.py
  - select entities for the sensor and the mode
  - coordinator starts the controller after the first zone fetch
  - translations en, de, cs

### 🐛 Bug Fixes

* fix(core): persist zone capabilities and refresh them daily

  Capabilities (temp min/max, AC modes) almost never change but were
  refetched for every heating zone on each Home Assistant start. Store
  them next to the timetable cache.

  There is no bulk capabilities endpoint (1 GET per zone). After the
  first fill, restart skips those GETs. They refresh on the hardware-sync
  interval (default 24h), via home/room config buttons, or manual_poll
  type capabilities/all. Tado X has no capabilities API.
* fix(core): share debounce across all queued Tado commands

  Any new command rearms the debounce timer for every pending key.
  Last write per key wins; the merger still fuses overlays, polls,
  timetable/plan GETs, and Tado X house-wide quick actions.

  Zone capability refresh and targeted fetches go through the same
  queue. Distinct manual_poll types union into one coordinator
  refresh instead of upgrading to a full poll. Skip command-path
  GETs when the same batch already invalidates that track.
* fix: drop the schedule mode select on Tado X

  Tado X has no ONE_DAY, THREE_DAY, or SEVEN_DAY switch. The week is
  Monday through Sunday, and one Hops POST replaces a single weekday.
  Classic timetable selects, refreshes, and set_schedule are unchanged.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🔧 CHANGED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - Tado X does not create the schedule mode select or the timetable
    refresh buttons
  - set_schedule on Tado X writes weekdays, and all_days copies the
    blocks onto Monday through Sunday
  - a Tado X entry removes those schedule-mode entities on startup

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🐛 FIXED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - selecting a schedule mode on Tado X no longer calls the classic
    activeTimetable URL

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🌐 TRANSLATIONS
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - en, de, and cs say Tado X is per weekday, and that one_day,
    three_day, and activate are classic

  Translations: en, de, cs.
* fix(hot-water): hold a Tado X hot water duration locally

  Tado X ignores a timer on the hot water boost and ends ON after 60
  minutes. Off stays until the schedule is resumed. The integration keeps
  the requested mode until a deadline, repeats a boost before that window
  closes, and then returns to the previous schedule or forced off.
  Until-next-block uses nextStateChange while the programmer is on the
  schedule. The plan is stored before the call, so a restart continues it.

  Tado X hot water has no presence end mode. Selecting it raises a
  validation error. Classic hot water still ends when presence changes.

  A plain timer callback runs in the executor. On Python 3.14, creating
  the follow-up task from that thread raises, so the boost is never
  refreshed or ended. The callback is async, and the wake runs on the
  event loop.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🔧 CHANGED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - a duration or next schedule block is held locally and then returns
    to the previous schedule or forced off
  - a boost is repeated before the 60 minute window ends
  - the deadline, the mode, and the last successful send are stored
  - Tado X hot water rejects until presence changes
  - the hot water hold wakes on the event loop

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🐛 FIXED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - a Tado X hot water duration survives a restart and ends on the state
    it started from
  - a hot water duration shorter or longer than 60 minutes is applied
    after the first boost
  - a Tado X hot water call that ends on presence is rejected

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🌐 TRANSLATIONS
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - cs: Tado X hot water rejects until presence changes
* fix(offset-cal): use a known offset and wait out an open window

  Calibration uses an offset it already has. An hour interval that comes
  due while the window sensor is open waits until the window has closed,
  the pause after close has elapsed, and any write cooldown has elapsed.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🐛 FIXED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - a known offset is used for the write. The cache, the device snapshot,
    and an in-flight value come first
  - a numeric 0 already stored for the device stays 0
  - the offset endpoint is polled only when none of those has a value,
    for every calibration reason, not only the manual button
  - README, FEATURES, ARCHITECTURE, and DESIGN say calibration polls only
    when no offset is known
  - a 3h to 24h calibration that falls during an open window waits for
    the close, the pause after close, and a write cooldown that is still
    running
  - README, FEATURES, and ARCHITECTURE describe that wait
  - the Hijack bridge is registered on its own. HomeKit and Matter keep
    their own bridge device
  - ownership checks use config_entry_id when Home Assistant provides it

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🌐 TRANSLATIONS
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - en, de, and cs describe the same wait on the window pause and the
    write cooldown, in both the config and options copies

  Translations: en, de, cs.
* fix: scrub secrets from logs and raised errors

  Emails, bearer tokens, and home ids are removed from every integration
  log, including tracebacks. Device serials keep the first 2 and last 5
  characters. Zone ids stay. A refresh or proxy token that appears
  without a field name is removed while that call runs. Errors that Home
  Assistant logs on its own logger carry the scrubbed text.

  A diagnostics download keeps that same serial form. Entity ids keep
  their role and zone number, and the home name is hashed. Calendar and
  weather ids are masked with the others.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🔧 CHANGED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - the rendered log line and its traceback go through the same scrub
  - token refresh runs one caller at a time and keeps the redacted body
  - classic HTTP errors put that body on the Tado exception
  - serials in logs and diagnostics keep the first 2 and last 5 characters
  - entity ids keep the role and the zone number, the home name is hashed
  - calendar and weather ids are masked

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🐛 FIXED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - executor and offset-cal logs use the same scrub as the rest
  - setup, timetable, and meter-reading failures raise the scrubbed text
    on its own
  - a diagnostics export can be matched back to a device
* fix: store the refresh token when Tado rotates it

  Tado invalidates the previous refresh token on every successful
  refresh. The new token stayed in memory until a full poll finished,
  so a restart or a failed poll after startup left a dead token in the
  config entry.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🔧 CHANGED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - the refresh writes the new refresh token to the config entry at once
  - classic and Hops refreshes share that write and the single-caller lock
  - the old token is read inside the lock, and only the call that rotated
    it is stored

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🐛 FIXED
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - a restart or a failed poll after refresh keeps the new refresh token

### 📚 Documentation

* docs: verify and rewrite documentation against verified code

  Rewrite the docs from the code, not from memory.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  📖 TADO_API.md
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - the API surface Hijack actually calls: tadoasync patches, Hops
    endpoints, rate-limit handling, and where that differs from the
    kritsel v2 spec

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  📖 GUIDES
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - DESIGN, ARCHITECTURE, FEATURES and COMPATIBILITY checked against the
    code. COMPATIBILITY states the request handler does browser mimicry
    and proxy routing, not a retry loop
  - README and the guides also describe presence state, flow temperature,
    per-zone offset, the Internet Bridge attachment, the window handler
    and local TRV recovery

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  📖 README
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - repeated explanations are cut back to one place per fact
  - the feature list includes offset from an external temperature, the
    window contact, and offline TRV recovery
  - the offset section states the formula, the interval, and the window pause
  - FEATURES and TADO_API match this code, including the 11:30 UTC reset
    default, the tadoasync pin, the user agent, and the local device link

## [5.9.0](https://github.com/banter240/tado_hijack/compare/v5.8.2...v5.9.0) (2026-09-13)

### ✨ New Features

* feat(core): Energy IQ meter readings for Tado X, errors, and a date

  The GEN_X early return treated meter readings as a Hops limitation.
  Energy IQ is home-scoped: POST homes/{home_id}/meterReadings on
  energy-insights.tado.com, using the same tadoasync client as classic.
  Drop the guard so Tado X uses the existing patched set_meter_readings
  path. Confirmed on a live Tado X home (IB02, Full Cloud off).

  API failures were logged and the service still returned success, so
  automations recorded a clean run. Re-raise HomeAssistantError after
  the log so the caller sees the failure.

  set_meter_readings already accepts a date, but the service always
  sent today. Expose an optional date field so historic readings can
  be backfilled from a supplier export.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  📊 ENERGY IQ (TADO X)
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - drop the GEN_X early return in async_add_meter_reading
  - Energy IQ is not Hops; same energy-insights.tado.com path as v3
  - README / COMPATIBILITY: meter readings are 1 call for classic and X

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🛠️ SERVICE
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - re-raise HomeAssistantError after the log so automations fail honestly
  - optional date on tado_hijack.add_meter_reading (YYYY-MM-DD, default today)
  - translations en/de/cs for the date field

## [5.8.2](https://github.com/banter240/tado_hijack/compare/v5.8.1...v5.8.2) (2026-09-01)

### 🐛 Bug Fixes

* fix(core): parse 2- and 3-field device identifiers in the linker

  The climate map walks the whole device registry for classic and
  Tado X. Identifiers were unpacked as (namespace, value). A 3-field
  tuple crashed setup on 5.8.1 for both generations and looked like
  a reauth loop.

  Matter IDs are 2-tuples (matter, serial_… / deviceid_…). The 3-field
  shape is HomeKit Controller legacy (domain, kind, value), including
  non-Tado HomeKit accessories on the same HA. GEN_X still hits it
  because every registry device is parsed.

  parse_identifier maps 2-field HA tuples as-is and 3-field tuples to
  (domain:kind, value). Other lengths are skipped with a debug log.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🪪 IDENTIFIER PARSER
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - 2 fields: HA (namespace, value) — Matter and migrated HomeKit
  - 3 fields: (domain, kind, value) → domain:kind
  - tadov3 and tadox both use has_local_domain / identifier_pairs

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🏷️ GITHUB
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - issue templates: type:bug / type:feature
  - Dependabot: rename dendabot.yml → dependabot.yml; npm + github-actions;
    skip pip until a poetry.lock exists; label type:chore
  - remove unused stale workflow

## [5.8.1](https://github.com/banter240/tado_hijack/compare/v5.8.0...v5.8.1) (2026-08-31)

### 🐛 Bug Fixes

* fix(core): attach Hijack entities to HomeKit/Matter on HA 2026.8+

  HA 2026.8+ owns one device per config entry and no longer merges
  HomeKit/Matter identifiers stuffed into DeviceInfo. Child lock and
  offset looked "linked" but stayed on a separate Hijack TRV.

  When the cloud serial matches a local device, set entity.device_entry
  and return device_info None so entity_platform uses that registry
  entry. If HomeKit/Matter is missing, entities live on the Hijack
  device again. Leave leftover Hijack device pages; do not delete them.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  📟 DEVICE REGISTRY (HA 2026.8)
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - iterate DeviceRegistry.devices; resolve ids with async_get
  - via_device_id via async_get_device_id_by_identifier (not via_device)
  - minimum Home Assistant 2026.8 (hacs.json, pyproject.toml)

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🔗 DEVICE ENTRY ATTACH
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - gateway in device_linker; matchers in tadov3 (HomeKit) and tadox (Matter)
  - HomeKit: serial_number, identifier domain homekit_controller:accessory-id
  - Matter: serial_number, serial_<SN> identifiers, or name
  - shared helpers: identifier_root, has_local_domain, serial_equals
  - empty serial never links; skip our own config entry

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  📚 DOCS
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - README: attach vs merge, two device pages, do not delete Hijack fallback

### 📚 Documentation

* docs(changelog): restore truncated notes for 5.8.0 through 5.2.0

  Semantic-release treated mid-body Fixes/issue refs as footers, so several
  stable entries were cut off. Restore the missing sections from the original
  squash commits. No version bump.

## [5.8.0](https://github.com/banter240/tado_hijack/compare/v5.7.1...v5.8.0) (2026-08-31)

### ✨ New Features

* feat(core): Matter serial linking, heating_demand, i18n, and Tado X hot water guard

  Links Tado X cloud entities onto local Matter devices when HA exposes the
  same serial as the cloud, adds a home-level heating_demand binary sensor,
  moves service strings into translations, and skips a dead water_heater
  entity when Hops reports domesticHotWater state NONE.

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🔗 DEVICE LINKING (MATTER / HOMEKIT)
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - device_linker: drop GEN_X early-return; match local devices via serial_number
  - coordinator: build the climate map for every generation outside full cloud
  - diagnostics: device_linking section (domains, climate map, per-serial status)
  - diagnostics: exact/suffix secret keys (no substring over-redact of
    pending_actions_keys or *token entity entries)
  - diagnostics: safe TadoData summary instead of a broken asdict dump
  - README: Matter serial linking and temp-source guidance

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🔥 HEATING DEMAND
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - binary_sensor.tado_{home}_heating_demand: ON when any heating zone reports
    heating power above 0% (classic + Tado X parsers, no extra API calls)
  - merge classic + X heating_power zone sensors onto one definition
  - translations en/de/cs for heating_demand

  Fixes #117

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🚿 TADO X HOT WATER
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  Hops can return programmer/domesticHotWater/state with state=NONE (e.g. Heat
  Pump Optimizer X). Creating a water_heater then 404s and sticks on off.

  - TadoXHotWaterState.is_controllable rejects empty / NONE states
  - mapper does not inject zone 9001 unless controllable
  - water_heater setup requires a controllable state

  Fixes #115

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  ❄️ AC OVERLAY
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - optimistic fan_speed / fan_level so consecutive AC setting updates keep
    the last fan value (same pattern as swing)
  - climate fan_mode always sends fan_speed; also persist that as fan_level
  - shared ac_overlay helpers for action_provider, coordinator, and climate
  - apply_zone_state takes ZoneOverlayFields instead of a long kwargs list
  - overlay_validator: _is_off_magic_temp skips the "mode required" check when
    power=OFF is encoded via OFF_MAGIC_TEMP

  Fixes #118
  Fixes #119

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🌐 I18N / SERVICES
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - move service descriptions out of services.yaml into en/de/cs translations
  - translation_key bindings for selectors (refresh_type, hvac_mode,
    overlay_mode, water_heater_operation_mode)
  - config_entry field translations and selector option translations
  - replace leftover set_timer* strings with set_mode* / set_water_heater_mode
  - scripts/validate_translations.py plus a PR CI job on Python 3.14
  - Czech translation coverage improvements (PR #121)

  Fixes #120

  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  🛠️ TOOLCHAIN & DOCS
  ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

  - pin semantic-release in package.json; override changelog writer to v9.2.1
  - commitPartial as a render function (Handlebars strings are gone in writer v9)
  - npm ci in the release workflow; .releaserc replaced by release.config.js
  - releasedLabels: status:released / status:released-dev / status:released-rc
  - .github/FUNDING.yml (Buy Me a Coffee: banter240)
  - docs audit: ARCHITECTURE, DESIGN, COMPATIBILITY, FEATURES, README

## [5.7.1](https://github.com/banter240/tado_hijack/compare/v5.7.0...v5.7.1) (2026-07-24)
* fix(core): Tado X full-cloud climate guards, presence via v2, and Python 3.14

Guards Full Cloud climate entities on Tado X, fixes Home/Away reading for
Tado X, and aligns the toolchain with Home Assistant's Python 3.14 runtime.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🌡️ FULL CLOUD / TADO X CLIMATE
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

- TadoAirConditioning on GEN_X: hvac_modes limited to OFF/HEAT/AUTO
- fan_modes and swing_modes return None for GEN_X (no capabilities endpoint)
- _get_active_hvac_mode returns HEAT for GEN_X (all X rooms are heating)
- supported_features limited to temperature + on/off for GEN_X
- Prevents setup crashes and incorrect "cooling" action on heating zones

Fixes #111
Fixes #112

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🏠 PRESENCE (TADO X)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

- Read presence via classic v2 GET /homes/{id}/state (TadoXApi + TadoXMapper)
- Presence poll track runs through the unified provider for all generations
- Removed fake Hops roomsAndDevices "home" field + warning on every restart
- Removed phantom HomePresence model

Fixes #114

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🔧 SERVICES & DIAGNOSTICS
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

- Debug entry logs for set_mode / set_mode_all_zones / set_water_heater_mode
- Warnings include service name (manual_poll, set_mode, resume_all_schedules, …)
- Clearer add_meter_reading messages for Tado X and permission failures

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🛠️ TOOLCHAIN
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

- Target Python 3.14 (pyproject, ruff, mypy, lint workflow)
- Minimum Home Assistant 2026.3 (hacs.json + pyproject)
- Bump ruff 0.15.20, mypy 2.1.0, pre-commit 4.6.0, gitleaks 8.30.1
- Replace remaining type: ignore patches with cast(Any, …)

## [5.7.0](https://github.com/banter240/tado_hijack/compare/v5.6.0...v5.7.0) (2026-06-30)
* feat(tadox): add Tado X hot water support (auto/off only via Hops) with central guards

Adds support for the domesticHotWater programmer on Tado X devices using the Hops endpoints (resumeSchedule + boost for forced off).

The changes also address AIR_CONDITIONING overlays where some V3 AC units declare a "light" capability per operating mode. Sending overlays without this field resulted in 422 "setting.notSupported" errors from the Tado API when changing fan speed, swing or mode. The light field is now populated from capabilities (when present) in TadoV3ActionProvider, following the same approach used for fan and swing fields. The FAN mode path in the climate entity is updated accordingly.

Fixes #105.

- Hot water exposed as virtual zone with reserved high ID (9001) instead of magic 0 to avoid truthiness and collision issues
- TadoHotWaterX entity limited to auto/off (no temperature control)
- Safe fetching with 404 caching to prevent repeated API calls on devices without hot water hardware installed
- Dedicated coordinator paths with optimistic updates for the Tado X specific operations
- All set hot water operations (auto, off, heat) correctly detect and route for TadoX real (9001) and test dummy (9997)
- Central redundancy_checker for hot water (v3 + TadoX through same guards)
- Central overlay_validator for TadoX hot water Hops calls
- _is_tadox_hot_water_zone helper for consistent detection

Hops programmer paths are fundamentally different from v3 overlays, so all operations must use the dedicated endpoints and go through the central guard infrastructure.

## [5.6.0](https://github.com/banter240/tado_hijack/compare/v5.5.0...v5.6.0) (2026-05-19)

### ✨ New Features

* feat(translations): add Czech (cs) translation

## [5.5.0](https://github.com/banter240/tado_hijack/compare/v5.4.0...v5.5.0) (2026-05-15)

### ✨ New Features

* feat: zone/home mode sensors, AC overlay 422 fixes, quota reliability, and Tado X control

Adds per-zone and home-level operating mode sensors, resolves AC overlay
422 rejections for standby zones, fixes three separate quota reliability
issues, corrects Tado X device mapping and timer overlays, and prevents
a startup crash when HA stores device.manufacturer as int.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
📊 ZONE MODE & HOME MODE SENSORS
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

- sensor.zone_mode per zone: reports schedule / manual / boost / off
  for both Classic and Tado X; Classic boost detection uses the 25°C
  heuristic consistent with action_provider.py
- sensor.home_mode at home level: aggregates all zone modes; returns
  "mixed" when zones differ — useful for automations reacting to
  partial manual overrides
- No additional API calls; reads from already-fetched zone_states

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
❄️ AC OVERLAY 422 FIXES
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Resolves HTTP 422 rejections when overriding AC zones in standby (schedule
"Off", fan_mode: null, no active overlay). Three separate gaps fixed:

- _ensure_ac_setting_fields coordinator helper: auto-populates fanSpeed/Level,
  swing, and light from cached capabilities when not provided by the caller;
  called from async_set_zone_overlay and per-zone from
  async_set_multiple_zone_overlays
- services.py _execute_set_mode: map operation_mode to ac_mode and forward to
  async_set_multiple_zone_overlays; the mode field was never included for the
  service path
- Single-toggle swing fallback: current state → last-seen cache → "OFF"
  (tadoasync does not expose single-toggle swing in mode capabilities)
- light field: included when mode capabilities expose it, defaulting to OFF

Refactored into _build_ac_fan_fields / _build_ac_swing_fields /
_build_ac_light_fields for clarity.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
📈 QUOTA RELIABILITY
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Three separate issues fixed:

DST drift (reset_window_tracker.py):
- Reset history stored in Europe/Berlin local time; after CET→CEST the
  learned reset hour shifted 1h in UTC, triggering conservation mode ~30
  min early; normalize all history to UTC
- _default_utc_window helper provides DST-aware UTC fallback across tracker
  and quota_math; config entry v10 migration converts existing history to UTC

Overconsumption:
- get_next_reset_time() anchored on now.replace() instead of last observed
  reset + 1 day, collapsing the adaptive interval to its 20s floor after
  every reset observation
- get_initial_target() cached a stale past timestamp; Tado X rate limit
  counter stayed frozen because Hops API calls bypassed the V3 handler;
  TadoXApi now captures rate limit headers directly

Runaway loop:
- schedule_reset_poll used max(1s, delay) as floor; stale initial_target
  produced a tight poll loop burning quota; replaced with an explicit 24h
  fallback; reset poll rescheduled immediately on detected reset to stay
  in sync without waiting for the next scheduled fire

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🔧 TADO X FIXES
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

- _resolve_device_to_zone() used zone.id which doesn't exist on
  HopsRoomSnapshot; iterate zones_meta.items() and use the dict key as
  zone_id instead
- TadoXExecutor ignored the termination dict from merged overlay data;
  extract termination_type and duration_seconds and pass to
  async_set_manual_control so TIMER overlays via set_mode duration
  actually expire as intended

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🐛 REDUNDANCY FILTER FIXES
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

- _filter_presence and _filter_simple_attributes compared against the
  optimistic already-patched state, silently dropping every command when
  suppress_redundant_calls was enabled
- Debounce replacements overwrote the rollback reference with the intermediate
  optimistic state; preserve_rollback_state() now carries the original confirmed
  API state forward through replacements
- RESUME_SCHEDULE for zones already in schedule now filtered when
  suppress_redundant_buttons is enabled

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🔍 DIAGNOSTICS & DEVICE LINKER
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

- Serial redaction suffix increased from 4 to 5 chars to prevent false
  duplicate-device appearance when two serials share the same last 4 digits
- _is_tado_device() helper in device_linker.py guards isinstance before
  .lower(); HA device registry can store manufacturer as int, causing
  AttributeError on startup

## [5.5.0-dev.5](https://github.com/banter240/tado_hijack/compare/v5.5.0-dev.4...v5.5.0-dev.5) (2026-05-15)

### 🐛 Bug Fixes

* fix(device-linker): guard against non-string manufacturer in device registry

- add _is_tado_device() helper that checks isinstance before .lower(),
  centralising the Tado manufacturer check (DRY)
- use _is_tado_device() in _build_device_cache() and get_climate_entity_id()
  replacing the bare device.manufacturer.lower() calls that raised
  AttributeError when HA stores manufacturer as int
- fix .gitignore to match dev/local as symlinks (trailing slash only
  matches real directories)

## [5.5.0-dev.4](https://github.com/banter240/tado_hijack/compare/v5.5.0-dev.3...v5.5.0-dev.4) (2026-05-13)

### 🐛 Bug Fixes

* fix(ac): add light field to AC power-on overlay payloads

- extract _build_ac_fan_fields, _build_ac_swing_fields and
  _build_ac_light_fields from _ensure_ac_setting_fields to
  reduce function complexity and satisfy Sourcery quality check

- _build_ac_light_fields: include light field when the mode
  capability exposes it; defaults to "OFF" if present in the
  allowed values, otherwise first listed value

Resolves 422 errors for AC zones whose capabilities require a
light field in the overlay setting (e.g. "light not in supported
light [OFF, ON]").

## [5.5.0-dev.3](https://github.com/banter240/tado_hijack/compare/v5.5.0-dev.2...v5.5.0-dev.3) (2026-04-30)

### 🐛 Bug Fixes

* fix(ac): populate mode, fanSpeed and swing for AC power-on overlays

- add _ensure_ac_setting_fields coordinator helper: fetches cached
  capabilities and auto-populates fanSpeed/Level and swing fields
  when additional_setting_fields is not explicitly provided; called
  from async_set_zone_overlay and per-zone from async_set_multiple_zone_overlays

- fix _execute_set_mode in services.py: map operation_mode to ac_mode
  (HEAT/COOL/DRY/FAN) and forward to async_set_multiple_zone_overlays;
  mode field was never set for this service path

- single-toggle swing fallback: use current state, last-seen cache,
  then "OFF" (tadoasync does not expose swings in mode capabilities)

Resolves 422 errors for AC zones in standby that were missing mode,
fanSpeed and swing fields in overlay payloads.

## [5.5.0-dev.2](https://github.com/banter240/tado_hijack/compare/v5.5.0-dev.1...v5.5.0-dev.2) (2026-04-21)

### 🐛 Bug Fixes

* fix(quota): prevent reset-poll runaway loop and sync timer on detected reset

Replace max(1s, delay) in schedule_reset_poll with an explicit 24h fallback
when delay is invalid, preventing a tight API-quota-burning loop on stale
initial_target. Reschedule the reset poll immediately when a quota reset is
detected via regular polling so the timer stays in sync without waiting for
the next scheduled fire. Also refactor zone overlay/resume redundancy checks
into dedicated helpers for clarity.

## [5.5.0-dev.1](https://github.com/banter240/tado_hijack/compare/v5.4.1-dev.2...v5.5.0-dev.1) (2026-04-17)

### ✨ New Features

* feat(sensors): add zone_mode and home_mode sensors (#86)

Adds per-zone operating mode sensor (schedule/off/boost/manual) for
both Tado Classic and Tado X generations, and a home-level aggregate
sensor that returns "mixed" when zones are in different modes.

No additional API calls - reads from already-fetched zone_states.
Boost detection for Classic uses the existing 25°C temperature heuristic
consistent with action_provider.py.

Co-authored-by: laurensdehoorne <laurensdehoorne@users.noreply.github.com>


### 🐛 Bug Fixes

* fix(diagnostics): increase serial number redaction suffix to 5 chars

Prevents false duplicate-device appearance in diagnostics output when
two serials both end in the same 4 digits (e.g. both ending in "1234").

* fix(tadox): resolve device-to-zone mapping and pass termination to manual control (#89)

Fix _resolve_device_to_zone() using zone.id which doesn't exist on
HopsRoomSnapshot (Tado X zones use room_id). Iterate zones_meta.items()
and use the dict key as zone_id instead.

Fix TadoXExecutor ignoring the termination dict from the merged overlay
data. Extract termination_type and duration_seconds and pass them to
async_set_manual_control so TIMER overlays created via set_mode duration
parameter actually expire as intended.

## [5.4.1-dev.2](https://github.com/banter240/tado_hijack/compare/v5.4.1-dev.1...v5.4.1-dev.2) (2026-04-14)

### 🐛 Bug Fixes

* fix: fix quota overconsumption, redundancy filter regression, and DE translations

Quota (fix):
- get_next_reset_time() anchored on now.replace(hour, minute) instead of
  last_history_entry + 1 day, collapsing adaptive interval to 20s minimum
  after every observed reset
- get_initial_target() cached a stale past timestamp and never refreshed,
  driving seconds_until_reset negative for all generations
- TadoX rate limit counter stayed frozen because hops.tado.com calls never
  went through the V3 handler; TadoXApi now captures ratelimit headers and
  exposes them via rate_limit_data. UnifiedDataProvider gains
  get_rate_limit_source() so the coordinator stays generation-agnostic

Redundancy (fix):
- _filter_presence and _filter_simple_attributes compared against the
  optimistic already-patched state, silently dropping every command when
  suppress_redundant_calls was enabled
- Debounce replacements overwrote the rollback reference with the optimistic
  intermediate state; preserve_rollback_state() now carries the original
  confirmed API state forward through replacements
- RESUME_SCHEDULE commands for zones already in schedule are now filtered
  when suppress_redundant_buttons is enabled

Redundancy (refactor):
- Extract _merge_keyed() in CommandMerger replacing 5 identical merge methods
- Replace 6x _filter_simple_attributes() calls with a config loop
- Add _suppress_calls/_suppress_buttons properties on TadoApiManager

i18n: fix raw key names shown as labels in Auto API Quota config section

## [5.4.1-dev.1](https://github.com/banter240/tado_hijack/compare/v5.4.0...v5.4.1-dev.1) (2026-04-11)

### 🐛 Bug Fixes

* fix(quota): fix DST-driven reset prediction drift and CET->UTC migration

Root cause: quota reset history was stored in Europe/Berlin local time.
After CET->CEST, the learned reset hour shifted by 1h in UTC (e.g.
12:30 Berlin stored as 13:30 CEST = 11:30 UTC instead of 12:30 UTC),
causing the integration to enter quota-conservation mode ~30 min early.

reset_window_tracker.py:
- record_reset: normalize history in UTC instead of Berlin tz
- _update_learned_window: compute recent list once; detect pattern break
  (two newest entries disagree on UTC hour) and reset to 1 entry so the
  tracker re-learns cleanly; remove redundant same_hour_resets filter
- _default_utc_window: new helper to convert Berlin-local defaults to
  UTC respecting the current DST offset - single source of truth
- get_expected_window: use _default_utc_window so "default" confidence
  also returns correct UTC values, not Berlin-local hour as UTC
- get_next_reset_time: use _learned_window directly (learned and
  single_observation) so the proactive poll is never scheduled from the
  Berlin-local default hour treated as UTC; fall back to _default_utc_window
- ResetWindow.__str__: convert UTC hour to Berlin local for display
- to_dict: add data_version=2, drop serialized learned_window
- load_dict: remove inline migration (handled by config entry v10);
  fix duplicate initial_target parse; always re-derive learned_window
- DATA_VERSION = 2 class constant for versioned storage migration

quota_math.py:
- is_in_reset_safe_window: compare UTC hours instead of Berlin hours;
  when no explicit hour given, derive expected UTC hour from the
  Berlin-local default respecting the current DST offset

coordinator.py:
- async_setup: reschedule reset poll after loading stored tracker so
  the proactive poll fires at the correct learned time after a restart
  (previously scheduled in __init__ with an empty tracker)

migration.py / __init__.py / config_flow.py:
- _v10 (async): one-time migration of stored reset_tracker history from
  Berlin tz to UTC for existing users
- async_migrate_entry: await coroutine migration steps
- config entry VERSION bumped 9 -> 10

## [5.4.0](https://github.com/banter240/tado_hijack/compare/v5.3.0...v5.4.0) (2026-04-07)

### ✨ New Features

* feat(core): presence mode select, redundancy checker fix, version logging, and climate fixes

Replaces the binary away_mode switch with a three-option presence_mode
select entity, fixes false-positive redundancy drops that silently
blocked hot water and zone overlays, adds toggleable version prefixing
in logs, and restores auto_target_temperature for heating zones.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🏠 PRESENCE MODE SELECT ENTITY
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Replaces binary away_mode switch with select.tado_{home}_presence_mode:
- HOME: PUT presenceLock with homePresence=HOME
- AWAY: PUT presenceLock with homePresence=AWAY
- AUTO: DELETE presenceLock (restores Tado geofencing)

AUTO was previously inaccessible from HA, requiring manual API interaction
to restore automatic presence detection after a manual override.

Update automations targeting the old switch to use select.select_option:

  target:
    entity_id: select.tado_{home}_presence_mode
  data:
    option: home   # or: away / auto

Migration:
- Extracted all migration steps from __init__.py into helpers/migration.py;
  async_migrate_entry replaced with a simple loop over MIGRATION_STEPS.
- Migration v8 removes the legacy away_mode switch from the entity registry.
- Migration v9 re-runs the removal for installs where dev.1 already set
  VERSION=8, causing v8 to never execute.
- Config flow VERSION bumped to 9.
- Entity ID fix: was using bridge serial instead of home slug.

Note: restoring AUTO presence requires a Tado Auto-Assist subscription.
A persistent notification with the home name is shown if the API returns
HTTP 422 (Auto-Assist not available).

Inspired by PR #85 by laurensdehoorne.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🐛 REDUNDANCY CHECKER FIX
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Two-part fix for false-positive redundancy drops that silently blocked
hot water commands and zone overlay changes:

Part 1: Switch comparison source from optimistic cache to zone_states
(last polled device state). _execute_overlay_command sets optimistic
before queuing, so by batch time the optimistic cache already reflected
the target — every command was marked redundant and dropped.
- Add None guard for RESUME_SCHEDULE entries (zone_data=None).
- Fix (setting.get("temperature") or {}) to handle explicit
  temperature:null in HOT_WATER API responses.

Part 2: state_patcher mutates coordinator.data.zone_states in-place
before the command is queued, so zone_states also already reflected the
target by batch time. Use cmd.rollback_context (deep copy captured by
patch_zone_overlay before the optimistic patch) as comparison baseline.
A None rollback_context is treated as non-redundant so no commands are
silently dropped on patch failure.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🔍 VERSION LOGGING
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Adds TadoVersionFilter to logging_utils.py, applied via get_redacted_logger.
Every log line carries [vX.Y.Z] as prefix, making the running version
immediately visible in any log snippet.

Toggleable via Show Version in Logs in the advanced options section
(default: enabled). The startup log always includes the version explicitly
regardless of the toggle setting. Translations added for en and de.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🌡️ CLIMATE & SENSOR FIXES
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

- Restore auto_target_temperature attribute for heating zones: attribute
  was only present on TadoAirConditioning since TadoHeating was split off
  as its own class. Moved to TadoClimateEntity base so all zone types with
  AUTO mode expose it.
- Add missing sensor and binary_sensor translations (scan_interval,
  fetch_extended_data, and others).
- Remove duplicate sensor definitions that caused unique ID conflicts.
- Enhance log redaction: redact inline email addresses and Home IDs in
  text messages (e.g. "home 12345").
- Replace magic HTTP status code numbers with named constants.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🔧 CI & TOOLING
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

- Upgrade GitHub Actions to Node.js 24 compatible versions:
  checkout@v5, setup-node@v5 (Node 22 LTS), codeql-action@v4, stale@v10.
- Fix lock workflow permissions.

## [5.3.0](https://github.com/banter240/tado_hijack/compare/v5.2.0...v5.3.0) (2026-04-03)

### ✨ New Features

* feat(tadox): sensor fixes, full diagnostics, and comprehensive documentation overhaul

This commit consolidates multiple critical fixes and feature expansions across the integration:

1. **Tado X Sensors & Fallbacks:**
   - Fixed missing temperature fallback by allowing Tado X to read
     `sensor_data_points.inside_temperature.value` from the cloud state via duck-typing.
   - Fixed heating power sensor displaying an `unknown` state by correctly reading
     the top-level `heatingPower` attribute from the Hops API response (Fixes #83).
   - Updated climate entity `current_temperature` property to support the same logic.

2. **Diagnostics Expansion:**
   - Exposed ALL configuration flow values as diagnostic sensors on the
     Internet Bridge device to ensure complete transparency of the active config
     (quota_safety_reserve, full_cloud_mode, fetch_extended_data, scan_interval,
     feature_dew_point, feature_mold_detection, outdoor_weather_entity,
     ventilation_ah_threshold, and call_jitter_enabled).

## [5.2.0](https://github.com/banter240/tado_hijack/compare/v5.1.0...v5.2.0) (2026-04-01)

### ✨ New Features

* feat(core): comprehensive indoor climate intelligence, meter reading service, and bug fixes

Introduces indoor climate intelligence with dynamic source selection,
a meter reading service for Tado Energy IQ, and a series of targeted
bug fixes across quota management, services, Tado X capability inference,
entity ID generation, and tooling alignment.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🌟 INDOOR CLIMATE INTELLIGENCE & SENSORS
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Advanced Climate Metrics:
- Added sensors for dew point, absolute humidity, and acute mold risk levels across all hardware generations.
- Implemented outdoor absolute humidity diagnostic sensor (g/m3).
- Centralized atmospheric physics into a shared module.

Dynamic Source Selection:
- Implemented per-zone Select entities to choose custom Temperature & Humidity sources.
- Robust 3-layer fallback system: User Select -> Climate Entity -> Cloud API.

Universal Support:
- Unified zone property access across Classic (v3) and Tado X via TadoUnifiedZone interface.
- Standardized climate entity capabilities.
- Updated binary sensor states to user-friendly Yes/No labels.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🛠️ METER READINGS & SERVICES
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Energy IQ Integration:
- Implemented `tado_hijack.add_meter_reading` service to upload meter readings to the Tado cloud (v3 Classic only).
- Patched upstream `tadoasync` meter readings endpoint to fix 403 Forbidden errors.
- Fixed timezone handling to use local HA time instead of UTC for correct day assignments.

Multi-Account Services:
- Fixed service registry bug where services from multiple config entries would
  overwrite each other, causing actions to only work for the last registered account.
- Updated services.yaml with corrected field definitions.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🐛 BUG FIXES
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Quota Management:
- Fixed progress_remaining exceeding 1.0 on fresh installs (initial target pushed to next day).
- Fixed budget collapse at day boundary where all consumed calls were misattributed
  as external usage, collapsing the polling budget before the actual quota reset.
- Introduced static initial_target to prevent runaway next reset target drift.
- Fixed calculate_remaining_polling_budget to derive polls_done from API values only,
  making the budget restart-proof and eliminating double-penalty on external calls.
- Fixed calculate_safety_reserve_interval to distribute over the full 3-hour safe
  window (was 1 hour, causing 3x too-frequent polling during the reset window).
- Fixed available_now to cap against effective_threshold instead of throttle_threshold.
- Fixed diagnostics user_so_far/user_excess: zone polls were incorrectly attributed
  as external user calls; now uses tracked poll counter.
- Fixed _update_learned_window: single_observation branch was unreachable dead code.
- Track actual polling calls in _polling_calls_today per fetch, reset on quota reset.

Coordinator & API:
- Improved error handling for transient API errors, falling back to last known
  good data to keep entities available.
- Fixed water heater target temperature hidden in AUTO mode for OpenTherm systems.
- Fixed away temperature never displaying or persisting correctly on startup.

Tado X:
- Infer INSIDE_TEMPERATURE_MEASUREMENT capability from device data when not
  explicitly set in API response, mirroring ha-tado-x behavior. (Fixes #79)

Entity IDs:
- Prevent double underscore in entity IDs (e.g. tado__refresh_presence) when
  the home name slugifies to an empty string. (Fixes #80)

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🔧 TOOLING
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

- Aligned CI, ruff target-version, and pyproject.toml with Python 3.13 (matches HA runtime).

## [5.1.0](https://github.com/banter240/tado_hijack/compare/v5.0.2...v5.1.0) (2026-03-13)

### ✨ New Features

* feat: extend bulk zone actions to AC zones, targeted manual_poll fetch, and water heater fix

feat(climate): extend bulk zone actions to include AC zones
resume_all, turn_off_all and boost_all previously only targeted HEATING
zones. AC zones (e.g. heat pumps) are now included in all bulk actions.
Zone type is resolved automatically per zone from metadata so the correct
overlay type is sent for both HEATING and AIR_CONDITIONING zones.
HOT_WATER zones remain excluded.

feat: targeted single-entity fetch for manual_poll
Extends manual_poll service with optional entity_id to allow targeted,
per-entity data refreshes instead of re-fetching all devices/zones:

- offsets: 1 API call for the specific device (vs. N devices)
- away_config: 1 API call for the specific zone (vs. N zones)
- capabilities: uses existing lazy cache, drops only that zone's entry
- bulk-only types (zone, metadata, presence, all): fall back to full refresh

DRY approach: _fetch_offsets/_fetch_away_config now delegate per-entry
work to _fetch_offset_for(serial) / _fetch_away_config_for(zone_id),
which are also the targeted fetch paths. EntityResolver gains
get_serial_from_entity() to resolve device entity → serial_no.

Usage:
  service: tado_hijack.manual_poll
  data:
    refresh_type: offsets
    entity_id: number.bedroom_temperature_offset   # optional

fix: add debug logging for bulk zone actions and fix water heater optimistic state

## [5.0.2](https://github.com/banter240/tado_hijack/compare/v5.0.1...v5.0.2) (2026-03-05)

### 🐛 Bug Fixes

* fix(climate): AC and hot water climate entities always created regardless of full_cloud_mode

⚠️ UPGRADING FROM v4.x? READ THIS:
- Entity unique_ids changed → all entities will be recreated. Delete and
  re-add the integration to avoid duplicates.
- Minimum Home Assistant version is now 2024.11.0.
- Generation selection (Classic V2/V3 or Tado X) is now required on setup.
- Existing installs are migrated automatically on first load.
See v5.0.0 and v5.0.1 release notes for full details.

full_cloud_mode should only gate HEATING climate entities since those zones
are handled by HomeKit/Matter when disabled. AC zones have no HomeKit support
and their climate entities must always be created.

- V2/V3 AC climate entities: always created
- V2/V3 HEATING climate entities: only when full_cloud_mode=True
- Tado X climate entities: only when full_cloud_mode=True (Matter handles otherwise)
- Hot Water: unaffected, handled by water_heater platform

Users on v5.0.x missing AC climate entities: reload the integration,
no reinstall required.

## [5.0.1](https://github.com/banter240/tado_hijack/compare/v5.0.0...v5.0.1) (2026-03-05)

### 🐛 Bug Fixes

* fix(config_flow): quota interval and safety reserve not persisted on save

Both values were extracted from the wrong section in _flatten_section_data,
causing them to silently reset to defaults on reopen. Also fixes a float
cast issue for safety reserve and updates mypy hook to python3.14.


### 📚 Documentation

* docs(core): upgrade notice for v5.0.0 breaking changes

For users upgrading from v4.x directly to v5.0.1: v5.0.0 introduced
breaking changes that require attention before upgrading.

⚠️ IMPORTANT — READ BEFORE UPGRADING FROM v4.x
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Entity unique_id format changed:
- Old: {entry_id}_{suffix}
- New: {entry_id}_zone_{zone_id}_{suffix}
- Effect: ALL entities will be recreated on first start after upgrade
- Action: Delete and re-add the integration to avoid duplicate entities

Minimum Home Assistant version: 2024.11.0 (required for Matter support)

New mandatory setup step:
- Generation selection is now required during initial config
- Choose "Tado V2/V3 (Classic API)" or "Tado X (Matter Bridge)"
- Existing installs will be migrated automatically on first load

See full v5.0.0 release notes for details on new features (Tado X support,
V2 bridge, full cloud mode, multi-account, redundancy suppression).

* docs(quota): document adaptive reset window learning (shipped in v5.0.0)

This feature was included in v5.0.0 but omitted from the release notes.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🧠 ADAPTIVE QUOTA RESET WINDOW LEARNING
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Tado's daily API quota does not reset at a fixed time — the exact hour varies
per user account (observed: 7:30, 12:04, 14:xx, etc.). The integration now
learns your specific reset schedule automatically.

How it works (helpers/reset_window_tracker.py):
- Every detected quota reset is recorded with its timestamp
- Timestamps are normalized to X:30 to group resets within the same hour
- After 2 consecutive resets at the same hour → pattern is adopted ("learned")
- Single observation → stored but not adopted (may be anomaly)
- No pattern yet → fallback to default window (12:30)

Quota budget is then distributed relative to the learned reset time:
- Planning horizon: always minimum 20h ahead (conservative)
- Safety reserve: adaptively spread across the reset window
- Result: fewer wasted calls at end-of-day, smoother polling across 24h

Exposed via sensors (definitions.py):
- quota_reset_last: Last observed reset time
- quota_reset_next: Next expected reset time
- quota_reset_expected_window: Learned or default window
- quota_reset_pattern_confidence: "learned" / "single_observation" / "default"
- quota_reset_history_count: Number of resets in history (max 5)

State is persisted across HA restarts via helpers/storage.py.

## [5.0.0](https://github.com/banter240/tado_hijack/compare/v4.3.0...v5.0.0) (2026-03-04)

### ⚠ BREAKING CHANGES

* **core:** Multiple breaking changes for migration:
- Entity unique_ids now include config entry_id AND zone_id prefix for multi-account support (format: {entry_id}_zone_{zone_id}_{suffix}). Entities will be recreated on upgrade. Recommended: Delete and re-add the integration to avoid duplicates.
- Minimum Home Assistant version is now 2024.11.0 for Matter support.

This release introduces complete Tado X support with Matter integration, V2 bridge compatibility, optional full cloud mode for all generations, enhanced multi-account support, and a modular generation-based architecture.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🌟 TADO X GENERATION SUPPORT (IB02 BRIDGE X)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Complete Tado X Integration:
- Full support for Tado X hardware via hops.tado.com API
- Custom TadoXApi client (lib/tadox_api.py) with OAuth token reuse from tadoasync
- Pydantic models for type safety: TadoXZoneState, TadoXDevice, TadoXRoom
- Matter device integration and automatic room-to-entity mapping
- Generation-aware entity filtering and capabilities detection
- Duck-typed compatibility with V3 models via UnifiedTadoData container
- Quick Actions (boost/off/resume) work with both Classic and Tado X

Generation-Specific Handlers:
- helpers/tadox/: Complete Tado X handler module (mapper, executor, action_provider, parsers, discovery)

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🏗️ V2 BRIDGE SUPPORT & UNIFIED CLASSIC API
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

V2 Hardware Support:
- Added support for V2 Gateway bridges (GW) with ~20k API calls/day quota
- V2 and V3 consolidated into single GEN_CLASSIC constant (both use my.tado.com API)
- Only difference: V2 has no HomeKit, V3 has HomeKit support
- Backward compatibility migration for users upgrading from previous versions

Modular Architecture:
- helpers/tadov3/: Classic API handlers for V2 and V3 (mapper, executor, action_provider, parsers)
- Provider pattern: Generation-agnostic data fetching interface (UnifiedDataProvider)
- Executor pattern: Generation-specific command execution (executor_base.py, executor_unified.py)
- Clean separation: lib/ for API clients, helpers/tadov3|tadox/ for business logic

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
☁️ FULL CLOUD MODE (ALL GENERATIONS)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Optional Cloud-Polling Climate Entities:
- New Full Cloud Mode toggle in config flow (default: false)
- Creates climate entities via cloud polling instead of HomeKit/Matter
- Supported for ALL generations (V2/V3/X) with generation-aware entity creation
- New TadoHeating class for heating zones (classic heating control)
- V2/V3: Separate TadoHeating and TadoAirConditioning entities per zone type
- Tado X: Unified TadoAirConditioning entity per room (supports all HVAC modes)

Recommendations:
- ✅ V2 (GW): ONLY option for climate entities (~20k calls/day makes it viable)
- ⚠️ V3 (IB01/GW01): NOT recommended (1k calls/day reducing to 100, use HomeKit instead)
- ⚠️ Tado X (IB02): NOT recommended (1k calls/day reducing to 100, use Matter instead)

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
👥 ENHANCED MULTI-ACCOUNT SUPPORT
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Improved Entity Namespacing:
- Extended entity unique_id format to include zone_id: {entry_id}_zone_{zone_id}_{suffix}
- Previous format: {entry_id}_{suffix} (insufficient for multi-account with identical zone IDs)
- Prevents collisions when multiple accounts have zones with same ID
- Device identifiers now include zone context for proper grouping
- Enables multiple Tado homes in single Home Assistant instance without conflicts

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
⚙️ CONFIG FLOW: GENERATION SELECTION
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

New Setup Options:
- Generation selection: Classic (V2/V3) or Tado X (required during initial setup)
- Full Cloud Mode toggle for all generations (optional, default: false)
- fetch_extended_data toggle for initial poll optimization (optional, default: true)

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🛠️ DEVICE ENTITY RESOLUTION
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Enhanced Service Target Support:
- Services now accept device entities (battery, child_lock, connection, etc.) as entity_id
- Automatic zone lookup via device serial number extraction from unique_id
- Previous: Only zone entities (climate, switch, sensor) worked as entity_id
- Now: ANY Tado entity (including TRV/device entities) can be used as target
- Example: set_mode with entity_id=binary_sensor.trv_battery now automatically resolves to zone

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🔇 REDUNDANCY SUPPRESSION SYSTEM
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

API Quota Optimization:
- New redundancy checker (helpers/redundancy_checker.py)
- CONF_SUPPRESS_REDUNDANT_CALLS: Skip API calls when target state matches cached state
- CONF_SUPPRESS_REDUNDANT_BUTTONS: Also skip button actions when all zones already match target
- Saves quota on accidental double-clicks, repeated UI interactions, or automation retries
- Only sends API calls when actual change detected

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
⚙️ AUTO QUOTA: MINIMUM INTERVAL CONFIGURATION
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Configurable Minimum Polling Interval:
- MIN_AUTO_QUOTA_INTERVAL_S reduced from 20 to 5 seconds (absolute floor)
- DEFAULT_MIN_AUTO_QUOTA_INTERVAL_S remains at 20 seconds (recommended default)
- Users can now set more aggressive polling if needed (e.g., for testing or high-quota V2 bridges)
- Default remains safe at 20s to protect against accidental account throttling
- Range: 5s-12h (configurable in Advanced Settings)
- Proxy mode still enforces 120s minimum

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
📚 COMPREHENSIVE DOCUMENTATION
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

New Documentation:
- docs/ARCHITECTURE.md: Multi-generation system design with mermaid diagrams
- docs/FEATURES.md: Complete feature guide with generation comparison matrix

README Fixes:
- Corrected Full Cloud Mode documentation (supports all generations, not V2/V3 only)
- Fixed API quota history: 20k → 5k → 1k (with 100 planned next)
- Clarified Device Unification only works with HomeKit/V3 (Matter lacks serial numbers)
- Added generation comparison table (V2/V3/X feature matrix)
- Removed redundant explanations and consolidated quota mentions

### ✨ New Features

* feat(core): Tado X support, V2/V3 generation, full cloud mode, multi-account, and comprehensive overhaul


### 📚 Documentation

* docs(readme): reformat table of contents and add support section

## [4.3.0](https://github.com/banter240/tado_hijack/compare/v4.2.3...v4.3.0) (2026-02-23)

### ✨ New Features

* feat(entity): flexible entity_id configuration and zone sensor naming fix

**Zone Sensor Naming Fix:**
The naming logic for zone sensors was inconsistent (using 'home_id' instead of 'zone_name'). This commit aligns sensors with other zone entities (e.g., resulting in 'sensor.zone_name_humidity' instead of 'sensor.tado_home_name_zone_id_humidity').

**Note on Migration:**
Existing installations will likely retain the old 'sensor.tado_home_name_XX' IDs due to Home Assistant's Entity Registry persistence. To apply the new naming scheme, deleting and re-adding the integration is recommended.

**Entity ID Configuration:**
- Introduced '_entity_id_prefix' and '_entity_id_include_context' class attributes for fine-grained control.
- Bridge entities now use 'tado_ib' prefix and exclude serial numbers from entity_id.
- Simplified entity_id generation logic.

**Config Flow Improvements:**
- Consolidated multi-step config flow into single page.
- All settings now visible and editable in one view.

Affected entities: All zone-level sensors (humidity, heating_power, next_schedule_*, etc.)

## [4.2.3](https://github.com/banter240/tado_hijack/compare/v4.2.2...v4.2.3) (2026-02-23)

### 🐛 Bug Fixes

* fix(ci): enable full HACS brands validation

Removes the 'brands' ignore flag from the HACS validation workflow.

- This change is required to pass the strict validation checks for submitting the integration to the official HACS Default Store.
- Ensures all brand assets (logos, icons) are correctly verified.

## [4.2.2](https://github.com/banter240/tado_hijack/compare/v4.2.1...v4.2.2) (2026-02-07)

### 🐛 Bug Fixes

* fix(device): update child lock cache immediately to prevent reversion

Synchronously updates the local `devices_meta` cache when setting Child Lock.

- Prevents the switch entity from reverting to its old state during the next fast poll cycle (which uses cached metadata).
- Mirrors the fix applied to temperature offsets for device-level properties.

## [4.2.1](https://github.com/banter240/tado_hijack/compare/v4.2.0...v4.2.1) (2026-02-07)

### 🐛 Bug Fixes

* fix(offset): update cache immediately to prevent state reversion

Updates the internal `offsets_cache` synchronously when setting a new value.

- Prevents the entity from reverting to its old value during the next fast poll cycle (which relies on cached offsets).
- Ensures UI consistency between the optimistic update and the next full hardware sync.


### 📚 Documentation

* docs: refine debouncing documentation and reorder API usage notices

- Reordered README notices to prioritize high API usage explanation for better visibility.
- Updated 'Pending Command Tracking' and 'Debounced' descriptions to include button click interactions alongside sliders.
- Synchronized technical examples in DESIGN.md to reflect both UI button and slider interaction patterns.

## [4.2.0](https://github.com/banter240/tado_hijack/compare/v4.1.0...v4.2.0) (2026-02-03)

### ✨ New Features

* feat(core): Centralized entity architecture, advanced schedule metrics, and stabilized auto-quota management

This release introduces a major architectural leap, centralizing entity logic into a declarative system, enhancing schedule transparency through advanced metrics, and stabilizing the API quota management for both standard and proxy configurations.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🏗️ CENTRALIZED ENTITY ARCHITECTURE
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Unified Entity Definitions:
- Introduced `definitions.py` to centralize all entity metadata (sensors, binary_sensors, numbers, switches, select, buttons).
- Modular Setup Logic: New `entity_setup.py` handles platform-agnostic entity creation, significantly reducing code duplication across platform files.
- Declarative Mapping: Entities are now registered based on dynamic capability detection, ensuring a cleaner and more reliable integration footprint.
- Scoped Entity Factories: Dedicated helpers for Home, Zone, Device, and Bridge scopes (`create_home_sensor`, `create_zone_binary_sensor`, etc.).

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
⚡ ADVANCED SCHEDULE METRICS & SENSOR INTELLIGENCE
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Schedule Transparency:
- Next Schedule Change Monitoring: New sensors for tracking the timestamp, temperature, and mode of the next planned schedule event.
- Next Time Block Start: Diagnostic sensors for upcoming time block transitions.
- HVAC Action Precision: Improved parsing logic for heating power and AC activity states.

Enhanced Connectivity Monitoring:
- Bridge Connection Sensors: Detailed cloud connection status for Internet Bridges with compact unique IDs.
- Zone-Level Connectivity: Aggregated connectivity status for TRVs and thermostats within a zone.
- Battery State Tracking: Native binary sensors for device-level battery health monitoring.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🛡️ STABILIZED AUTO-QUOTA & POLLING
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Intelligent Interval Management:
- Configurable Minimum Floor: Introduced `min_interval_configured` to allow users to tune the floor of the adaptive polling system.
- Mode-Specific Minimums: Enforced safe floors (120s for Proxy, 20s for Standard) to prevent accidental API bans while maintaining maximum responsiveness.
- Budget-Aware Scaling: Polling intervals now proactively check budget availability for the minimum floor before attempting to scale up frequency.
- Interval Forensics: New sensors for `current_zone_interval`, `min_interval_configured`, and `min_interval_enforced` providing real-time visibility into the quota engine.

Refined Proxy Support:
- Proxy Url & Token Diagnostics: Enhanced visibility into proxy configuration with redacted token logging for security.
- Jitter Control: Dynamic jitter application when operating behind an API proxy to further reduce pattern-based detection.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🐛 CRITICAL FIXES & HARDENING
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Open Window Detection:
- Timeout Preservation: Fixed a regression where the OWD timeout was not correctly preserved or restored during configuration changes.
- Preserved state in seconds for higher accuracy during property updates.

Overlay & AC Hardening:
- Centralized Payload Construction: Consolidated all overlay logic into `build_overlay_data`, ensuring consistent validation and OpenTherm awareness.
- AC Setting Stability: Refined handling of AC-specific fields (swing, fan speed) to prevent invalid payloads on partial updates.
- Robust Error Handling: Enhanced redacted logging for API interaction forensics.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🔧 TECHNICAL IMPROVEMENTS
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
- Coordinator Decomposition: Refactored `coordinator.py` to leverage declarative definitions and centralized builders.
- Helper Consolidation: Cleaned up logic in `helpers/` directory for better maintainability.
- Translation Expansion: Added comprehensive German and English translation strings for all new diagnostic entities.
- Redacted Logging: Upgraded logging utils to ensure sensitive proxy tokens and API payloads are never leaked in plain text.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

## [4.1.0](https://github.com/banter240/tado_hijack/compare/v4.0.1...v4.1.0) (2026-01-31)

### ✨ New Features

* feat(quota): dynamic reset detection, safety throttle, and reconnect logic

This release introduces a more robust and adaptive API quota management system:

- Dynamic API Reset Detection: Monitors remaining quota percentage during a safe window (12-13h Berlin) to detect and adapt to Tado's variable reset times.
- Persistent Reconnect Logic: Reduced the recovery check interval to 15 minutes (THROTTLE_RECOVERY_INTERVAL_S) for faster service resumption after outages.
- Safety Throttle: Automatically enforces a 5-minute safety interval and logs warnings if the API reports invalid limit data (<= 0).
- Enhanced Documentation: Updated README and DESIGN.md to reflect the new architecture and the 3000-call Proxy bypass advantage.
- Internal Refactoring: Optimized reset logic and stabilized data structures for more reliable quota tracking.

## [4.0.1](https://github.com/banter240/tado_hijack/compare/v4.0.0...v4.0.1) (2026-01-31)

### 🐛 Bug Fixes

* fix(core): proxy URL deletion, AttributeError fix

Proxy URL Deletion Fix:
- Changed from 'default' to 'suggested_value' in config schema (config_flow.py)
- Allows users to properly clear/delete the proxy URL field in settings
- Previously, 'default' would revert to old value when field was cleared
- Added explicit None handling in async_step_advanced and _async_finish_flow

AttributeError Protection:
- Added getattr() in supports_temperature() for non-OpenTherm systems (coordinator.py)
- Prevents crash: "AttributeError: 'types.SimpleNamespace' object has no attribute 'temperatures'"
- Enables dummy zones without temperature capabilities to work correctly

Hot Water Improvements:
- Added parse_schedule_temperature() helper for consistent parsing (parsers.py)
- Fixed auto_target_temperature to return null instead of omitting attribute (water_heater.py)
- Improves UI consistency when schedule is OFF

All functional logic remains unchanged.

## [4.0.0](https://github.com/banter240/tado_hijack/compare/v3.0.0...v4.0.0) (2026-01-31)

### ⚠ BREAKING CHANGES

* **core:** Architectural overhaul with Hot Water and AC Pro support. Removal of legacy climate entities for hot water zones.

### ✨ New Features

* feat(core): Complete architectural overhaul with Hot Water, AC Pro, Zero-Waste optimization and robust state management

This major release represents a complete architectural transformation of the Tado Hijack integration, implementing production-grade features for hot water control, air conditioning management, intelligent API quota optimization, and bulletproof state handling. The update consolidates 12 development releases and recent OpenTherm enhancements into a stable, thoroughly tested RC candidate.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🔥 HOT WATER & AIR CONDITIONING (Native Support)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Hot Water Entity & OpenTherm Support:
- Native water_heater entity with ON/OFF/AUTO operation modes.
- Dynamic Temperature Control: Automatically detects whether the underlying hardware supports OpenTherm temperature control.
- Adaptive UI: Automatically hides the temperature control UI in Home Assistant for non-OpenTherm (on/off) systems to prevent invalid user inputs.
- Precision Control: Enables precise temperature selection for supported OpenTherm configurations.
- Auto Target Temperature: Introduced 'auto_target_temperature' attribute to provide visibility into the active schedule's setpoint while in AUTO mode.
- Integer temperature steps (1.0°C minimum) aligned with Tado API constraints.
- State Memory Mixin for persistent temperature restoration across HA restarts.
- Boiler load monitoring sensor for energy tracking.
- Optimistic state management preventing instant mode reversion.

Air Conditioning Pro Features:
- Advanced climate entity with full HVAC mode support (COOL/HEAT/DRY/FAN/AUTO).
- Fan speed control (AUTO/HIGH/MIDDLE/LOW) with capability-driven options.
- Vertical/Horizontal swing control via dedicated select entities.
- AC Light control switch.
- Physical mode preservation during AUTO mode operations.
- Optimistic AC mode tracking to prevent stale state resets.
- Mode-aware validation (FAN/DRY modes don't require temperature).
- Schedule Transparency: Added 'auto_target_temperature' attribute to see active schedule setpoints in AUTO mode.

Climate Entity Hardening:
- Centralized TadoStateMemoryMixin for reliable state restoration.
- Memory attributes with 'last_' prefix for visibility in state machine.
- Robust temperature fallback chain (optimistic > current > capabilities > defaults).
- Activity parsing prioritizes state.setting.power for accurate HVAC action reporting.
- Capability-based temperature support detection for Hot Water zones.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
⚡ ZERO-WASTE ARCHITECTURE (Extreme API Optimization)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Auto API Quota System:
- Adaptive polling based on daily quota consumption (configurable 50-95%).
- Real-time interval adjustment using remaining quota and time-until-reset.
- Weighted interval calculation accounting for economy windows.
- Automatic quota reset detection with scheduled refresh at midnight UTC.
- Throttle protection with configurable threshold (pauses polling when quota low).
- Background cost reservation for offset/presence/slow polling.
- Minimum interval enforcement (45s standard, 120s for proxy setups).

Extreme Batching & Command Merging:
- Bulk overlay API for multi-zone operations (boost/off/timer services).
- Intelligent command merger consolidates duplicate zone commands.
- Debounced command queue (5s default) batches rapid user interactions.
- Zone-level rollback contexts for failed command recovery.
- Per-command-type field protection during pending operations.

Polling Track Isolation:
- Independent fast/medium/slow/presence polling tracks.
- Zone states: Fast track (scan_interval, default 30min).
- Presence: Configurable track (default 12h).
- Metadata (zones/devices): Slow track (default 24h).
- Temperature offsets: Medium track (on-demand + configurable interval).
- Away configurations: Lazy fetch on first access per session.
- Capabilities: Cached on metadata fetch, lazy refresh on miss.

Economy Window Logic:
- Time-based polling reduction (e.g., 0-polling during sleep hours).
- Dynamic interval switching when entering/exiting economy window.
- Integration with Auto Quota for weighted cost distribution.
- Configurable start/end times with cross-midnight support.
- Switch entity to enable/disable reduced polling logic in real-time.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🛡️ STATE INTEGRITY & CONCURRENCY (Toggle Revert Fixes)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Pre-API Validation & Hardware Guardrails:
- TadoOverlayValidator intercepts malformed payloads before API submission.
- OpenTherm Awareness: Validation logic now explicitly checks hardware support before allowing temperature-based overlay requests.
- Zone-type-specific rules (HEATING/HOT_WATER/AIR_CONDITIONING).
- Temperature structure validation (checks for nested 'celsius' field).
- Mode-dependent validation (AC COOL/HEAT require temp, FAN/DRY don't).
- Enhanced error logging with full redacted payload details for forensics.
- API quota preservation by catching 422 errors before transmission.

Pending Command Tracking & Field Locking:
- TadoApiManager tracks in-flight command keys in thread-safe set.
- Dynamic field protection based on command type (not hardcoded).
- Selective state merging: update sensors, protect overlay/setting fields.
- Command-key-to-field mapping (zone_* protects overlay, presence protects presence).
- Data race prevention: polls skip protected fields until command completes.
- Granular protection per zone (no global locks).

Optimistic State Management:
- Comprehensive OptimisticManager tracks overlay/power/temperature/mode/swing.
- State clearing strategy: overlay=False clears all, overlay=True preserves existing.
- TTL-based expiration (5s default) prevents stale optimistic values.
- Rollback support on command failure with stored contexts.
- Zone/Device/Home scope isolation for independent state tracking.
- Swing and fan speed optimistic tracking for immediate UI feedback.

State Patching & Restoration:
- patch_zone_overlay() creates rollback contexts before API calls.
- patch_zone_resume() captures overlay state before schedule resume.
- Centralized restoration architecture in TadoStateMemoryMixin.
- Prevents data loss from failed API operations.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🏗️ ARCHITECTURAL IMPROVEMENTS
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Manager Decomposition:
- TadoDataManager: Polling, caching, metadata (zones/devices/capabilities).
- TadoApiManager: Command queue, debouncing, execution, rollback.
- OptimisticManager: UI state orchestration, TTL tracking.
- PropertyManager: Device/zone property setters (child lock, offset, dazzle, etc.).
- AuthManager: Token refresh, user info caching.
- RateLimitManager: Header parsing, throttle detection, quota tracking.
- EntityResolver: Entity ID → Zone ID mapping (HomeKit + Hijack entities).
- EventHandler: Home Assistant event subscriptions (state changes, resume, etc.).

Helper Modules:
- overlay_builder.py: Centralized overlay payload construction.
- overlay_validator.py: Pre-API validation logic.
- state_patcher.py: Rollback context creation.
- discovery.py: Zone/device discovery with type filtering.
- parsers.py: HVAC mode/action parsing with fallback chains.
- quota_math.py: Quota calculations, reset time, weighted intervals.
- command_merger.py: Duplicate command detection and merging.
- logging_utils.py: Redacted logger for sensitive data protection.

Entity Enhancements:
- TadoOptimisticMixin: Resolve optimistic > actual state.
- TadoStateMemoryMixin: RestoreEntity wrapper with auto-persistence.
- TadoZoneEntity/TadoDeviceEntity: Base classes with device info, names, icons.
- Unique ID stability across entity migrations.

Configuration Flow:
- API Proxy URL support (skip Tado Cloud auth if proxy configured).
- Auto API Quota Percent selector (50-95%).
- Throttle threshold configuration.
- Reduced polling window (start/end time, interval).
- Debounce time configuration.
- Polling interval controls (zone/presence/offset/slow).
- Debug logging toggle.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🔌 CONNECTIVITY & DIAGNOSTICS
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Connectivity Sensors:
- Internet Bridge connectivity status (per IB device).
- Zone connectivity status (per TRV/thermostat/valve).
- Battery-powered device monitoring.
- Device-level diagnostics attributes.

Enhanced Diagnostics:
- Current API quota status (limit/remaining/reset time).
- Polling cost breakdown (zones/presence/offset/slow).
- Active economy window detection.
- Command queue status.
- Optimistic state snapshot.
- Rate limit headers.
- Configuration dump (redacted secrets).

Expert Sensors:
- API quota remaining sensor with auto-update on each poll.
- API status sensor (OK/Throttled/Limited).
- Polling interval sensor (current calculated interval).
- Next quota reset timestamp sensor.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🎮 SERVICES & AUTOMATION
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Standardized Services:
- set_climate_timer: Multi-zone overlay with duration/mode/temperature.
- set_presence: Home/Away with optimistic toggle.
- resume_all_schedules: Bulk resume for all heating zones.
- turn_off_all_zones: Emergency off for all heating zones.
- boost_all_zones: Quick 25°C boost for all zones.
- set_temperature_offset: Per-device calibration (-10 to +10°C).
- set_away_temperature: Per-zone away mode temperature.
- identify_device: Physical device identification (LED blink).

Service Validation:
- Target selector for entity/device/area.
- Temperature range validation.
- Duration limits (5-1440 minutes).
- Mode whitelisting per service.

Buttons:
- Resume schedule (per zone).
- Identify device (per device).
- Refresh data (manual poll trigger).

Switches:
- Early Start (per zone).
- Open Window Detection (per zone).
- Dazzle Mode (per zone).
- Child Lock (per device).
- Polling Active (global polling master switch).
- Reduced Polling Active (economy window toggle).

Selects:
- Fan Speed (AC zones).
- Vertical Swing (AC zones).
- Horizontal Swing (AC zones).

Numbers:
- Away Temperature (per zone, 5-25°C).
- Temperature Offset (per device, -9.9 to +9.9°C, 0.1°C step).

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🧪 DEVELOPMENT TOOLING
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Dummy Simulation Environment:
- TadoDummyHandler for hardware-free testing (Hot Water + AC zones).
- Stateful dummy zone simulation (remembers temp/mode/power changes).
- API command interception (prevents illegal calls for dummy zones).
- Metadata injection (zones 998=AC, 999=Hot Water with mock devices).
- Activity simulation (AC dummy calculates power based on temp differential).
- Environment variable activation (TADO_ENABLE_DUMMIES=true).
- Marked with [DUMMY_HOOK] tags for easy identification and removal.
- Hardcoded False in const.py for production safety (no UI toggle).

Local Validation:
- scripts/local_hacs_validate.py for HACS compliance testing.
- hassfest integration via pyproject.toml.
- Pre-commit hooks for linting (ruff, mypy).
- GitHub Actions for automated PR checks.

Development Documentation:
- docs/DEVELOPMENT.md with comprehensive setup instructions and coding standards.
- docs/DESIGN.md with architectural decisions, rationale, and usage examples.
- State management diagrams and polling strategy documentation.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🐛 CRITICAL FIXES
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Toggle Revert Resolution:
- Fixed race condition where poll overwrites pending overlay changes.
- Implemented robust field-locking mechanism that prevents background polling from overwriting UI changes before they are confirmed by the API.
- Implemented selective merge: update sensors, protect overlay fields.
- Dynamic field protection prevents hardcoded field lists.

Hot Water Stability:
- Resolved 422 errors on AUTO→HEAT transitions (temperature fallback chain).
- Fixed instant OFF reversion when resuming schedule.
- Enforced integer temperature steps for API compatibility.

AC Mode Preservation:
- Fixed stale mode data causing API rejections.
- Physical mode (COOL/HEAT/DRY/FAN) now persists during AUTO operations.
- Optimistic AC mode tracking prevents mode resets on setting changes.

Initialization Gaps:
- Resolved missing state on first HA start (cold boot scenario).
- Fixed sensor data unavailability during startup phase.
- Ensured zone_states populate before entity registration.

API Error Handling:
- Enhanced error logs with payload details for forensic analysis.
- Graceful degradation on API failures (retry with exponential backoff).
- Rollback on command failure restores previous state.

Temperature Offset:
- Fixed offset sensor showing "Unknown" on startup.
- Lazy fetch on demand prevents unnecessary API calls.
- Cached offsets persist across integration reloads.

Proxy Authentication:
- Support for tado-api-proxy authentication bypass.
- Configurable proxy URL in config flow.
- Skip OAuth when proxy detected.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🔄 MIGRATION & BREAKING CHANGES
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

Config Entry Migration (Version 6):
- Auto-migration from v5 with default value population.
- New config keys: auto_api_quota_percent, reduced_polling_*, jitter_percent.
- Backwards-compatible fallbacks for missing keys.
- Migration runs silently on integration load.

Entity ID Changes:
- Internet Bridge sensors: Compact ID format (ib123 instead of ib-01-23-45-67).
- Unique ID stability ensures no entity duplication.
- Device info consolidation for cleaner device registry.

Removed Features:
- Old climate entities (replaced by split climate + water_heater).
- Manual quota calculation (replaced by Auto API Quota).
- Hardcoded polling intervals (replaced by adaptive system).

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
✨ QUALITY OF LIFE
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

User Experience:
- Instant UI feedback via optimistic state (no toggle revert delay).
- Reduced API calls = faster quota preservation.
- Economy window allows zero-polling during sleep hours.
- Automatic mode for quota management (set-and-forget).
- Clear diagnostic sensors for troubleshooting.

Performance:
- 9108 lines of new code, 1022 lines removed (net +8086)
- Consolidated architectural overhaul into production-ready release.
- Thoroughly tested across extensive development cycle.
- Zero API waste with intelligent batching and caching.

Developer Experience:
- Modular manager architecture (easy to extend).
- Dummy zones for hardware-free testing.
- Comprehensive logging with redaction.
- Design documentation for future contributors.
- Marked dummy code with [DUMMY_HOOK] for easy cleanup.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

BREAKING CHANGES:
- Config entry migration required (auto-applied on load).
- Old climate entities removed (replaced by water_heater for hot water).
- Entity IDs for Internet Bridges changed to compact format.

UPGRADE NOTES:
- Recommended to review Auto API Quota settings in config.
- Check reduced polling window if using economy mode.
- Verify hot water zones appear as water_heater entities.
- Update automations referencing old climate entity IDs.

CREDITS:
This release represents an intense week of architectural work, forensic debugging, and real-world testing. Special thanks to @krisswiltshire30 for the collaboration and to the community members who helped test and validate the hot water entity. Your patience and detailed bug reports made this release possible.

## [3.0.0](https://github.com/banter240/tado_hijack/compare/v2.0.0...v3.0.0) (2026-01-20)

### ⚠ BREAKING CHANGES

* **offset:** The 'sensor.temperature_offset' entities have been replaced by 'number.temperature_offset' to enable write access.

### ✨ New Features

* feat(offset): implement bi-directional temperature offset control

- Architecture: Integrated set_temperature_offset directly into TadoHijackClient (Inheritance over Monkeypatching).
- Controls: Replaced legacy read-only offset sensors with interactive 'number' entities (-10.0 to +10.0 in 0.1 steps).
- UI: Configured entities in BOX mode for direct numeric input and added full English/German translations.
- UX: Integrated with OptimisticManager and ApiManager for flicker-free, debounced (5s) API execution.
- Reliability: Implemented RestoreEntity support to preserve calibration states across Home Assistant restarts.
- Quality: Resolved mypy static analysis errors and optimized setup logic via Sourcery/Ruff.
- Docs: Updated documentation and removed redundant API information.

## [2.0.0](https://github.com/banter240/tado_hijack/compare/v1.1.0...v2.0.0) (2026-01-20)

### ⚠ BREAKING CHANGES

* **core:** Complete architecture overhaul. Entities have been renamed and regrouped. Config flow and polling logic updated.

### ✨ New Features

* feat(core): architecture overhaul - smart batching, inheritance, homekit linking & controls

- Architecture: Migrated from monkey-patching to a clean inheritance model (TadoHijackClient).
- Device Mapping: Entities (Battery, Offset, Child Lock) are now mapped to physical devices (Valves) instead of Zones.
- HomeKit Linking: Automatically detects and links entities to existing HomeKit devices via Serial Number match.
- Smart Batching: Advanced TadoApiManager with CommandMerger logic merges multiple rapid commands into single Bulk API calls.
- Controls: Added Child Lock (Switch), Boost All Zones (Button), Turn Off All Zones (Button).
- Security: Implemented centralized, strict PII redaction (TadoRedactionFilter) for logs (strings & objects).
- Performance: Decoupled RateLimitManager, reduced default polling to 30m, and added configurable debounce (default 5s).
- Logic: Centralized OptimisticManager, TadoRequestHandler, AuthManager, and CommandMerger for robust and modular API handling.
- Documentation: Complete README overhaul with better structure and detailed API consumption table.

## [1.1.0](https://github.com/banter240/tado_hijack/compare/v1.0.0...v1.1.0) (2026-01-17)

### ✨ New Features

* feat: add temperature offset sensors, throttled mode, and config improvements

FEATURES:
- Temperature offset sensor per device (1 API call per valve)
- Offset polling interval config (0 = disabled, only on manual poll)
- Throttled mode with configurable threshold
- API status sensor (connected/throttled/rate_limited)
- Manual poll and resume all schedules buttons with trailing debounce

FIXES:
- Options flow bug fixed (settings now persist correctly)
- Offset sensors now grouped under Zone device (like battery)
- Improved timeout message with API rate limit reset info (12:00 CET)

DOCS:
- Updated README with new features and per-valve API cost warning
- Clarified Matter is not supported (waiting for official HA Tado integration)
- Removed hardcoded rate limit references (varies month to month)

## 1.0.0 (2026-01-17)

### ✨ New Features

* feat: initial release of Tado Hijack

- API quota monitoring via passive header interception
- Home/Away presence control with debouncing
- Per-zone auto mode switches
- Battery health binary sensors
- Dual-track polling (fast hourly, slow daily)
- Monkey-patching for tadoasync null handling
- OAuth device flow authentication
- English and German translations

# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.0] - 2026-01-17

### Added

- Initial release of Tado Hijack integration
- **API Quota Monitoring**: Real-time tracking of Tado API rate limits via passive header interception
- **Presence Control**: Home/Away switch with intelligent debouncing
- **Zone Auto Mode**: Per-zone switches to toggle between smart schedule and manual override
- **Battery Monitoring**: Binary sensors for device battery health
- **Dual-Track Polling**: Configurable fast (hourly) and slow (daily) polling intervals
- **Sequential API Worker**: Background queue prevents API flooding
- **Monkey-patching**: Fixes `nextTimeBlock: null` deserialization bug in tadoasync library
- **Services**: `manual_poll` and `resume_all_schedules` for automation integration
- **Translations**: English and German language support
- **OAuth Device Flow**: Secure authentication without storing credentials
