# 📋 Changelog

All notable changes and user-facing improvements to the **ADB mDNS** integration are documented in this file.

---

## [1.0.4] - 2026-12-15 — 🎛️ State Rules, File Transfer, Health & mDNS Hardening

This release achieves feature parity with core Android TV workflows by adding custom per-app state detection rules, an Options Flow UI for managing apps and rules, `learn_sendevent`, native ADB `sync:` file transfer (`download`/`upload`), idempotent mute handling, and hardened Bluetooth/mDNS/setup reliability (#5).

### 🌟 What's New & Fixed

- 🎛️ **Custom State Detection Rules & Options UI**:
  - **Per-App State Rules Engine**: Added `tv/state_rules.py` supporting custom per-app rules (`idle`, `off`, `playing`, `paused`, `standby`, `media_session_state`, `audio_state`, and conditional mappings on `media_session_state`, `wake_lock_size`, and `audio_state`).
  - **Options Flow Apps & Rules Management**: Expanded **Configure** with dedicated sub-menus to add/remove custom app mappings and per-app state detection rules live.

- 🛠️ **New Automation Services (`learn_sendevent`, `download`, `upload`)**:
  - **`adb_mdns.learn_sendevent`**: Captures remote `getevent` input, converts it into replayable `sendevent` ADB commands, updates `adb_response`, and posts a persistent notification.
  - **`adb_mdns.download` & `adb_mdns.upload`**: Added native ADB `sync:` protocol (`STAT`/`RECV`/`SEND`/`DATA`/`DONE`) over TLS 1.3 (`core/sync.py`) with Home Assistant `allowlist_external_dirs` validation.
  - **Idempotent Mute**: `media_player.volume_mute` now checks current mute state before sending `VOLUME_MUTE` so repeated mute/unmute calls stay idempotent.

- 🩺 **Health Poll, Setup & mDNS Discovery Hardening (#5)**:
  - **Bounded Bluetooth Dumpsys**: Replaced triple `dumpsys bluetooth_manager` calls with a single-pass bounded `awk` filter that drops unbonded BLE `DatabaseManager` noise, trims metadata blobs, and isolates policy vs A2DP/HID caps so `A2dpStateMachine` and `HidHostService` are never starved.
  - **Health Failure & Recovery Logging**: Surfaced first health-poll failure at `WARNING` (deduplicated to `DEBUG` on repeats) and logged recovery once at `INFO`.
  - **Clean Setup-Retry Unload**: Unloaded coordinator resources if `async_setup_entry` fails during first refresh or platform forwarding to prevent `AsyncServiceBrowser` and background task leaks on `setup_retry`.
  - **Resilient mDNS Address Matching**: Kept the active host or preferred non-link-local IPv4 over `fe80::` IPv6 on serial match, and ignored `ServiceStateChange.Removed` events.

- 🧪 **Test Architecture & CI Matrix**:
  - Refactored tests into layer-mirrored subpackages (`tests/core/`, `tests/coordinator/`, `tests/flow/`, `tests/platforms/`, `tests/services/`, `tests/journeys/`) with AST architecture guards and end-to-end journey tests (`96 passed`, `95%` coverage).
  - Aligned Zeroconf typing and test mocks with `homeassistant-stubs` and added `--ci` matrix support (`Python 3.13` mypy + `Python 3.12` pytest) to `scripts/verify.sh`.

---

## [1.0.3] - 2026-12-10 — 🔒 Security Hardening, Live Options & HA Core Alignment

This release fixes `MappingProxyType` options handling for sub-10s polling (#2), hardens TLS 1.3 transport and CI security, aligns lifecycle/diagnostics with Home Assistant Core patterns, and raises test coverage to 95%.

### 🌟 What's New & Fixed

- ⚙️ **Options & Live Reload (#2)**:
  - **Honored `MappingProxyType` Options**: Added `get_entry_option()` so all runtime options (`scan_interval`, `health_interval`, `screencap_interval`, `key_delay`, `key_repeat`, `apps`, `exclude_unnamed_apps`) are honored in real Home Assistant where `entry.options` is a `MappingProxyType`.
  - **In-Place Live Option Updates**: Changing integration options now applies `update_interval`, screencap settings, and entity listeners live without tearing down the active ADB TLS 1.3 connection.
  - **Screencap Disabled by Default**: Changed `DEFAULT_SCREENCAP_INTERVAL` from `30s` to `0` (disabled) and cleared cached artwork when disabled or powered off so stale screenshots are never served.

- 🎬 **Playback, Power & Window Parsing Resilience**:
  - **Audio Playback State Fallback**: Added single-pass `dumpsys audio` `awk` extraction (`##AUDIO_STATE`) and `parse_audio_playback_state()` to report `PLAYING` / `PAUSED` for non-launcher apps when `MediaSession` is missing or idle.
  - **Fast-Poll Short-Circuiting**: Added `-m1` short-circuiting to `dumpsys power` and `dumpsys audio`, plus transient `"Failed to write while dumping service"` single-retry protection so sleeping devices do not falsely flip to `ON`.
  - **Android 11–14 Window Fallback**: Expanded `##WIN` fallback and `parse_foreground()` regexes for `mFocusedApp`, `imeLayeringTarget`, `imeInputTarget`, `imeControlTarget`, and `mInputMethod(Input)?Target`.

- 🛡️ **Action Error Handling & Lifecycle**:
  - **Translated Action Exceptions & Recovery**: Added a shared `_async_shell()` command wrapper that disconnects stale sockets on transport/timeout errors, triggers Home Assistant reauth on `AdbAuthError`, tolerates offline ADB right after sending Wake-on-LAN in `async_power_on()`, and raises translated `HomeAssistantError`s.
  - **Clean Shutdown**: Registered `EVENT_HOMEASSISTANT_STOP` to unload the coordinator and close the ADB TLS socket cleanly on Home Assistant stop/restart.
  - **Quality Scale & Device Registry**: Updated device identifier migrations from deprecated `merge_identifiers` to `new_identifiers`, added `async_remove_config_entry_device` (`stale-devices`), added `PARALLEL_UPDATES` across all remaining platforms, deduplicated unavailable/recovery logging, and kept diagnostic connectivity/status/debug entities available while offline.

- 🔒 **Security & Supply-Chain Hardening**:
  - **Mandatory `STLS` & TLS 1.3 Floor**: `AndroidTvAdbClient.connect()` now requires `STLS` negotiation and refuses plaintext `CNXN` downgrades; `core/crypto.py` and `core/pairing.py` enforce TLS 1.3 minimum protocol versions.
  - **CI/CD & Vulnerability Policy**: Added `SECURITY.md`, scoped `permissions: contents: read` on CI workflows, hardened `release.yml` shell environment variables, and configured 7-day supply-chain cooldowns and grouped PRs in `.github/dependabot.yml`.

- 🏛️ **HA Core Lifecycle, MAC Filtering & Diagnostics**:
  - **Service Setup & Unload Order**: Registered domain services once in `async_setup()` (`action-setup`), removed redundant `hass.data[DOMAIN]` storage in favor of `entry.runtime_data`, unloaded platforms before tearing down the coordinator, and switched key loading to `hass.async_add_executor_job()`.
  - **Placeholder MAC Filtering**: Added `normalize_mac()` to reject broadcast/placeholder MACs (`ff:ff:ff:ff:ff:ff`, `02:00:00:00:00:00`, `00:00:00:00:00:00`) before registering `CONNECTION_NETWORK_MAC`.
  - **Enriched Diagnostics**: Included redacted Home Assistant device registry and entity registry/state snapshots in `diagnostics.py`.

- 🧪 **Typing, CI & Test Coverage**:
  - Enabled strict `mypy` checking (`0` errors), expanded Ruff/Bandit checks, hardened `.gitignore`, added HA <2025.2 `ZeroconfServiceInfo` import fallback, expanded the unit test suite to **113 passed (95% coverage)** including full SPAKE2 + TLS 1.3 pairing tests, and marked Silver-tier `test-coverage: done` in `quality_scale.yaml`.

---

## [1.0.2] - 2026-12-02 — ⚡ Sub-Second Polling, Zeroconf Discovery & Transport Reliability

This release eliminates poll-latency bottlenecks for responsive cinema automations, adds native Zeroconf auto-discovery with reauth integration, and hardens ADB stream transport and MediaSession detection.

### 🌟 What's New & Fixed

- ⚡ **Fast Polling & Playback Reactivity (#2)**:
  - **Eliminated Full-Timeout Stream Read Lag**: Updated `AndroidTvAdbClient._read_stream()` to finish immediately on sentinel/CLSE completion rather than waiting out the full command timeout (fixing ~22.5s poll durations).
  - **Decoupled Slow-Tier Tasks**: Moved periodic health telemetry, installed-app refreshes, and screencap captures into single-flight background tasks so fast status polls stay sub-second.
  - **DRM Screencap Retry Fix**: Stamped screencap attempt timestamps unconditionally and dropped empty-buffer retries, preventing `FLAG_SECURE` apps (Prime Video, Disney+, Netflix) from re-triggering `screencap -p` on every fast poll.
  - **1-Second Minimum Poll Interval**: Lowered `scan_interval` minimum from `3s` to `1s` in **Configure → Polling** for snappier cinema light automations.
  - **Conditional Window Dump**: Fast-poll shell command now runs `dumpsys window` only as a fallback when `dumpsys activity activities` returns empty.

- 🎬 **MediaSession Accuracy & Controls**:
  - **Multi-Session Shadowing Fix**: `pick_media_session()` now ranks foreground sessions by playback activity so an idle `active=true` control session on the same app no longer masks an active `PLAYING` session.
  - **Post-Command Settle Delay**: Added a brief `0.3s` pause before refreshing after media playback and volume key commands so Home Assistant reflects the updated state on the first refresh.
  - **Session State Attribute**: Exposed `media_session_state` in `media_player` `extra_state_attributes`.

- 🔍 **Native Zeroconf Auto-Discovery & Stable Identity**:
  - Added native Zeroconf discovery (`_adb-tls-connect._tcp.local.`) with automatic DHCP IP/port tracking and reauth flow integration (`ConfigEntryAuthFailed`).
  - Decoupled entity `unique_id`s from host IP addresses with automatic registry migration.

- 🛡️ **ADB Transport & Coordinator Resilience**:
  - Added connection mutex (`_connect_lock`), TCP `SO_KEEPALIVE`, monotonic total stream read deadlines, and mid-stream `AdbConnectionError` propagation on unexpected disconnects.
  - Automatically disconnects stale ADB sessions after 3 consecutive timeouts to trigger fresh mDNS port rediscovery.
  - Preserved cached diagnostic telemetry when the TV is `OFF` (asleep) and rate-limited deferred device property fetches.
  - Tracked and cleanly cancelled all background tasks on config entry unload.

- 🧪 **Testing & CI**:
  - Modernized CI workflows with `uv`, added coverage reporting, `codespell`, and unit tests covering entry lifecycle, stream multiplexing/timeouts, and poller resilience.

---

## [1.0.1] - 2026-11-17 — 🎧 Bluetooth Sound Mode, Android 14 Playback & Standards Alignment

This release brings Bluetooth headphone/speaker integration, comprehensive fixes for Android 14 Google TV playback state and volume parsing, and Home Assistant 2026 standards compliance.

### 🌟 What's New & Fixed

- 🎧 **Bluetooth Audio & Headphone Sound Mode**:
  - **Media Player Sound Mode Selector (`sound_mode` / `sound_mode_list`)**: Paired Bluetooth headphones, earphones, and speakers are dynamically discovered and listed in the Sound Mode dropdown alongside primary TV/HDMI output.
  - **Instant Connection & Disconnection**: Selecting a Bluetooth device connects it directly via Google TV's native Slice provider; selecting TV/HDMI output automatically disconnects active Bluetooth headphones.
  - **One-Click Bluetooth Pairing**: Added `button.<device>_pair_bluetooth_accessory` and `adb_mdns.pair_bluetooth` service to jump directly to Android TV's native *"Searching for accessories..."* screen.
  - **Automation Actions**: New `adb_mdns.connect_bluetooth` and `adb_mdns.disconnect_bluetooth` services supporting friendly names or MAC addresses.
  - **Bluetooth Classification & Diagnostics**: Bonded Bluetooth devices are classified into `"audio"` vs `"input"` devices, and `sensor.<device>_bluetooth_devices` now reports active connected counts and audio device lists.

- 🐛 **Android 14 Google TV Fixes**:
  - **Playback State Stuck on Idle (#1)**: Fixed Android 14 `dumpsys media_session` regex where enum values formatted as `state=PLAYING(3)` or `state=PAUSED(2)` caused playback states to fail parsing and default to `idle` while metadata was active.
  - **Volume Level Scaling**: Fixed `STREAM_MUSIC` volume parsing on Android 14 where `Devices: hdmi(400)` failed against parenthesized bitmask entries and caused volume to incorrectly report `1.0` (100%).
  - **Wi-Fi MAC Discovery**: Added `dumpsys wifi` fallback parsing when `ip -o link show` is restricted by Android 14 SELinux policy.
  - **Negative Action Masks**: Supported negative signed action bitmasks (e.g. `actions=-1` on Kodi).

- 🏛️ **Home Assistant Standards Alignment**:
  - `media_position_updated_at` now strictly returns a UTC `datetime` object (`dt_util.utcnow()`) instead of a timestamp float.
  - `media_position` strictly returns an integer in seconds.
  - Exposed native `app_name` property and removed redundant `app_id` attribute from `extra_state_attributes`.
  - Upgraded Device Registry queries to prevent Home Assistant 2026.10 deprecation warnings (`dr.async_entries_for_config_entry`).
  - Cleared `media_image_hash` when the media player is `OFF`.

- 📖 **Documentation & Roadmap**:
  - Clarified reboot behavior in documentation: explains why stock Android resets the Wireless Debugging toggle on cold reboot and how dynamic port tracking reconnects once active.
  - Added architectural plan and roadmap for a companion auto-enabler APK ([`plans/adb_mdns_android_app.md`](https://github.com/stevene1919/adb_mdns/blob/main/TODO.md)).

---

## [1.0.0] - 2026-11-09 — 🚀 Inaugural Release

Welcome to the initial release of **ADB mDNS** — the zero-binary, high-performance Home Assistant custom integration for modern Android TV, Google TV, and Android 11+ streaming devices!

### 🌟 Release Highlights

- 🔒 **Zero-Hassle Wireless Debugging (No USB or Root Required)**:
  - Connects directly to stock Android 11+ Developer Options using native TLS 1.3 encryption and on-screen SPAKE2 PIN pairing.
  - Requires zero command-line tools or external `adb` binaries installed on your Home Assistant host.

- 🔄 **Dynamic mDNS Port Tracking**:
  - Automatically rediscovers and updates rotating connect ports using local Zeroconf discovery (`_adb-tls-connect._tcp.local.`), seamlessly reconnecting whenever Wireless Debugging is enabled without requiring static port setups.

- 🎨 **Rich Media Browser with High-Res App Artwork**:
  - Open Home Assistant's Media Browser to visually browse your installed Android TV apps with official high-resolution brand logos (Netflix, YouTube, Prime Video, Disney+, Plex, Kodi, Spotify, Stan, ABC iview, Twitch, Apple TV+, and more).
  - Launch any streaming app with a single click or through automation actions.

- 🔢 **Numeric Channel Tuning**:
  - Use `media_player.play_media` with `media_type: channel` and numeric channel numbers (e.g. `"102"`) to automatically sequence digit keypresses to your TV or live tuner.

- 🎛️ **Focused 3-Step Options Flow**:
  - Configure your TV easily through dedicated, organized settings menus:
    - **Sources & App Visibility**: Customize app dropdowns and hide unnamed system services.
    - **Polling & Screen Capture**: Tune background refresh intervals and optional screen grab frequency.
    - **Controls & Remote Power**: Adjust keypress repeat delays and configure custom vendor wake/sleep commands.

- ⚡ **Enhanced Reliability & Concurrency Guarding**:
  - Internal packet queuing and per-entity execution guards (`PARALLEL_UPDATES = 1`) prevent socket collisions and ensure smooth, reliable communication even during rapid automation sequences.

- 📺 **Hardware HDMI-CEC Discovery & Keyboard Detection**:
  - Automatically identifies and displays friendly names for connected HDMI-CEC devices (such as game consoles, soundbars, or Blu-ray players).
  - Real-time `binary_sensor.*_keyboard_active` sensor alerts Home Assistant whenever an on-screen text field or search bar is focused on your TV.

- 🧹 **System Care & Performance Tools**:
  - One-click buttons to reclaim storage by trimming temporary app caches (`pm trim-caches 999G`), immediately start your screensaver, or reboot the device.
  - Snappy UI animation switch entity to disable sluggish system animations for a lightning-fast TV experience.
