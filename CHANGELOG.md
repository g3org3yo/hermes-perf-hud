# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project adheres
to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.1.4] — 2026-12-28

### Fixed
- **Strict base-URL validation**: scheme-less URLs are only accepted when they
  parse as valid http(s); userinfo (`user:pass@`) is rejected scheme-less and
  stripped with an explicit scheme; IPv6 literals keep their brackets and port;
  malformed hosts/ports are rejected instead of sliced.
- **Profile-bound invalidation**: session delete and Clear history now invalidate
  loaded plan-dashboard state under the store lock regardless of
  `history_enabled`, with a generation counter and per-session tombstones so a
  stale writer cannot resurrect deleted records (in-process; cross-process
  writers remain covered by the on-disk scrub).
- **Polling hardening**: the standalone dashboard clamps its poll interval to a
  1 s minimum; the desktop bridge pauses while the window is hidden and resumes
  on visibility change.
- `status()` now reports the actual plugin version (was stuck at 1.1.2).

## [1.1.3] — 2026-12-25

### Fixed

- **Version consistency**: `dashboard/manifest.json` and `pyproject.toml` now report 1.1.3,
  matching `plugin.yaml` (they were stale at 1.1.1 in the v1.1.2 artifacts). Release zips
  rebuilt from the corrected tree; v1.1.2 tag/release left untouched as published.

## [1.1.2] — 2026-12-25

### Fixed

- **Session deletion now reaches the Plan Dashboard**: deleting a session (and
  Clear history) also removes its id/title records from every writer's
  `plan-dashboard/state-*.json` and `archive.json`, not just `history.json`.
  Clear history wipes the Plan Dashboard folder even when the page is disabled.
- **One collector per profile**: each profile's `configure()` keeps its own
  store keyed by data dir; hook events are routed to the store that owns their
  session (via existing records or the profile's session database), so one
  profile's sessions can never land in another's folder.
- **Provider addresses never carry logins**: stored and returned `base_url`
  values keep only scheme, host and path — userinfo, query strings and fragments
  are dropped before anything is written.
- `status()` now reports the real plugin version (was stuck at 1.0.0).

## [1.1.1] — 2026-12-25

### Changed

- **Gateway / Plan dashboard model cards**: deterministic ordering with a pinned
  top-3 group (most recently active models, tie-break by route id) shown under a
  "Pinned · Recent" header with a badge on each card, followed by an "Unpinned"
  section with up to 6 distinct models. Ordering is cached and only recomputed
  when a route's last-seen timestamp changes, so stream ticks never reshuffle the
  grid; sparklines keep stable positions.

## [1.1.0] — 2026-12-21

### Added

- **Gateway / Plan dashboard**: full page at `/perf-hud/plans` registered through
  the official `ROUTES_AREA` and `SIDEBAR_NAV_AREA` SDK (plus legacy `/perf-hud`
  Dashboard tab), with one card per channel and model, live active-call estimates,
  confirmed decode rates, full-API TPS, median TTFT, token/cache/reasoning totals,
  errors and recent calls.
- Passive stream observers (`on_stream_start`, `on_stream_delta`, `on_stream_end`) and
  auxiliary-call observers. Stream handlers retain only `len(delta)`, never its text.
- Local endpoint grouping for loopback, RFC1918, `.local` and common container hosts.
- Per-process JSON snapshots with merged, de-duplicated reads for Gateway/Desktop or
  isolated-worker deployments, plus automatic compaction of stale `state-*.json`
  writer files into `archive.json` without losing history.
- `GET /plan-dashboard`, `/plan-dashboard/source` and `/plan-dashboard/status` REST routes.
- **Session token accounting**: token totals and per-session decode/full-API rates with read-only title/source
  resolution from the profile's `state.db` (resolved via `HERMES_HOME` or `plugin-data` sibling path) and session-ID fallbacks; rate windows stay per-route.
- **`plan_dashboard_enabled`** config option (`true` by default) to disable the Plan Dashboard
  page and multi-channel stream collector while keeping the status-bar chip active.
- Dashboard and API tests covering channel classification, rate formulas, short-stream
  suppression, errors, stream privacy, stale calls, writer compaction, config toggling,
  and multi-process merging (85 tests total).

### Security & Compatibility

- Embedded the Desktop Plan Dashboard inside `@hermes/plugin-sdk`'s `SandboxedFrame`
  (`data:` URL, `sandbox="allow-scripts"`, `postMessage` snapshot bridge) instead of a
  raw `<iframe>`.
- Removed legacy `window.__HERMES_SESSION_TOKEN__` reading from `plan-dashboard.html`;
  standalone HTTP mode uses same-origin cookie auth (`credentials: "include"`).
- Bounded `_SESSION_CACHE` (`MAX_SESSION_CACHE = 512`), pruned stale `_active` entries
  using wall-clock `recorded_at`, and preserved active-only routes in `public_snapshot`.

## [1.0.0] — 2026-10-28

First public release. Verified against a packaged Hermes Desktop build
(`v0.22.5+`): chip, popover, history and both benchmarking controls exercised in
real sessions.

### Added

- **Status-bar chip** in `STATUSBAR_AREAS.right`, showing one of `tps`,
  `tps_ttft` or `calls` at rest, with a live value that follows the turn.
- **Statistics popover**: TPS, Session Avg TPS, TTFT (median + mean and sample
  count), LLM calls, turns, input/output/cache-read/cache-write/reasoning tokens,
  cache hit rate, tool time and its share, per-tool breakdown, model, provider,
  session duration and API errors.
- **`TPS` (core-compatible)**: `Σ output_tokens / Σ api_duration` over the last
  10 completed API calls — the same window and arithmetic as
  `agent/turn_usage.py` and the CLI status bar.
- **`Session Avg TPS`**: the same ratio over every call in the session, shown
  under its own label and never as "TPS".
- **TTFT** from `first_chunk_at − started_at`, median of real samples only.
- **Local history** (on by default): one JSON file per profile, capped at 50
  sessions, containing performance metadata only — model, provider, timestamps,
  duration, TTFT, core TPS, token counts, cache hit rate, tool time, LLM calls.
  Written atomically through an allow-list; a corrupt file is quarantined instead
  of crashing the host.
- **Benchmarking controls**: *Reset current statistics* (plugin aggregation only —
  Hermes session state untouched) and *Clear history*.
- **Live push** to the desktop over the public
  `hermes_cli.plugin_events.broadcast_plugin_event` bridge, throttled, with a
  REST polling fallback (`GET /api/plugins/perf-hud/snapshot`).
- **REST surface**: `/snapshot`, `/sessions`, `/history`, `/config` (GET/POST),
  `/reset`, `/clear-history`, `/status`.
- **Configuration** through the plugin's own `plugins.entries.perf-hud.settings.*`
  subtree: `chip_enabled`, `chip_metric`, `history_enabled`,
  `history_max_sessions`, `poll_ms`, `broadcast_min_interval_ms`.
- **Documentation**: `README.md`, `docs/ARCHITECTURE.md`, `docs/METRICS.md`.
- **Tests**: 65 tests on stdlib `unittest`, covering the pure aggregation layer,
  the history store, the runtime (including bridge-failure isolation and the
  "reset must not touch Hermes state" contract) and the FastAPI router.

### Notes

- Hermes core is **not** modified. The plugin uses documented seams only:
  `ctx.register_hook`, `ctx.get_config` / `ctx.set_config`, `ctx.state.data_dir`,
  `broadcast_plugin_event`, the plugin `APIRouter` mount, and the Desktop
  `@hermes/plugin-sdk`.
- All nine observer hooks are read-only: no handler returns a value, blocks a
  tool, or mutates a message. Disabling the plugin cannot change how a turn runs.
- No provider or third-party requests are made by this plugin. The only outbound path is
  the in-process desktop bridge; its HTML page polls only the local Hermes Dashboard.
- Requires Hermes `>=0.22.5` (the first release whose desktop SDK exposes
  `STATUSBAR_AREAS`).
- The desktop half is materialised into `<HERMES_HOME>/desktop-plugins/` by the
  Electron app at startup, so the chip appears after one restart.
