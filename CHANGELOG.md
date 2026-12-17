# Changelog

All notable changes to this project are documented here.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

> **Versioning policy.** This project stays in the `0.x` series until the live
> camera view streams video end-to-end. No `1.0.0` release before then —
> `0.x` signals that a headline feature is still incomplete. Releases keep
> incrementing within `0.x` (`0.5.0`, `0.6.0`, …) so updates remain
> distinguishable.

## [Unreleased]

### Planned

- Replace heuristic UMF layer parsing once enough map samples are available.

## [0.7.8] — 2026-12-17

### Fixed

- Cloud refresh no longer starved by the robot's own updates. Every local MQTT
  push restarted the 15-minute cloud timer, so while the robot was online the
  maps, mission history and cloud sign-in were effectively only fetched once,
  at startup. Local pushes now update entities without touching the timer.
- Setup no longer waits on the iRobot cloud. Setup took ~10 s on a j9 (cloud
  sign-in plus three map downloads) and could hang for minutes on a slow or
  unreachable cloud. The robot and its saved maps now come up immediately and
  the cloud is fetched in the background; a rejected password still triggers
  re-authentication.
- Diagnostics: a map whose saved copy is already the current version now
  reports `ok (saved copy is current)` instead of `saved copy`.

## [0.7.7] — 2026-12-12

### Added

- Local copy of the robot's maps. Map geometry and rooms are saved in Home
  Assistant's storage (`.storage/irobot_advanced.map_cache.<blid>`, included in
  HA backups) the first time they are fetched, loaded at startup before the
  cloud is asked, and used whenever the cloud has nothing newer. The map, room
  outlines and room cleaning keep working if iRobot's cloud is down, gone, or
  turned off in the options. Maps the cloud stops listing are kept.
- Diagnostics `map_cache` section (counts and age only).

## [0.7.6] — 2026-12-12

### Added

- Spanish translation (`translations/es.json`) covering the config and options
  flows, every entity name, and all service descriptions (#5).

## [0.7.5] — 2026-12-12

### Added

- **`shapes.odoa_feats_samples` in diagnostics.** The obstacle-avoidance
  summary (`odoaFeats`) from up to three recent missions, with every string
  reduced to its length so no URLs or ids leave the dump. Observed maps
  (`omaps`) came back empty on a live j9, so obstacle photos are now being
  traced through mission data instead.

### Notes

- **Live view finding (j9, firmware 24.29.1).** The diagnostics probe shows
  the account's AWS credentials are refused by Kinesis Video
  (`kinesisvideo:ListSignalingChannels` and `DescribeSignalingChannel` both 403,
  not authorised). The robot still reports a `streamingVideoStatus` field, but
  the login role has no KVS permissions. The app must therefore have received
  viewer access from a separate iRobot endpoint, which isn't in the recovered
  REST inventory and was likely retired along with Remote Check-In. Live video
  is blocked until that endpoint is found.
## [0.7.4] — 2026-12-12

### Fixed

- **Repeated iRobot account logins ("auth thrashing").** Any 403 from the
  cloud threw the session credentials away, so the next request logged in to
  the account from scratch. Several map and observed-map paths answer 403 for
  ordinary "not allowed here" reasons, so a single refresh could log in again
  and again. Now only a 401, or a 403 that says the token expired or is
  invalid, drops the credentials. As a safety net, credentials less than two
  minutes old are reused instead of logging in again.

### Added

- Diagnostics `cloud` section: `login_count`, `last_login`, `denied_count`
  and `last_denied` (status, method and path, with the BLID masked).

## [0.7.3] — 2026-12-12

### Fixed

- **Room cleans that the robot ignored.** A room clean now names the map
  version the robot itself reports (`pmaps: [{id: version}]`) instead of the
  cloud's, and if the robot is still holding an earlier mission (for example
  `cycle: clean` / `phase: charge` after a Dock press) it is sent `stop` first,
  since a new `start` is ignored while that mission stays open. The room
  select entity uses the same path.
- Rooms and the room map only come from maps the robot actually holds. The
  cloud kept two old maps (3 listed, 1 on the robot), whose rooms can't be
  cleaned.
- **The browser kept running the old card after an update.** The card URL now
  carries the integration version, so a new release loads the new card.
- The live camera no longer writes to the robot each time Home Assistant asks
  for its stream when the account can't reach the video service. The
  "live view unavailable" warning is logged once instead of on every request.

### Added

- Diagnostics `local` section: the last 15 commands sent (`sent_commands`),
  the robot's own `lastCommand`, and the maps it holds (`robot_pmaps`).

## [0.7.2] — 2026-12-12

### Fixed

- **Lost control after the robot's local login is refused.** When the robot
  answers "bad username or password" (rc=4) or "not authorized" (rc=5), the
  integration now checks why on its own, at most every 10 minutes: it looks for
  the robot on the LAN by its BLID (in case its IP moved or now belongs to a
  different robot) and logs in to the iRobot cloud for the robot's current
  local password. If either changed, it saves the new value and reloads. The
  outcome (booleans only) is in diagnostics under `local.auth_recovery`.

### Added

- **Interactive room map.** The card's Map tab lays clickable room shapes
  over the map. Tap rooms to select them (numbered in cleaning order), then
  press *Clean N rooms*. Tap a room again to drop it.
- The map camera now carries `rooms` (outline in map units and in image
  pixels, label position), `pmap_id`, `image_size` and `calibration_points`
  (the shape the Xiaomi Vacuum Map Card reads). These are kept out of the
  recorder.
- `clean_rooms` sends the map's `user_pmapv_id` along with the rooms, as the
  app does.

### Changed

- **Map drawn from the real UMF structure.** Rooms are filled and labelled
  with their names, with walls, doors, keep-out zones, clean zones, the dock
  and the live robot position. Geometry is resolved through the map's shared
  point table, as the j9 diagnostics showed.
- The UMF fetch falls back to the map's user and robot versions when the
  active version returns 404.
- The map camera draws the map itself whenever the UMF loaded, so the picture
  lines up with the room overlay. The cloud's pre-rendered map is only a
  fallback and is not retried after a client error (it returned 400 for every
  map on a j9).
- The map camera exposes the drawn map's name as `map_name`.

## [0.7.1] — 2026-12-12

### Added

- **`map` section in the diagnostics download.** For each stored map it reports
  whether the UMF geometry loaded, the structure of that geometry (field names
  and types only, never room names, ids or coordinates), and whether the
  cloud's pre-rendered map image works. This is groundwork for a room-level
  map: it shows where room outlines live in the UMF on real robots.

### Changed

- The map's full UMF geometry is now fetched from the versioned `/umf` endpoint
  even when the pmap list already carries inline details, and cached until the
  map's active version changes. The local map render prefers it, since the
  inline details carry room names but likely not their outlines.

## [0.7.0] — 2026-12-12

### Added

- **Live camera media path, via go2rtc.** The go2rtc server bundled with Home
  Assistant already speaks Kinesis Video signalling (`webrtc:…#format=kinesis`),
  so no backend WebRTC peer is needed. The live camera entity now advertises
  streaming and returns that source from `stream_source`. Home Assistant asks
  for it again on every new viewer, so the short-lived presigned signalling URL
  is always fresh. Opening the stream first asks the robot to start its camera.
- **`live_view` section in the diagnostics download.** It reports how far the
  viewer handshake gets on your account: whether KVS accepts the account's
  credentials, which signalling channels exist (names reduced to a shape, BLID
  removed), whether the channel resolves, the ICE/TURN servers, and which
  camera-related fields the robot reports. ARNs, account ids and the BLID are
  stripped from error text.

### Changed

- The KVS STUN server is now passed as a list of URLs, which go2rtc requires.

### Notes

- **Not yet verified on a real robot.** Three assumptions are untested: the
  camera is started by writing `streamingVideoStatus`, the signalling channel
  is named after the BLID, and the account's AWS credentials may call KVS. The
  new diagnostics section is built to confirm or correct each one. The project
  stays on `0.x` until video is seen playing.

## [0.6.12] — 2026-09-29

### Fixed

- **Robot stuck on `rc=2 identifier rejected` after a reload/reinstall.** The
  local client tore the MQTT session down in the wrong order — it stopped paho's
  network loop *before* calling `disconnect()`, and paho transmits the MQTT
  `DISCONNECT` from that loop. The packet was therefore never sent, so the robot
  saw an ungraceful TCP drop and kept the BLID's single local session open until
  keepalive expired (~90 seconds). Because a robot accepts only one local
  connection at a time, any reload or reconnect inside that window — which a
  reload always is — was refused with `rc=2` (identifier rejected): the
  integration was effectively colliding with its own orphaned session, and once
  seeded (e.g. by the pre-0.6.9 setup crash loop) it could persist across
  restarts. The teardown now disconnects first, then stops the loop, so the
  robot frees the slot immediately and reconnects cleanly. If a robot is
  currently stuck this way, power-cycle it once (or wait ~90 s) to clear the
  stale session it is still holding; after that this fix keeps it from
  recurring.

## [0.6.11] — 2026-09-29

### Changed

- **Clearer local-connection failure messages.** When the robot refuses the
  local MQTT session, the log now decodes the MQTT return code into its cause
  instead of a bare `rc=2`. Because an iRobot robot accepts only one local
  connection at a time (keyed on the BLID), the most common refusal — `rc=2`,
  identifier rejected, with the accompanying `rc=5` disconnect loop — now says
  so explicitly: another client (the iRobot app, or a second Roomba integration
  such as `roomba_rest980` / `rest980` / `dorita980` pointing at the same robot)
  is holding the slot. Credential refusals (`rc=4` / `rc=5`) point at re-running
  the password exchange. This is a diagnostics/logging improvement only — it
  does not change how the connection is made — and it pairs with the log capture
  added in 0.6.10 so the diagnostics download explains an "all entities
  unavailable" robot on its own.

## [0.6.10] — 2026-09-29

### Added

- **Logs and errors in the diagnostics download.** The integration now keeps a
  bounded in-memory ring buffer of its own recent log records (the last ~300
  messages, plus the last 50 errors kept separately) and includes them in
  *Settings → Devices & Services → iRobot Advanced → Download Diagnostics*
  under a new `logs` section. This means a bug report carries the trail of
  messages that led to a problem — including setup-time errors — without the
  user having to dig through Home Assistant's system log. The capture starts as
  soon as the first robot is set up and adds no noise to the main HA log (it
  only records what the integration already emits). Free-text log lines are
  scrubbed of known secret values (robot password, cloud credentials, BLID,
  host) before they leave the buffer, since the existing key-based redaction
  cannot reach an identifier embedded in a message string.

## [0.6.9] — 2026-09-29

### Fixed

- **Robot unavailable after a reinstall / reload.** The frontend card is served
  from a static HTTP path and an extra-JS URL, both of which live for the whole
  Home Assistant process — aiohttp has no way to unregister a route. Removing
  and re-adding the integration (or reloading it) without restarting HA cleared
  the "registered" flag and tried to register the static path a second time,
  which aiohttp rejects with `RuntimeError: Added route will never be executed,
  method GET is already registered`. That exception aborted `async_setup_entry`,
  so the robot entity never came back. The static path and JS URL are now
  registered at most once per process (a flag that is never cleared), while the
  sidebar panel — which *can* be removed and re-added — keeps its previous
  lifecycle. Frontend registration is additionally best-effort now: any failure
  is logged and swallowed so a card problem can never take the robot offline.

## [0.6.8] — 2026-07-25

### Changed

- Diagnostics now reports the **names** of the services the robot advertises in
  `svcEndpoints` (keys only — the URLs stay redacted, since they can carry
  deployment and account identifiers). This is the last static lead for the
  obstacle-image service; if the robot advertises an asset endpoint, it will
  show here.

### Status: obstacle images

Four evidence-based attempts have now failed, and it is worth stating plainly
where this stands rather than continuing to iterate:

- The native core's complete REST inventory (33 paths) contains **no**
  obstacle-image route — only deletion.
- `/v1/omaps?robotId=` and the per-mission `?robotId=&missionId=` form both
  return empty on a live j9 that has obstacle detection and image upload
  enabled.
- The real mechanism, `SecureAssetDataUIService`, is an internal bus keyed by
  household, mission and image id; its network call is not recoverable from
  string literals.
- `getBundleId` alongside `/v1/app/bundles/%s/latest` suggests the captures are
  encrypted with bundle-supplied key material.

Static analysis has likely reached its limit here. Settling it needs a packet
capture of the iRobot app opening the obstacle-review screen. Everything else on
the robot works; the obstacle entities remain disabled by default.

## [0.6.7] — 2026-07-25

Decompiled the app's native core instead of guessing at endpoints. This
identified how obstacle images actually work.

### Added

- **Per-mission omap queries.** The binary's only omap query parameters are
  `robotId` and `missionId`, and the obstacle service is keyed by mission — so
  when a bare `robotId` query returns nothing (as it does on a live j9), the
  integration now queries omaps scoped to each recent mission.

### Documentation

- **PROTOCOL.md §7 rewritten from the binary.** Obstacle images are served
  through `SecureAssetDataUIService`, keyed by household id, mission id and
  image id — not by any REST list endpoint. The complete REST inventory
  contains no obstacle-image path, only the deletion route, which is why three
  earlier attempts to find one failed.
- Documented that hazards (`HazardsUseCase`, polygon geometry in UMF layers)
  are a **different** feature from obstacle photos — they are map regions
  promotable to keep-out zones, not imagery.
- Recorded the likely encryption dependency: the service is named *Secure*
  AssetData and exposes `getBundleId` next to `/v1/app/bundles/%s/latest`, so
  decrypting captures probably requires bundle key material. Unproven, and
  flagged as such.

## [0.6.6] — 2026-07-25

### Fixed

- **Sidebar panel rendered completely blank.** A regression from 0.6.4: the new
  battery lookup read `this._vacId`, which is only assigned during render — so
  it threw on the first state update, before anything painted. The battery
  helper now takes the entity id explicitly, sibling lookups guard against a
  missing id, and a render error can no longer leave a blank card.

### Changed

- **Obstacle snapshots marked unavailable, honestly.** The 0.6.5 instrumentation
  answered the question: `omap_count: 0` — the omaps endpoint returns nothing
  for this robot, so the 0.6.3 redirect was wrong too. Re-checking the app
  binary, the only obstacle-image path present is
  `/v1/user/imageupload/removalRequest` (deletion) — there is no list endpoint
  to recover. Rather than guess a fourth time, the five obstacle image entities
  are now **disabled by default** instead of sitting permanently unavailable,
  and the card says plainly that the API hasn't been identified.

### Note on obstacle images

Three successive attempts (mission history, mission timeline, omap spatial data)
all came back empty, and the app binary contains no list endpoint for these
images. The robot does capture them (`imgUpload: 1`, `odoa: 7`), so they exist —
they're just served over a path this project hasn't found. Anyone with a packet
capture of the iRobot app loading the obstacle-review screen could settle it in
one look.

## [0.6.5] — 2026-07-25

### Fixed

- **Unmapped error codes no longer show "Unknown".** The known-code table
  doesn't cover every firmware revision (a live j9 reported error 88, which
  isn't in it). Unmapped codes now fall back to the reported phase plus the raw
  code — e.g. "Stuck (code 88)" — instead of "Unknown (88)".
- The vacuum now exposes `not_ready_code` alongside the error, which carries
  additional state the robot reports when it can't start.

### Changed

- **Obstacle fetching is now debuggable.** The omap list result (count and
  keys) is logged and captured in diagnostics, so an empty obstacle list can be
  told apart from a wrong field name. Previous releases couldn't distinguish
  "the API returned nothing" from "we parsed it wrong".

### Correction

- Earlier releases attributed the empty obstacle list to the account having no
  retained snapshots. That was wrong: the test robot reports `odoa: 7`
  (obstacle detection supported), `imgUpload: 1` (uploads enabled) and
  `hazard_analysis_report: 1`, and demonstrably encounters obstacles. The empty
  list is more likely a fetch or parsing problem on our side, which the new
  diagnostics will identify.

## [0.6.4] — 2026-07-25

### Fixed

- **Dashboard battery showed `--%`.** Removing the deprecated vacuum
  `battery_level` in 0.6.1 left the card still reading that attribute. The card
  now reads the battery sensor (`sensor.*_battery`), so the header shows the
  real charge again.
- **Obstacle tab no longer shows broken-image placeholders** when there are no
  snapshots. It now filters unavailable image entities and explains that the
  Roomba only retains obstacle photos when Obstacle Image Review is used in the
  app.

### Changed

- **Diagnostics captures omap spatial shape.** When obstacle data is fetched,
  the dump now includes `omap_keys` (spatial top-level keys and object
  container names), so the obstacle field names can be confirmed from a dump
  once a robot actually has retained snapshots.

### Still open

- Obstacle snapshots remain empty on the test robot (`obstacle_count: 0`) —
  this account has no retained obstacle images. The extractor targets the
  correct omap API; the exact object/URL field names await a robot that has
  reviewed obstacles. The new `omap_keys` diagnostics will reveal them.

## [0.6.3] — 2026-07-24

Third live dump resolved both items left open in 0.6.2.

### Fixed

- **Obstacle snapshots now read from the right source.** The mission history and
  timeline carry no image URLs (confirmed: `mission_timeline_keys` has no image
  field). Obstacle captures are part of the omap (Mapping Metadata) API, as
  documented in the PyRoomba forensic research. The extractor now pulls them
  from omap spatial data instead of mission history.

### Confirmed working

- **Region names.** `region_object_keys` shows regions carry `id`, `name` and
  `region_type`; named rooms surface correctly. (13 regions detected on the test
  robot.)

### Note

- Obstacle extraction targets the correct API now, but the exact object/URL
  field names within omap spatial data are not yet confirmed against a real
  payload — `_extract_obstacles` probes the likely spellings. If snapshots stay
  empty on a robot that has reviewed obstacles, a diagnostics dump will pin the
  field names down.

## [0.6.2] — 2026-07-24

Verified against a second live dump on 0.6.1. The 0.6.1 fixes held:
`region_count` went from 0 to **13**, and the UMF now loads with
`regions`/`zones`/`keepoutzones` present.

### Fixed

- **Room select no longer hides unnamed regions.** It filtered options to
  regions with a `name`, so a map whose regions lack names would show nothing
  despite existing. Unnamed regions now appear as `Room N`, matching the card.

### Changed

- **Diagnostics goes one level deeper.** It now reports `region_object_keys`,
  `zone_object_keys` and `mission_timeline_keys`, so the region-name field and
  the obstacle-image location can be confirmed from a dump without pasting map
  data. These are the two items still open below.

### Still open

- Region **names**: the parsing path is correct (13 regions found), but whether
  this account's maps carry human names is not yet confirmed — the new
  `region_object_keys` in diagnostics will show it.
- Obstacle snapshots: still `obstacle_count: 0`. The mission `timeline` key is
  the likely home for obstacle images; `mission_timeline_keys` in the next dump
  will confirm.

## [0.6.1] — 2026-07-24

First release audited against a live j-series robot (sku j955020, HA 2026.7.3).
Several bugs that only surface on real hardware are fixed.

### Fixed

- **`cleanSchedule2` shape corrected against a real payload.** The inferred
  structure in 0.6.0 was wrong on every point. The real format groups multiple
  weekdays per entry (`start.day: [ints]`, 0=Sunday), uses `start.hour`/
  `start.min`, and carries the command — including any room targeting — inside a
  stringified `cmdStr`, not as sibling keys. Reading and writing now match what
  the robot stores, verified by round-trip against the live payload.
- **Wi-Fi signal sensor** now reports its unit as `dBm`, fixing a device-class
  validation error on HA 2026.7.
- **Battery deprecation.** The vacuum no longer sets `battery_level` or the
  `BATTERY` feature (removed in HA 2026.8). The dedicated battery sensor already
  covers it.
- **Fan speed now works on j/s-series robots.** These report no `suctionLevel`;
  the control now maps eco/standard/performance onto the `vacHigh`/`carpetBoost`
  pair the robot actually honours, for both reading and writing.
- **Sidebar panel and card buttons.** The card re-rendered its whole body on
  every state push, stealing clicks mid-render — which made the panel unusable.
  Rendering is now gated on a change signature, so the DOM (and its click
  targets) stays stable between updates.
- **Rooms empty despite stored maps.** The pmap→region path walked a versions
  list the API doesn't return in this shape; it now reads the active version and
  region data the pmap actually provides.
- Robot model surfaced on the device (`model_id`).

### Known, still open

- Obstacle snapshots remain empty: the images are not under the mission-summary
  keys probed today. Needs the mission-detail payload to locate them.
- Region names depend on the pmap detail endpoint returning them; confirmed the
  path, not yet the field names on this account.

## [0.6.0] — 2026-07-24

### Added

- **`cleanSchedule2` write support.** The `set_schedule` service now produces
  the newer room-aware schedule format when a slot includes `pmap_id`/`regions`
  (or when `use_v2: true` is passed). Time-only schedules continue to use the
  proven legacy `cleanSchedule` format.
- A dedicated `schedule.py` module with lossless legacy parsing/building and
  tolerant `cleanSchedule2` handling that accepts several key spellings.
- The schedule sensor now summarises either format, including a count of
  room-specific days.
- Buy Me a Coffee support link (badge, README section, and repository Sponsor
  button via `.github/FUNDING.yml`).

### Notes

- The `cleanSchedule2` object shape is **inferred** from the app's schema field
  cluster (`CleanScheduleMultipleMapping`, `Enabled`, `StartTime`, `Cycle`),
  not from a captured payload — the app builds it in a serializer layer that
  isn't statically recoverable. Writes are conservative: legacy is the default,
  v2 is opt-in, and the inferred keys are marked with `TODO(confirm-with-sample)`
  in `schedule.py`. A real `cleanSchedule2` payload (visible in a diagnostics
  dump once cloud access works) will confirm or correct the shape. This is why
  the project remains on `0.x`.

## [0.5.0] — 2026-07-24

### Added

- **Live camera control plane (KVS WebRTC).** `live_view.py` now implements the
  full AWS Kinesis Video Streams viewer handshake: `DescribeSignalingChannel`,
  `GetSignalingChannelEndpoint` (role VIEWER), `GetIceServerConfig`, and a
  presigned WSS signalling URL — all SigV4-signed with the account credentials.
- **Presigned-URL signing** added to `sigv4.py` (`presign_url`), verified to
  carry every required `X-Amz-*` query parameter including `ChannelARN` and
  `ClientId`.
- **Live camera entity** (`camera.*_live`, disabled by default) that starts and
  stops the robot's camera and exposes the resolved endpoints and ICE-server
  count as attributes.
- **`get_live_view_config` service** returning the viewer configuration
  (signalling endpoint + ICE servers) so the stream can be driven by an
  external WebRTC tool while the in-process media path is finished.

### Notes

- The KVS control-plane calls use the standard public AWS API and are
  implemented directly, not reverse engineered.
- **The media path is not yet end-to-end.** KVS uses a bidirectional
  signalling WebSocket with the robot as master originating the SDP offer,
  which does not map onto Home Assistant's simple offer/answer WebRTC provider.
  Completing playback needs a backend WebRTC peer (aiortc) or a go2rtc source
  that speaks KVS signalling; the live camera entity therefore does not yet
  advertise a stream it cannot honour. The handshake data is fully resolved and
  available via the service in the meantime.

## [0.4.0] — 2026-07-24

### Added

- **Self-served brand icons.** The integration now ships its icon and logo in an
  in-tree `brand/` folder, which Home Assistant 2026.3+ serves natively via its
  brands proxy — no submission to the `home-assistant/brands` repository
  required. Light and dark variants (`icon.png`, `dark_icon.png`, `logo.png`,
  `dark_logo.png`, plus `@2x` versions) are included.
- The dashboard card requests the icon from Home Assistant's brands proxy and
  falls back to a bundled copy on older cores.

### Removed

- The top-level `brands/` folder and its manual-submission instructions, made
  obsolete by native brand serving.

### Notes

- Native icon serving requires Home Assistant 2026.3 or newer. On older
  versions the integration page shows a generic icon; the dashboard card shows
  the iRobot mark regardless. The integration's minimum supported version is
  unchanged at 2025.1.

## [0.3.1] — 2026-07-24

### Fixed

- **CI is green.** Ruff findings resolved (combined nested `with`, exception
  classes renamed to the `*Error` convention, `contextlib.suppress`, list
  comprehensions). hassfest and HACS now run with `ignore: brands`, since the
  integration's brand assets are not yet in the `home-assistant/brands`
  repository — every other check still runs.
- Manifest keys reordered to the sequence hassfest expects.

### Added

- Brand icon and logo (`brands/`), sized for a `home-assistant/brands`
  submission, plus instructions in `brands/README.md`.
- The dashboard card header now shows the iRobot icon.
- `pyproject.toml` pins the Ruff ruleset so local and CI linting match.
- `.gitignore` keeps `__pycache__` and build artifacts out of the repo (a stale
  `.pyc` had been tripping the linter).

## [0.3.0] — 2026-07-24

### Added

- **Dashboard card** (`custom:irobot-advanced-card`) with Control, Map,
  Obstacles and History tabs — commands, suction level, per-room cleaning
  chips, the live map, a clickable obstacle gallery, and recent mission
  records.
- **Sidebar panel** showing every configured robot on one page.
- The card is served from the integration itself and registered as a frontend
  module, so it appears in the Lovelace card picker with no separate plugin
  install.
- `sensor.*_total_missions` now carries a `recent_missions` attribute holding
  the ten most recent runs, trimmed to the fields the card renders.

## [0.2.2] — 2026-07-24

### Fixed

- `OptionsFlow` no longer assigns `self.config_entry` in its constructor. That
  attribute is a read-only property on current Home Assistant releases, so
  opening the integration's options raised `AttributeError` — the same class of
  bug as the coordinator's `name` in 0.2.1.
- Discovery service-info imports fall back to their pre-2025.1 locations
  instead of raising at import time, which surfaced in the UI as
  "Config flow could not be loaded: 500 Internal Server Error".

### Changed

- Minimum Home Assistant version corrected to **2025.1**. The previous floor of
  2024.10 was wrong: `VacuumActivity` and the `helpers.service_info` modules
  both arrived in 2025.1.

### Notes

- Upgrading in place can leave stale bytecode behind. If setup fails with a
  traceback whose line numbers don't match the installed files, remove
  `custom_components/irobot_advanced/__pycache__/` and fully restart Home
  Assistant — reloading the integration is not sufficient.

## [0.2.1] — 2026-07-24

### Fixed

- **Setup failed with `property 'name' of 'IRobotCoordinator' object has no
  setter`.** The coordinator exposed a read-only `name` property, which clashed
  with the `self.name` assignment in `DataUpdateCoordinator.__init__`. Renamed
  to `robot_name`. This blocked setup entirely on affected installs.
- The coordinator now passes `config_entry` to its parent constructor, which
  recent Home Assistant releases require before
  `async_config_entry_first_refresh()` will run.
- Added the missing `async_migrate_entry` handler. Config entries created by
  0.1.x declared schema version 1 while the flow advertised version 2, so those
  entries refused to load after upgrading.

## [0.2.0] — 2026-07-24

Cloud authentication is now fully automatic, and setup is largely hands-off.

### Added

- **Automatic sign-in.** The integration retrieves its identity-provider
  configuration from iRobot's unauthenticated discovery endpoint, authenticates
  with an account email and password, and renews credentials on its own.
- **Automatic local key provisioning.** The sign-in response includes each
  robot's local key, so HOME-button pairing is no longer required when signing
  in.
- **Auto-discovery** by DHCP hostname (`roomba-*`, `irobot-*`, `braava-*`) and
  by mDNS `_mqtt._tcp` advertisement.
- **Zero-prompt setup for additional robots.** When one robot from an account is
  already configured, discovered siblings reuse the stored credentials and are
  added without any questions. Remaining robots are queued as discovered devices
  after the first is added.
- **Shared authentication.** All robots on one account share a single sign-in
  and a single credential-refresh cycle, instead of one per robot.
- **Reauthentication flow** when the account password changes.
- **Reconfigure flow** for changing a robot's IP address without removing it.
- **Diagnostics** with credentials, BLIDs, MAC addresses and network names
  redacted, including the field names returned by the cloud to aid debugging.
- `sigv4.py`, a dependency-free AWS Signature V4 signer, verified against AWS's
  published `get-vanilla` test vector.
- CI running Home Assistant hassfest, HACS validation and Ruff.

### Changed

- **BREAKING.** Cloud access no longer uses a manually captured bearer token.
  Existing entries are migrated automatically: the token is discarded and cloud
  features are switched off. Re-enable them from the integration options by
  signing in. Local control is unaffected.
- Cloud requests are now AWS SigV4-signed against API Gateway rather than sent
  with a bearer token — the previous approach would have been rejected by the
  service.
- The API Gateway stage is taken from the discovered endpoint rather than
  hardcoded, so non-default deployments work.
- DHCP discovery updates a robot's stored IP address in place when its lease
  changes.
- Config entry schema version raised to 2.

### Documentation

- README rewritten for a general audience.
- `PROTOCOL.md` section 2 rewritten: the identity-provider key is absent from
  the application binary but is served by the discovery endpoint, so no traffic
  interception is needed.

## [0.1.0] — 2026-07-23

Initial release.

### Added

- Local-push control over the robot's LAN MQTT interface, including UDP
  discovery, the HOME-button key exchange, and a persistent TLS session.
- `vacuum` entity with full state machine, fan speed and raw command
  passthrough.
- 13 sensors: battery, phase, cycle, error, area cleaned, mission runtime, last
  mission start, total missions, total runtime, Wi-Fi signal, obstacle count,
  map count and schedule.
- 6 binary sensors and 5 configuration switches.
- `select` entity for starting a room-targeted clean.
- Map camera rendering the persistent map with the robot's live position.
- Five rolling obstacle snapshot `image` entities.
- Services: `clean_rooms`, `set_schedule`, `empty_bin`, `locate_robot` and
  `refresh_maps`.
- `PROTOCOL.md` documenting the discovery, MQTT, map, schedule and live-view
  protocols.

[Unreleased]: https://github.com/sam3gp8/ha-irobot-advanced/compare/v0.6.8...HEAD
[0.6.8]: https://github.com/sam3gp8/ha-irobot-advanced/compare/v0.6.7...v0.6.8
[0.6.7]: https://github.com/sam3gp8/ha-irobot-advanced/compare/v0.6.6...v0.6.7
[0.6.6]: https://github.com/sam3gp8/ha-irobot-advanced/compare/v0.6.5...v0.6.6
[0.6.5]: https://github.com/sam3gp8/ha-irobot-advanced/compare/v0.6.4...v0.6.5
[0.6.4]: https://github.com/sam3gp8/ha-irobot-advanced/compare/v0.6.3...v0.6.4
[0.6.3]: https://github.com/sam3gp8/ha-irobot-advanced/compare/v0.6.2...v0.6.3
[0.6.2]: https://github.com/sam3gp8/ha-irobot-advanced/compare/v0.6.1...v0.6.2
[0.6.1]: https://github.com/sam3gp8/ha-irobot-advanced/compare/v0.6.0...v0.6.1
[0.6.0]: https://github.com/sam3gp8/ha-irobot-advanced/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/sam3gp8/ha-irobot-advanced/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/sam3gp8/ha-irobot-advanced/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/sam3gp8/ha-irobot-advanced/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/sam3gp8/ha-irobot-advanced/compare/v0.2.2...v0.3.0
[0.2.2]: https://github.com/sam3gp8/ha-irobot-advanced/compare/v0.2.1...v0.2.2
[0.2.1]: https://github.com/sam3gp8/ha-irobot-advanced/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/sam3gp8/ha-irobot-advanced/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/sam3gp8/ha-irobot-advanced/releases/tag/v0.1.0
