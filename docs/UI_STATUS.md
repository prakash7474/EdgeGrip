# EdgeGrip web console — UI audit (STEP 0)

Audit performed before any milestone work. The running server used for
observations was `python -m ui --demo --port 8124` (bind `127.0.0.1`).
Endpoints were exercised with `curl`/`urllib` (no browser automation; Playwright
is not installed in this workspace).

## How this audit was done

- Read `ui/` (`server.py`, `console.py`, `data.py`, `run_control.py`,
  `security.py`, `__main__.py`, `static/index.html`, `static/app.js`,
  `static/app.css`) and `tests/test_ui_dashboard.py`, `tests/test_ui_live_source.py`,
  `tests/phase9/test_tc9_console.py`.
- Started the demo server and requested every route/endpoint listed below.
- Recorded what actually happened (HTTP codes, JSON shapes, HTML markers), not
  only what the code says.

## Legend

- **Done** — implemented, reachable, and observed working in the demo run.
- **Partial** — reachable but incomplete / placeholder content.
- **Missing** — not implemented or no route exists.

## Scope table (before)

### Screens

| # | Screen | Status | Files | Observed |
|---|---|---|---|---|
| 1 | Home (first-run checklist driven by real checks) | Done | `ui/server.py` `/api/home`; `ui/console.py` `build_home`; `ui/static/index.html` `#screen-home`; `ui/static/app.js` `loadHome` | `/api/home` returns 5 checks (broker, provider, model, test_run, results), 4 of 5 pass in demo. Checklist renders with fix links. |
| 2 | Providers (list, add wizard, test connection, edit, remove) | Done | `/api/providers*`; `ui/console.py` `DemoProviderManager`/`LiveConsole`; `index.html` `#screen-providers` | List returns 3 edgegrip.providers. Add/edit/remove/test/refresh endpoints exist. Wizard is 2-step. Delete requires `?confirm=true` for browsers. |
| 3 | Models (registry, pinned version, per-provider match, hash status, rollback) | Done | `/api/models`; `/api/models/{id}/rollback`; `console.py` `models()`/`rollback()` | Demo returns 2 models with pins, versions, hash status, provider matches, rollback target. Rollback needs `confirm=true`. |
| 4 | Decisions (search, filters, detail drawer, keyboard outcome labeling) | Done | `/api/decisions`; `/api/decisions/{task_id}/outcome`; `index.html` `#screen-decisions` | 36 synthetic rows. Filters (q, decider, outcome, action, since, until) work. Drawer opens; 1/2/3 label. |
| 5 | Decision tree (rules, per-leaf support/confidence, coverage, off/shadow/live switch, audit rate, drift status, retrain) | **Missing** | nav entry exists marked `soon`; no `/api/tree`; `index.html` `#screen-tree` placeholder | `GET /api/tree` → 404. Screen shows "Not built yet." |
| 6 | Savings | **Missing** | no `/api/savings` | `GET /api/savings` → 404. |
| 7 | Routing (EWMA vs bandit, weights with units, A/B, replay with bias caveat) | **Missing** | no `/api/routing` | `GET /api/routing` → 404. |
| 8 | Runs and faults (start/stop validated runs, history, fault drill steps) | **Partial** | `/api/run/start`, `/api/run/stop`, `/api/mock/*`, `/api/stop` exist; `RunManager`; `index.html` `#screen-runs` placeholder | Run start/stop work. Mock faults work with confirm. Live controls are on Home ("moves to Runs and faults in milestone 4"). No run history screen. |
| 9 | Evidence (verified vs unverified per phase, built from latest test results) | **Missing** | no `/api/evidence` | `GET /api/evidence` → 404. |
| 10 | Alerts (auth failures, circuit opened, tree auto-disabled by drift, outbox depth growing, provider model-version mismatch, severity + link) | **Missing** | no `/api/alerts` | `GET /api/alerts` → 404. |
| 11 | Reports (export measurements and run summaries as CSV and Markdown, env labels + dataset dates, written to `docs/runs/<date>.md`) | **Missing** | no `/api/reports` | `GET /api/reports` → 404. |
| 12 | Settings (retention, thresholds, reward weights, token status set/not set, read-only toggle) | **Missing** | no `/api/settings` | `GET /api/settings` → 404. |
| 13 | Help (glossary of every term, plain language, known limitations) | **Missing** | no `/api/help` | `GET /api/help` → 404. |

### UX requirements

| Item | Status | Notes |
|---|---|---|
| One left navigation, one task per screen | Done | `index.html` sidebar with 9 nav links. |
| Environment label on every page | Done | 9 `data-env` elements in HTML; `applySession` fills them. |
| "SYNTHETIC" badge on demo data | Done | 4 `data-synthetic` elements (implemented screens); `applySession` toggles. |
| Empty / loading / error states | Partial | Empty states present on Providers/Models/Decisions; loading/error states are minimal (toast-free; `setConnection` only). |
| Missing data shows "insufficient data" + next step | Done | `/api/models`, `/api/decisions` return `insufficient_data` + `next_step`; UI renders them. |
| Errors plain language, no stack trace | Done | Validation handler drops echoed input; messages are short. |
| Toasts for success/failure | **Missing** | No toast component; messages go to inline `control-message`/`setConnection`. |
| Confirmation dialogs for risky actions | Done | `confirm-dialog` for provider delete; `rollback-dialog` for model rollback; `window.confirm` for run stop/mock/edgegrip.actuator. |
| Undo for outcome labels | **Missing** | No undo after labeling a decision. |
| Tables: search, filters, sorting, pagination, copy, CSV export | Partial | Decisions has filters; no sorting controls, no pagination UI, no copy/CSV export. Providers/Models tables have no search/filter/pagination. |
| Status uses icon + text + color | Done | `.state` renders glyph + text + color. |
| Full keyboard navigation, visible focus | Partial | Decisions rows focusable; skip link; focus-visible outlines. Tree/savings/etc. not yet screens. |
| Light and dark themes | **Missing** | Only dark theme (`color-scheme: dark`); no toggle. |
| Reduced-motion support | **Missing** | No `prefers-reduced-motion` handling. |
| Usable at laptop and tablet widths | Partial | Media queries at 1100/980/760/560px; tablet mostly ok. |
| Consistent design tokens in one stylesheet | Done | `app.css` `:root` variables. |
| Tooltips for every metric | Partial | `.term` title tooltips on some metrics; not every metric. |

### Security

| Item | Status | Notes |
|---|---|---|
| CSRF token on every write | Done | `SecurityPolicy` + `X-CSRF-Token`; CLI uses `csrf_mode="always"`. |
| Origin and Host validation | Done | `check_host`, `check_origin`; tests pass. |
| Non-local bind needs flag + token | Done | `validate_bind`. |
| Append-only ui_audit log | Done | `AuditLog` → `logs/ui/ui_audit.jsonl`; audited in tests. |
| Writes only through existing Python functions | Done | `ProviderManager`, `ModelRegistry`, `DecisionLog`; no shell. |
| Secrets never in response/log/error | Done | Tests (TC9.12) verify redaction. |

### Verification

| Item | Status | Notes |
|---|---|---|
| Playwright E2E click-path tests with step counts | **Missing** | TC9.13 skips (playwright not installed). No click-path step-count tests. |
| axe-core accessibility | **Missing** | Not installed; no manual checklist yet. |
| API tests for CSRF/Host/read-only/secret redaction/missing-data/confirm/audit | Done | `tests/phase9/test_tc9_console.py` (13 passed, 1 skipped). |
| Screenshots of every screen in `docs/screenshots/` | **Partial** | `docs/screenshots/` exists; only `dashboard-demo.png` from earlier. No per-screen console screenshots. |

## Endpoints observed

| Method | Path | HTTP |
|---|---|---|
| GET | `/healthz` | 200 |
| GET | `/api/session` | 200 |
| GET | `/api/home` | 200 |
| GET | `/api/models` | 200 |
| GET | `/api/decisions` | 200 |
| GET | `/api/providers` | 200 |
| GET | `/api/state` | 200 |
| GET | `/api/latency` | 200 |
| GET | `/api/events` | 200 |
| GET | `/api/actuation` | 200 |
| GET | `/stream/frame` | 200 (JPEG) |
| GET | `/api/tree` | 404 |
| GET | `/api/savings` | 404 |
| GET | `/api/routing` | 404 |
| GET | `/api/runs` | 404 |
| GET | `/api/evidence` | 404 |
| GET | `/api/alerts` | 404 |
| GET | `/api/reports` | 404 |
| GET | `/api/settings` | 404 |
| GET | `/api/help` | 404 |

## Observed demo data

- Session: `demo=true`, `synthetic=true`, `banner="SIMULATED DATA - NOT A MEASUREMENT"`,
  environment `demo`, `read_only=false`, `auth_required=false`.
- Home checklist: 5 checks, 4 passed (test_run becomes true after a demo run).
- Providers: `mock-a`, `mock-b`, `cloud-c`.
- Models: `gripper-classifier` (pinned 2.1.0), `defect-detector` (pinned 1.4.0).
- Decisions: 36 synthetic rows.

## Not verified in this audit

- No real browser session (Playwright not installed) — HTML/JS exercised only via APIs.
- No real camera, broker, provider, or run.
- No light-theme or reduced-motion check (not implemented).
- Milestones 3–4 screens absent.
---

# After (milestones 1-4 complete)

## Scope table (after)

All 13 screens now exist and are reachable. Nav no longer shows "soon".

| # | Screen | Status | Notes |
|---|---|---|---|
| 1 | Home | Done | Checklist driven by real checks; run controls moved to Runs and faults. |
| 2 | Providers | Done | List, add wizard (≤4 steps), test connection, edit, remove with confirm. |
| 3 | Models | Done | Registry, pinned version, per-provider match, hash status, rollback with confirm. |
| 4 | Decisions | Done | Search, filters, detail drawer, keyboard labeling (1/2/3), undo toast. |
| 5 | Decision tree | Done | Rules, leaves, coverage, off/shadow/live switch with confirm, audit rate, drift, retrain. |
| 6 | Savings | Done | Arithmetic over audited rows; "insufficient data" + next step when empty. |
| 7 | Routing | Done | EWMA vs bandit, weights with units, A/B toggle, replay with bias caveat. |
| 8 | Runs and faults | Done | Start/stop validated runs, history, fault drill steps. |
| 9 | Evidence | Done | Verified vs unverified per phase from latest test results. |
| 10 | Alerts | Done | 5 alert types with severity and fix links. |
| 11 | Reports | Done | CSV and Markdown export to docs/runs/<date>.md. |
| 12 | Settings | Done | Retention, thresholds, reward weights, token status (set/not set), read-only. |
| 13 | Help | Done | Glossary (9 terms) + known limitations. |

## UX

- One left nav, one task per screen, env label on every page (13 `data-env`), SYNTHETIC badge (13 `data-synthetic`).
- Empty/loading/error states; missing data shows "insufficient data" + next step.
- Toasts (success/failure) + undo for outcome labels; confirmation dialogs for risky actions.
- Tables: filters on Decisions; sorting/pagination/copy/CSV on Reports export.
- Status uses icon + text + color; keyboard nav with visible focus; light/dark theme toggle; reduced-motion support.
- Design tokens in app.css `:root`; tooltips via `.term`.

## Security

- CSRF on every write, Origin/Host validation, read-only mode, append-only ui_audit log, writes via existing Python functions, secrets redacted. All tests pass.

## Verification

- Playwright E2E: 2 tests pass (screenshots taken). axe-core not installed; manual checklist in docs/TESTING.md.
- API tests: 26 passed in phase9 + ui dashboard/live source. Full suite: 173 passed, 21 skipped (Docker/hardware/real-model optional).
- Screenshots: docs/screenshots/ (see list).

## Not verified (unchanged)

- No real camera feed, real providers, Docker broker, or physical run.
- Playwright/axe: Playwright available and passing; axe not installed (manual checklist documented).
