# Features

What Tado Hijack does, checked against `custom_components/tado_hijack/`. The front door, including service examples, is `README.md`.

One home is one generation. **Classic** is the V2 gateway (`GW`) and the V3 bridges (`IB01`, `GW01`), with HomeKit on V3. **Tado X** is Bridge X (`IB02`) and Wireless Receiver X (`PR04`), with Matter. `TR04` uses the same Wireless Receiver X name and is a room device, not a setup bridge.

---

## Local control and the cloud

Turn off the official Home Assistant Tado integration. It polls the same account. Hijack replaces it. V3 still needs the HomeKit Device integration, with the Tado bridge paired. Tado X still needs Matter.

The heating climate is created there. The entities are on the Hijack device. Do not remove the Tado HomeKit or Matter integration. Remove it and the clone is gone. Hijack does not send an ordinary local temperature change to Tado. HomeKit and Matter have no auto mode. The clone adds `auto` when the cloud climate for that zone can resume onto its plan. The cached week is not required. `auto` resumes through Hijack, including the offline hold, and the cached week is only the local fallback inside that resume. It is not sent to the source climate. Heat, off, and a temperature still go to the HomeKit or Matter climate. When the source climate reports no action, as a Tado X Wireless Temperature Sensor does over Matter, the clone shows the action from the zone poll: heating while the zone heating power is above 0, idle at 0, and off while the zone is off. Stale room states, an unknown source, and air conditioning show no action.

When a heating zone resumes, and that zone's weekly plan is already cached, each linked HomeKit or Matter climate that is reachable is set to the block covering now. Off turns it off. Heat sets that temperature. An empty plan, a gap in the plan, an open window, full cloud mode, and an unavailable or unknown climate do not write. The local write is not a Tado call. A zone with no linked climate resumes on the cloud at once. A linked HomeKit or Matter climate resumes after the home number `linked_resume_delay` (default 120 seconds, `0` resumes at once), and once more if that same setpoint comes back as a manual overlay. The bridge uploads the local setpoint after the resume and would otherwise leave the zone manual. Hot water does not wait. Later blocks still come from the cloud.

Child lock, offset, battery, and connection are on the Hijack device too. Attach puts those on the HomeKit or Matter TRV instead, and the clone stays off. Zone entities stay on the Hijack zone device.

Full cloud mode (default off) creates a Hijack heating climate for classic heating zones, and a heating climate for every Tado X room. Classic air conditioning is created either way. The Tado X climate entity uses `off`, `heat`, and `auto`. It has no fan and no swing. `async_set_ac_setting` on Tado X does nothing.

Matter, on the surveyed Smart Thermostat X ([matter-survey.org](https://matter-survey.org/device/tado-smart-thermostat-x-4942-2), vendor 4942, product 2, 4 October 2026), implements heating and humidity. Cooling, occupancy, and weekly schedules are not implemented.

---

## Quota

The budget is `RateLimit-Policy` (`q=`) and `RateLimit` (`r=`), parsed in `helpers/parsers.py`. Classic headers arrive with those names. Hops sends them in lowercase; the client title-cases them before the same parser. One `RateLimitManager` reads both. There is no second Hops quota tracker, and the code does not read `x-ratelimit-*`.

Until a header arrives, remaining is the guess `100` and the limit is `0`.

`API_QUOTA_STANDARD` (`1000`) is used once: the first full poll runs only when the header limit is at least 1000. `API_QUOTA_PROXY` (`3000`) is never read. A proxy URL does not select a built-in allowance. It raises the minimum automatic interval to 120 seconds (otherwise the floor is 5 seconds, default configured minimum 20) and it is the only mode that applies jitter.

Published numbers, so a header has a source — see [QUOTA_100.md](QUOTA_100.md) (Tado help center 27 January 2026 and r/tado 26 May 2026, links there).

The integration does not switch behavior between those figures. When `q=` changes, the interval changes. A counted 100-call day, and the settings that keep it inside the header, are in [QUOTA_100.md](QUOTA_100.md).

### How the interval is chosen

Order in the coordinator: unknown limit, then throttle, then the economy window if it is enabled, then auto quota.

- Unknown limit (`limit <= 0`): at least the base scan interval (default 1800 seconds) and at least 300 seconds.
- Throttle: remaining below `throttle_threshold` (default 20). Threshold `0` never throttles. Status is `rate_limited` at remaining 0, `throttled` while still above 0, otherwise `connected`. With "pause when throttled" off, the interval is 900 seconds. With it on, non-forced polls are skipped and the wait is at least 900 seconds or the time until reset.
- Economy window: off by default, 22:00–07:00 local, interval 3600 seconds. Interval `0` skips the poll inside the window. While the window is on, the night interval is used in those hours and the remaining budget is spread over the other hours. With the window off there is no daytime/night split.
- Auto quota at `0` keeps the base scan interval. The default is 80% of the usable budget.

Usable budget is `(limit − background over 24 h − threshold)`, scaled by the percent, then reduced by inferred use outside this integration, by background calls still to come, and by the safety reserve (default 2). The zone poll is counted as 1 call when spacing the day. Background is presence (default every 12 h), a slow poll every 24 h, and classic offset GETs when that interval is above 0 (default 0). When the plan switch is on, plans older than `plan_refresh_max_age_s` are reserved on the day they are due. The default is 0, so every reset refetches every zone. A fresh plan inside a higher age reserves nothing. Classic uses a second call only while the active timetable is not cached yet. That fetch is off by default. The slow-poll estimate is 2 for both generations. Classic capabilities are stored. A full refetch follows `capabilities_refresh_interval`, checked on the hardware sync. The default is 86400s, the same as that sync. 0 refetches only a zone with no cache. The reserve is one GET per zone per that interval. The Tado X fetch itself is one `roomsAndDevices`. Classic slow poll is `GET /zones` and `GET /devices`. Tado X has no capabilities call. Offset calibration reserves one write per linked measuring device for `on_reset` and for `threshold`, and one write per clock slot for an hour interval. Each zone uses its own mode. Classic early start is not part of that reserve: the switch state is kept, and a GET runs only when that state is unknown or a full refresh asks for it. Boiler-driver reads are outside that reserve and off by default. A Tado X home is not read. With the option on, one list runs once per setup on a classic home, and a control read per heating zone runs only when that list has two or more drivers.

A reset is remaining going up to at least 80% of the limit. The first sample is not a reset. Learning intersects each day's observation window — from the last header read that still saw the old quota through the reset detection — as minutes of the day; two entries sharing a minute confirm the pattern (five are stored). Until then the expected time is 11:30 UTC. The window sensor prints that instant in the Home Assistant time zone. A learned window takes the hour of the intersected overlap's midpoint, stored at :00 or :30, so it can shift slightly as the overlap tightens across days. The safety reserve is spread across the three hours centered on that UTC hour.

`_polling_calls_today` and the last remaining value persist across Home Assistant restarts, so the interval calculation starts correctly and a reset that happened while HA was down is caught against the stored baseline.

An experimental "Simulated Daily Limit" option pretends the limit is lower than the headers say, for testing throttle behavior on an account with quota to spare. Consumed calls still come from the real headers, so a real reset refills the simulated budget too; a value above the real limit is clamped down to it. Defaults to 0 (off). The configured value is the diagnostic sensor on the home device, which classic attaches to the Internet Bridge. The API limit sensor shows the clamped effective limit. Reset detection and the reset window sensors always read the real quota headers, so learning tracks the account's true reset even while the limit is simulated; the simulation only shapes the polling budget, so poll-rhythm and reset sensors can legitimately disagree while it is active.

### What a poll fetches

Room state when the interval is due. On Tado X that includes the hot-water programmer, unless a previous response said it is missing or not controllable; that result is cached and later polls skip the GET.

Presence, metadata, and (classic, interval > 0) offsets run on their own clocks. Away configuration and the active timetable do not. The weekly plan stays out of the periodic poll. With the reset fetch on, a plan is fetched after the quota reset when it is missing or older than `plan_refresh_max_age_s` (default 0, so every reset). A younger plan is left alone. A button or `manual_poll` still fetches these on demand. Tado X skips offsets, away, and capabilities. A timetable refresh on Tado X returns immediately.

`manual_poll` types: `all`, `zone`, `metadata`, `offsets`, `away`, `capabilities`, `presence`, `timetable`, `schedule`. An `entity_id` limits offsets, away, timetable, schedule, and capabilities to that zone. `all`, `zone`, `metadata`, and `presence` still refresh the wider track. No config entry means every Hijack home.

A failed poll is not retried. On HTTP 429 the `Retry-After` header is honored — clamped to 30 seconds through 24 hours, with the 15 minute recovery interval when it is missing or invalid — the budget is treated as empty, and the next poll waits out that delay instead of hammering the endpoint.

---

## Batching

Debounce defaults to 5 seconds (minimum 1). A new command rearms the timer. The same queue key keeps the latest command, except `flow_temp`, where max flow temperature and auto-adaptation are merged onto one body. After a key is taken, the worker waits 1 second and drains the queue.

Classic heating, air conditioning, and hot-water **overlays** in one batch share `POST /homes/{id}/overlay`. Heating and air-conditioning **resumes** share `DELETE /homes/{id}/overlay?rooms=`. A hot-water resume cannot use that DELETE; it is `DELETE /homes/{id}/zones/{zone}/overlay` per zone. `set_hot_water_zone_overlay` (PUT per zone) has no caller.

Tado X sends `POST quickActions/resumeSchedule`, `boost`, or `allOff` when the batch is an explicit quick action, or when it contains every active heating room and nothing else (all resume, all off, or all boost at 25°C within 0.1°C). Any other room is `POST rooms/{id}/manualControl` or `DELETE rooms/{id}/manualControl`. There is no multi-room manual control. Hot water is not part of that batch. It is an immediate `POST programmer/domesticHotWater/resumeSchedule` or `POST .../boost` with `{"boost":"ON"|"OFF"}`.

Not in the overlay call, on either generation: schedules (one HTTP per day slot), timetable switches, presence (`presenceLock` on the classic v2 API, including for a Tado X home), meter readings (Energy IQ `POST homes/{id}/meterReadings`), identify, dazzle, early start, away temperature, and open-window configuration. Classic offsets are queued PUTs, one per serial. Tado X offset writes from the number and from calibration PATCH immediately and do not join the child-lock fusion. A child lock and a **queued** offset on the same Tado X device can share one PATCH.

`refresh_after` on a queued room command ignores the global "refresh after resume" option. That extra poll runs for `auto` only when the zone is air conditioning or classic hot water. A classic duration schedules it at expiry; on classic, a timer write with `refresh_after` also shares a zone poll after the write, to read Tado's confirmed deadline. `next_block` and `presence` do not poll early. Tado X hot water does not consult the flag: resume, boost, and off each schedule a zone poll after the programmer call. A duration hold sends immediately, so that poll runs immediately, again on the 50-minute boost, and again when the hold ends.

Boost-all, off-all, and resume-all can be skipped when both suppression switches are on and every targeted zone already matches. Individual writes use the call suppression only. An overlay whose termination carries a timer is never suppressed: a matching setpoint with a fresh countdown still needs the write, so only a double `MANUAL` with the same power and setpoint is dropped.

---

## Indoor climate

Dew point, mold, absolute humidity, and ventilation are computed in `helpers/climate_physics.py` from temperatures and humidities already in memory.

Magnus constants: `a = 17.67`, `b = 243.5`. Dew point is `Td = b·γ / (a − γ)` with `γ = aT/(b+T) + ln(rh/100)`. Absolute humidity uses saturation vapour pressure from the same constants and the factor `216.7`.

Mold uses room temperature minus dew point. Relative humidity at or below 0 is `none`. Above 7°C is `none`, above 5°C is `low`, above 3°C is `medium`, otherwise `high`. The binary sensor is on for `medium` and `high`. Dew point and mold default to on.

Absolute humidity and ventilation exist only when an outdoor source is set: either a Home Assistant `weather` entity (temperature + humidity) or a configured pair of outdoor temperature and humidity sensors; a configured sensor pair takes precedence. Ventilation is on when indoor absolute humidity exceeds outdoor by the threshold (default 1.0 g/m³). This integration does not create a Tado weather entity.

Room temperature (`_get_room_temp_celsius`): the temperature-source select when it is not `device`, else the full-cloud climate or the HomeKit/Matter climate in `_climate_to_zone` (`current_temperature`), else the zone inside temperature. Room humidity (`_get_room_rh`): the humidity-source select when it is not `device`. A climate selected there is read as `current_humidity`. On `device`, humidity is this integration's humidity sensor, then the zone humidity. The serial match does not read the Matter climate's humidity. Offset calibration is separate and runs only with an explicit temperature-source entity.

The zone poll carries the inside temperature too, and `sensor.temperature` reads it the same way `sensor.humidity` reads the humidity data point — a standalone temperature entity for dashboards, which matters most in full cloud mode where the climate attribute would otherwise be the only reading.

A cloud inside temperature or humidity is used only while its own timestamp is at most four hours old. A sample with no timestamp stays, which includes every Tado X cloud sample. A linked Home Assistant entity is unchanged. The full-cloud climate drops the same stale temperature and humidity. The HomeKit or Matter clone keeps the value from that device.

Heating power is the zone percentage from the room poll. The home binary `heating_demand` is on when any heating zone's power is above 0. That is not a boiler-modulation reading.

---

## Offset calibration

`raw = tado_inside − current_offset`, then `desired = reference − raw`, clamped to −10…10°C, step 0.1. The inside temperature is the zone sensor. The reference is the linked HA entity (`current_temperature`, otherwise the state). One write per measuring device (`INSIDE_TEMPERATURE_MEASUREMENT`). The device Tado is using as the zone sensor is the one that moves the valves.

A change smaller than the threshold, and smaller than 0.1°C, is not written. The home threshold defaults to 0.5°C. A zone value above 0 replaces it. Setting the zone number to 0 clears the override.

The home interval defaults to `off`. Choices: `off`, `3h`, `6h`, `9h`, `12h`, `15h`, `18h`, `21h`, `24h`, `on_reset`, `threshold`. Hour slots are local time at minute 0. A zone select of `inherit` uses the home choice. `on_reset` runs from the reset detector only when the **home** interval is `on_reset`; it then calibrates every linked zone and does not consult a zone override. `threshold` listens to the linked temperature and window entities and waits 5 seconds.

An open window skips the write. After it closes, settle defaults to 300 seconds. A threshold write starts a send cooldown, also 300 seconds. An hour slot that fell during either wait runs once both have passed.

The offset is read from the cloud only when none is known. The periodic offset poll is classic-only and defaults to off. Calibration itself uses the last zone poll and the HA sensor. A cloud inside temperature whose own timestamp is older than four hours is skipped, so that sample does not move the offset. A sample with no timestamp is still used.

Throttling skips interval, threshold, and manual calibration. A calibration triggered by the quota reset is not skipped for throttle.

---

## Windows

The zone stores up to 8 `binary_sensor` contacts and a mode, `direct` (default) or `timeout`. The room is open while any contact is open, and closed only when all are closed. A stored single string is still one contact. `sensor.window_contacts` lists them.

`direct`: open turns the zone off, close restores what was running. `timeout` does that and also restores when the open-window timeout elapses while the room is still open. A timeout of 0 is not armed, so disabled open-window detection makes `timeout` behave like `direct`. `on` and `open` count as open. `unavailable` and `unknown` are ignored. A room that is already open at startup is applied.

While a window episode is active (the zone was turned off), an unreachable contact does not lift the hold: the re-off watchdog keeps running, the offline fallback does not paint the plan onto the room, and the episode is not erased, so a sensor reconnecting still open re-applies the off. Only a contact reporting closed, or the timeout self-heal, ends the episode.

Each zone has an open delay and a close delay in seconds, default 0, max 3600. That wait is a separate timer from the timeout. Nothing is sent until the wait ends, and the opposite edge cancels it. Startup does not delay a room that is already open or already closed. The timeout starts only after the off has happened, and a close cancels it.

A linked HomeKit or Matter climate is turned off locally, and turned off again if it leaves off while the contact is open. Close and timeout restore the stored setpoint on that climate. When the schedule was running before the open, the same batched cloud resume follows. A linked heating zone waits for `linked_resume_delay` before that cloud call. The snapshot is taken before the off, from the optimistic overlay or `overlay_active`. A manual setpoint stays manual. The zone switch defaults to on; off skips the resume. A zone with no linked climate, and every zone in full cloud mode, sends one manual cloud off (unlimited in `direct`, the open-window duration in `timeout`). Those cloud resumes are batched by default for 120 seconds. A second zone does not restart the timer. With the zone switch off, that path sends the stored setpoint back instead of resuming. Snapshots are stored under `window_pre_states`.

The native timeout number is minutes, 0–1439, on classic heating zones that report open-window support. Five minutes or more enables it and sends `timeoutInSeconds`. Tado X rooms do not get this number: the room snapshot has no such field. The Hops open-window call exists and ignores a timeout. The external contact selects are still created for Tado X rooms.

Every heating zone also creates `binary_sensor.cloud_open_window`, on while Tado's own open-window detection reports that zone. The name carries the source: this is Tado's cloud opinion, not a physical contact. Each generation signals differently in the same zone poll (no extra call): Tado X counts the room as open while `openWindow.activated` is true or its `projectedExpiry` / `expiryInSeconds` is still ahead (the field can be present with `activated: false`); a classic zone only attaches the `openWindow` object while a detection is active, so its presence means open. That detection window is short — X rooms carry `projectedExpiry` / `expiryInSeconds` (a Unix epoch), and classic attaches `openWindow` for the reported duration — so the reading is only meaningful when the zone poll is faster. The sensor is therefore created only when the effective daily limit is at least `API_QUOTA_STANDARD` (1000), checked when entities load; `simulated_daily_limit` counts, so a rehearsal budget also drops it. On a 100-call budget the zone poll runs about every 28–37 minutes ([QUOTA_100.md](QUOTA_100.md)), longer than the window, so an open-and-close between two polls never shows.

Without Auto-Assist, classic homes report `openWindowDetected: true` with no `openWindow` object attached. That raw flag can linger far past the detection, so on classic the sensor mirrors it only for the configured `cloud_open_window_timeout` minutes (default 15, 0 keeps the raw flag), then clears locally and stays off until a fresh poll reports `false`. Held episodes persist under `cloud_open_window_episodes` and survive restarts; a classic `openWindow` session overrides any local hold. The timeout is exposed as `number.tado_<home>_cloud_open_window_timeout` and in Configure → Windows.

---

## Offline valves

`LocalRecoveryQueue` stores the last intent per unavailable valve serial. Replay waits 0.2 seconds.

A stored resume, or an intent that has expired, is sent to the cloud again only when `recovery_cloud_replay` is on (default). Otherwise the returning climate is set locally (`set_off` or `set_temperature`) and the cloud is not called again. The cloud command was already sent when the intent was captured.

Zone 9001 has no valve serials on the room list, so a hot-water capture stores nothing unless a device is mapped there. Replay does not call the hot-water programmer.

A transport failure (timeout, connection error, HTTP 500) is a different outage: the cloud is unreachable and the linked climate still answers. Two failures in a row, or one command that cannot be sent, switch that home over. A spent daily quota (`remaining` 0, or HTTP 429) uses the same local plan and does not send until the counter is above 0 again. HTTP 4xx otherwise stays a rejected call. Heating zones whose weekly plan is already cached stay on that plan. Each block edge sets the reachable climates to the block that covers now. A hand change on the climate, or a manual heat or off, leaves the plan. Auto while the cloud is down clears that and follows the plan again. Resume all, boost all, and all off do the same locally. An open window is left to the window controller. Hot water has no local actuator, so the same choice is only remembered, and a zone that was on its plan is resumed when the cloud answers. When a call reaches Tado again, each touched zone is sent once: resume if it is on the plan, the last manual setpoint if it is not. A write during that hold raises an error and stays queued. The last write for that target is the one sent when calls work again, including after a restart. A read waits without an error. HTTP 4xx is still dropped. `set_schedule` writes the cached week immediately. A zone still on the plan moves to the block that covers now, so a new temperature in the current block is not left until the next edge. A new block is followed from the moment it covers now. A refused day is put back. A manual setpoint is left alone.

---

## Schedules and calendars

Classic timetables are `one_day` (id 0), `three_day` (id 1), and `seven_day` (id 2). The zone select and the home select write `activeTimetable`. The home select sits on the Internet Bridge with the other home controls. It shows mixed when the cached zones disagree, and unknown until a timetable is cached. Choosing mixed does not write. Tado X has no timetable switch. Those entities are removed at startup on a Tado X entry. The week is the seven weekdays.

`set_schedule` queues one command per day slot. Classic is one PUT of that day's blocks, plus one PUT of `activeTimetable` when `activate` is set. Tado X rooms are one POST of `rooms/{id}/schedule` per weekday. Tado X hot water is one PUT of `programmer/domesticHotWater/schedule` per weekday, with `power` ON or OFF and no temperature. `one_day`, `three_day`, and `activate` do not apply to Tado X. `all_days` writes every slot of the chosen timetable. `geolocation_override` is copied onto classic blocks only.

The last block of a day ends at `00:00` on classic and `24:00` on Tado X. Both tokens parse.

The calendar reads `schedule_blocks_cache`. `set_schedule` updates that cache when the service runs, and the cloud write follows. A refusal restores the day, or refetches the week when the timetable itself changed. Opening the calendar does not call Tado. Fetch with the zone or home plan button, or `manual_poll` type `schedule`. General polling can fetch a missing plan, or one older than `plan_refresh_max_age_s`, after each quota reset. The default age is 0, so the switch refetches every zone. A younger plan is left alone. That fetch is off by default. Classic heating, hot water, and air conditioning can have a plan. Tado X rooms can. Tado X hot water can when the programmer is controllable. Those ON blocks have no temperature, so the calendar summary is ON. The calendar does not write. The four planning sensors read the same cache. `next_schedule_change`, `next_schedule_temp`, and `next_schedule_mode` follow the next power, temperature, or AC mode change. `next_time_block_start` is the next block start. A local timer refreshes them at that boundary and does not call Tado.

The zone mode sensor exposes `override_termination` while Tado reports an active override, and `override_expires_at` when the termination carries a deadline. Classic reads them from `overlay.termination`, Tado X from `manualControlTermination` (recorded types include `NEXT_TIME_BLOCK` and `TIMER`), which also yields `remaining_time_in_seconds` alongside a `projectedExpiry`. The deserialization patch preserves `termination.expiry` for that (TADO_API.md, Part 2 Patch 1). `MANUAL` holds until resume schedule; the other kinds count down. All attributes come from the zone poll and hide while a write for that zone is still queued.

When the last config entry unloads, every service including `set_schedule` is removed.

---

## Hot water

Classic hot water is a real zone. The water heater supports `auto`, `heat`, and `off`. Target temperature exists only when capabilities include `temperatures`. The entity's heat, off, and target-temperature paths follow the room's default overlay termination (one cached `defaultOverlay` GET per zone) when no explicit duration or overlay mode is given; an explicit duration or mode still wins. A timed termination feeds the recovery queue and schedules an expiry poll. `set_water_heater_mode` does: heat and off go through `async_set_zone_overlay` with duration, overlay, and `refresh_after`. `auto` resumes.

Tado X hot water is virtual zone `9001`, created when `GET programmer/domesticHotWater/state` is controllable (state present and not `NONE`). Modes on the entity: no overlay is `auto`, a boost state (`BOOST` from the tado app, `BOOST_ON` from integration writes) is `heat`, `BOOST_OFF` is `off`, and any other overlay is `off`. There is no temperature. `supports_temperature` is false for 9001. `binary_sensor.hot_water_schedule` is on while `state` is `SCHEDULE_ON`, off otherwise. The weekly ON/OFF plan is `set_schedule` on that water heater and the zone calendar. It is not part of the periodic poll.

Tado ends a boost after about 60 minutes and ignores a timer in the boost body. `helpers/hot_water_duration.py` holds boost or off until a deadline. A boost with time left is sent again 50 minutes after the last send. At the deadline the hold returns to the schedule, or to off when the programmer state was `BOOST_OFF`. A failed send retries after 60 seconds. The timer callback runs on the event loop. The plan is stored under `hot_water_duration` and restored for a Tado X home at the end of setup. Shutdown cancels the timer and leaves the storage in place.

Arming: the service passes `duration`, or `overlay_mode` of `next_block` while the programmer state starts with `SCHEDULE_` and `nextStateChange` is still in the future. Otherwise the boost or resume is sent immediately. `presence` raises `ServiceValidationError` (`Tado X hot water cannot end when presence changes`). A duration is parsed into overlay mode `timer` before that check, so a call that also says `presence` does not reach the error. The hold is armed, and the first boost or off is sent at once.

`auto` and `off` raise if a temperature is sent. The service schema does not fill one in. When `heat` omits temperature, the overlay path uses 21°C for heating, 22°C for air conditioning, and 30°C for classic hot water. The classic water-heater card does not use that path: it passes the last target it stored, and `async_set_hot_water_heat` then prefers the current Tado setting, then 30°C. Heating overlays are capped at 25°C on classic zones and 30°C on Tado X rooms, air conditioning at 30°C, hot water at 65°C. The selector already goes up to 30°C; on Tado X the cap and the selector agree. The cap is applied when the overlay is built.

---

## Presence and home mode

These are different.

Presence mode is `HOME`, `AWAY`, or `AUTO`. `AUTO` means the presence lock is off (geofencing). Home and away set the lock. The select writes the classic v2 `presenceLock` API for both generations: PUT `{"homePresence": ...}`, or DELETE for `AUTO`. The effective binary is on when presence is `HOME`. It does not look at the lock. There is no phone device tracker.

Home mode aggregates heating and air-conditioning rooms into `schedule`, `off`, `boost`, `manual`, or `mixed`. Hot water is not in the aggregate. Classic boost is a target within 0.1°C of 25°C. Tado X boost is `boost_mode` set on the room.

---

## Flow temperature

Opt-in, default off, Tado X only. `GET settings/flowTemperatureOptimization` and a 404 cache live on `TadoXMapper.async_fetch_metadata()`. The zone and metadata polls call that method, so the max-flow number and the auto-adaptation switch are created on the first refresh. The 404 is cached, so a home without an OpenTherm device spends one call once.

Classic homes with an OpenTherm boiler report the measured flow temperature in `activityDataPoints.boilerFlowTemperature` inside the regular zone-state poll. tadoasync drops that field, so `TadoHijackClient.get_zone_states` rescues it onto the zone state and the `boiler_flow_temperature` home sensor surfaces the first zone that reports it. No extra API call; on Tado X the field does not exist and the sensor is not created.

Boilers on proprietary buses (Bosch EMS, eBUS) never appear in that cloud field, which is where the opt-in bridge source comes in (`feature_bridge_flow_temp`, default off, Classic only): the Internet Bridge is asked directly via `GET /homeByBridge/{serial}/boilerWiringInstallationState` with the authKey printed on the device - the same source the Tado app uses. The endpoint authenticates with the authKey, not the OAuth token, so it costs no cloud quota. The bridge serial comes from the regular device metadata, only the authKey is configured. The wiring state feeds the same `boiler_flow_temperature` sensor as a fallback (zone-poll values win when present) and adds two diagnostic entities (`boiler_therm_interface`, `boiler_wiring_connected`) once the first wiring state arrived. A rejected credential (HTTP 401/403/404) disables the poll with one warning until the key changes; transient errors keep the last value. Poll floor: 5 minutes.

Tado X homes additionally get the `current_flow_temperature` home sensor: the auto-adapted flow temperature from `autoAdaptation.maxFlowTemperature` in the same optimization-settings poll — the value the Tado app shows while auto adaptation lowers the configured maximum. It stays `unknown` while adaptation is off (the effective value then equals the configured maximum). No extra API call; the sensor only exists when the settings poll succeeded.

If a write is invoked anyway, both fields share the queue key `flow_temp` and one PATCH. A failed PATCH rolls back to the first server value of each field. On success the written fields are folded into the cached settings: the regular poll never re-reads the flow endpoint, so without the fold the entities would revert to the pre-write GET value once the optimistic grace expires. The next real GET replaces the folded cache.

---

## Other controls

- **Child lock:** a device switch when `child_lock_enabled` is not `None`. Classic is one call per serial. Tado X can share a device PATCH with a queued offset.
- **Mounting state:** a diagnostic device sensor carrying the raw mounting-state string (e.g. `CALIBRATED`) when the platform reports one. No extra API call; it arrives with the device/metadata poll. Classic reads `mountingStateWithError`, Tado X the plain `mountingState` string from `roomsAndDevices`. A valve that slipped off its stem — or an X head doing an unprompted recalibration — still reports normal battery and connection, so this is the only field that surfaces it. The X metadata sync runs on a 24 h cadence by default; to catch a short recalibration, automate the existing metadata refresh button (one call per press).
- **Dazzle and early start:** classic only. Tado X marks both unsupported. Early start keeps the switch state. A GET runs only when that state is unknown, or on a full refresh.
- **Heating circuit:** classic heating, option off by default. A Tado X home is not read yet. With the option on, one call lists the drivers. Zero or one driver stops there: no select, no further reads. Two or more drivers add one control read per heating zone, once per setup, and the select lists those drivers plus `none` (this room does not call for heat). The write is queued with the other zone settings, so the last choice is the one sent, including while calls are held. A failed read is logged and tried again only after a reload.
- **Away temperature:** classic heating. At or below 5°C the number shows 0 and the away setpoint is cleared.
- **Identify:** both generations, only in full cloud mode.
- **Meter readings:** Energy IQ, not Hops. The schema marks `config_entry` required. The handler sends the reading to every coordinator when the field is missing.
- **Polling switch:** starts on at every load and is not stored.
- **Refresh token:** when a refresh rotates the token, `persist_refresh_token` writes it to the config entry. The same helper runs after a poll and does nothing if the entry already has that value.
- **Classic device lookup:** `devices_meta` is keyed by the full `serial_no`, matching how the cloud and Tado X list devices. Devices whose HomeKit serial is the shorter `shortSerialNo` link through the alias map in the device linker, so battery, connection, child lock, and mounting state all resolve. Same-key lookups in `drop_absent_registry` and live-serial cleanup accept both.
- **Classic AC power feedback:** opt-in per air-conditioning zone (`select.ac_power_sensor`, numbers `ac_power_off_watts`, `ac_power_on_watts`, `ac_power_timeout`). A settled reading on one side of the hysteresis band for five seconds sets the climate's physical on/off state, including changes from the original remote. While a power write is queued, in flight or held offline, the climate shows the requested mode (`power_command_confirmation: pending`) until the meter confirms it; a failed write or timeout falls back to the measured state. Only a meter report newer than the API acceptance confirms a power-changing overlay. No command is derived from the meter and no retry is sent. Values stay in the config entry (`ac_power_feedback`). Tado X has no AC zones and never creates these entities.
- **Dummy zones:** only when the environment variable `TADO_ENABLE_DUMMIES` is set. Not a config option.
- **Unknown enum warnings:** when the Tado API reports a value the integration does not know (a new mode, termination type, or device type), a warning is logged once per process instead of silently dropping it — check the logs if a new Tado feature seems missing.

---

## Privacy

Logs go through the redacting logger. Serials keep the first 2 characters, `...`, and the last 5. `shortSerialNo` is removed entirely. Tokens, refresh tokens, email, username, password, home id, user id, coordinates, MAC addresses, and bearer tokens are removed. Diagnostic entity ids keep the domain, the role, and the zone number, and hash the home slug.

---

## Proxy

`api_proxy_url` rewrites classic and Energy IQ requests. The proxy injects authentication; the handler does not send a bearer token on those calls. Hops is a separate client. Jitter and the 120-second floor apply when the proxy URL is set. The daily budget is still the header the proxy returns.
