# Library Patches & Upstream Compatibility

Tado Hijack depends on the `tadoasync` library. To ensure full compatibility with Home Assistant and to fix critical bugs in the library's data handling, several runtime patches are applied.

---

## 🛠️ Applied Patches

The patches are managed in `custom_components/tado_hijack/lib/patches.py` and are applied during integration setup.

### 1. `ZoneState` Deserialization Fixes
The `tadoasync` library uses strict dataclasses for API responses. Several edge cases in Tado's API break this strictness:

- **Null `nextTimeBlock` Handling:** Tado's API occasionally returns `null` for the next schedule block instead of an empty object or a valid block. This patch ensures `nextTimeBlock` is converted to an empty dictionary to prevent deserialization crashes.
- **Hot Water Activity Rescue:** The standard library drops `activityDataPoints` during deserialization. However, this object contains the critical `hotWaterInUse` field. The patch intercepts the raw JSON and injects this data into the `heatingPower` attribute so it can be exposed as a sensor in Home Assistant.
- **Sensor Data Integrity:** Normalizes missing or empty `sensorDataPoints` to `None` on classic `ZoneState` (upstream 0.2.3 now does this too; the patch chains safely). A Tado X room accepts null on `TadoXZoneState` instead.
- **Overlay Timer Deadline Rescue:** tadoasync drops the overlay termination's `expiry` field. The patch copies it to the supported `projectedExpiry` field before deserialization so timer overlays keep their deadline.

### 2. Energy IQ Meter Reading Fix
The original `set_meter_readings` method in `tadoasync` was missing required URI components for the Energy IQ endpoint.
- **Patched Logic:** Rewrites the method to target `homes/{home_id}/meterReadings` specifically on the Energy IQ host, ensuring meter uploads actually reach Tado's servers.

### 3. User-Agent Compatibility
Updates the internal `VERSION` string of the library to ensure that the User-Agent header sent to Tado's servers identifies as a patched version, preventing potential blocks or compatibility flags.

### 4. TadoRequestHandler (Browser Mimicry & Proxy)
A custom `TadoRequestHandler` (instantiated in `patches.py`, implemented in `helpers/tado_request_handler.py`) replaces tadoasync's internal request logic entirely. Every classic/Energy-IQ request is routed through this singleton.

- Reproduces the browser-like header combination Tado's backend expects (User-Agent, Content-Type only on PUT — browsers omit it on DELETE).
- Transparent proxy support (`tado-api-proxy`): proxy paths are rewritten to the classic or EIQ base path, and no Authorization header is sent (the proxy injects auth itself).
- Captures rate-limit headers on every response and feeds the shared quota telemetry used by the `RateLimitManager`.
- Timeout handling (10s default), 204-no-content handling, and delegation to tadoasync's expired-token re-auth logic on HTTP errors (non-proxy mode).

The handler does not retry failed calls. On HTTP 429 it extracts the sanitized `Retry-After` value (clamped to 30 s–24 h; defaults to 15 min) and backs off the next poll accordingly. Quota is conserved through batching (`CommandMerger`) and adaptive polling instead of retries.

---

## 📦 Relationship to Upstream (kritsel v2 OpenAPI & tadoasync)

- **OpenAPI base:** Development is based on the community **kritsel v2 OpenAPI spec** for `my.tado.com/api/v2`, but that spec is patched and extended locally — it does not reflect everything this integration actually talks to. The surface we maintain is `docs/TADO_API.md`, not the public spec.
- **tadoasync (manifest `tadoasync==0.2.3`):** several library gaps are monkeypatched at runtime (see Applied Patches). Classic and Energy IQ send `HomeAssistant/0.2.2` (`TADO_VERSION_PATCH` in `const.py`). Hops sends `TadoHijack/1.0`. Some of these fixes have already been contributed upstream by this integration's author; the rest remain local until they are released upstream.
- **Tado X is not supported by tadoasync at all** — the entire Hops surface (`lib/tadox_api.py`) is our own implementation that piggybacks on the authenticated tadoasync session (see below).

---

## 🚀 Tado X (Hops API) Integration

Tado X uses a completely different communication protocol called "Hops" (`hops.tado.com`). Since `tadoasync` does not natively support Tado X, we implemented a custom shim.

### Architecture: The `TadoXApi` Bridge
Located in `lib/tadox_api.py`, this component utilizes the existing authenticated session from the Classic client but redirects requests to the Hops endpoints.

- **Data Mapping:** Room states from Hops are transformed into the `UnifiedTadoData` model.
- **Duck Typing:** Handles the shift from Classic's `.celsius` keys to Hops' `.value` keys.
- **Private Attribute Access:** `TadoXApi` accesses tadoasync internals (`_ensure_session()`, `_refresh_auth()`, `_access_token`, `_home_id`, `_headers`) to reuse the authenticated session. These are documented for potential upstream contribution.
- **Rate Limit Headers:** Hops API uses lowercase header names (`ratelimit-policy`, `ratelimit`). `TadoXApi._capture_rate_limit_headers()` normalizes them and feeds quota data back to the `RateLimitManager`.
- **Service Worker Bypass:** All Hops requests include `ngsw-bypass: true` to bypass Angular Service Worker caching.
- **Hot Water (Tado X):** Uses `programmer/domesticHotWater/` endpoints (boost, resumeSchedule) — a separate API path from v3 hot water. A duration or until-next-block is local: Tado ignores a timer on boost. `nextStateChange` is the next schedule block only while the programmer is on the schedule. The hold then returns to that previous schedule or forced off.
- **QuickActions:** Bulk operations (boost all, resume all, all off) use `POST /quickActions/*` endpoints — single API call for all rooms.
- **Presence (Home/Away):** Not part of Hops. Read via classic v2 `GET /homes/{id}/state`, write via `presenceLock` on `my.tado.com` - same as v3.
- **Energy IQ (meter readings):** Not part of Hops. POST `homes/{home_id}/meterReadings` on `energy-insights.tado.com` - same as v3.
- **Active timetable (ONE_DAY / THREE_DAY / SEVEN_DAY):** Classic only. GET/PUT `homes/{home_id}/zones/{zone_id}/schedule/activeTimetable` (per zone, heating and hot water). Tado X has no timetable switch. The week is Monday through Sunday. GET Hops `rooms/{id}/schedule` returns those days. POST `rooms/{id}/schedule` with `dayType` and `daySchedule` replaces one weekday. `set_schedule` `all_days` sends that once per weekday. Tado X hot water uses `GET` and `PUT programmer/domesticHotWater/schedule`. The PUT body is one `dayType` and a `daySchedule` of `start`, `end`, and `power`. `one_day`, `three_day`, and `activate` stay classic.
- **Zone plan calendar:** Classic GET `homes/{id}/zones/{zid}/schedule/timetables/{tid}/blocks` returns every dayType in one call. Tado X rooms use GET Hops `rooms/{id}/schedule` (one call, no timetable GET before it). Tado X hot water uses GET `programmer/domesticHotWater/schedule`. Cache-only on calendar open; explicit fetch via zone/home buttons or full/`schedule` poll. Persisted, not part of periodic poll.
