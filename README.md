# AutoSaarthi

**Techathon 6.0 · Challenge III (Automotive — Hero + M&M)**
Autonomous Predictive Maintenance & Proactive Service Scheduling with a
Manufacturing Feedback Loop.

A Master Agent orchestrates six Worker Agents over a live vehicle telemetry
stream: it predicts component failures, calls the owner with a persuasive
voice agent, books the service slot, follows up for feedback, and feeds
RCA/CAPA insights back to the plant — with every agent action policed by a
UEBA security layer.

> Run it: [`docs/running.md`](docs/running.md) · How the apps were built and tested:
> [`docs/app-completion.tdd.md`](docs/app-completion.tdd.md) · Design system:
> [`docs/design-system.md`](docs/design-system.md) · Sign-in: [`docs/authentication.md`](docs/authentication.md) ·
> Real driving data: [`docs/real-driving.md`](docs/real-driving.md)

---

## Status

| Component | State |
|---|---|
| Fleet screenplay (`simulator/vehicles.yaml`) | ✅ 10 vehicles, 5 degradation models, scripted edge cases |
| Tool registry (`backend/app/tools/`) | ✅ 30 tools registered, typed, UEBA-gated |
| UEBA Layer A — policy matrix | ✅ 7 agents, allow/deny, rate limits, data scope |
| UEBA Layer B — behavioural baseline | ✅ trained per agent on recorded agent runs: IsolationForest + each feature's normal range + the agent's quiet hours. 0.06–0.62% false alarms on held-out traffic, where the cold-start rules it replaces gave 1.3–26%; all 6 simulated attacks caught by Layer B alone. `ml/artifacts/ueba_metrics.json` |
| UEBA Layer C — sequence + injection | ✅ plan deviation + prompt-injection screening |
| Tamper-evident audit log | ✅ SHA-256 hash chain + `/api/ueba/verify-chain` — cross-process safe (`filelock`, see `app/ueba/audit.py`) |
| Red Team harness | ✅ 5 attacks, real calls through the real guard |
| DB schema + seed (10 vehicles, 11 centres, DTC catalog, CAPA ground truth) | ✅ `backend/app/db/` |
| MQTT → Timescale ingest | ✅ `backend/app/ingest.py` — verified live against a real simulator burst |
| Historical parc + service records | ✅ `backend/app/db/history_seed.py` — 510 vehicles, 1169 records across 10 batches |
| ML M1 — health classifier | ✅ DecisionTree (best of 7 models compared), 66.0% acc / 0.656 macro-F1 on synthetic holdout — the known weak point, see `ml/artifacts/m1_metrics.json` |
| ML M2 — component + wear-progress | ✅ XGBoost, **96.2%** component acc, 0.076 progress MAE (≈1.5 days) — **9/10 fleet components** match `vehicles.yaml`, control vehicle correctly silent. A GRU on the raw telemetry was compared (macro-F1 0.954 vs 0.966) and XGBoost stays: `ml/artifacts/m2_sequence_metrics.json` |
| Model training | ✅ `python ml/train/train_all.py` — the trained models are not in git; this rebuilds all of them and leaves the committed metrics untouched |
| ML M3 — demand forecaster | ✅ SARIMAX(1,1,1)(1,1,1,7) + bottom-up predicted-failure load; overload flags + same-city redistribution |
| ML M4 — vehicle anomaly | ✅ predicts each sensor from engine load and speed, and flags what load cannot explain: **99.5%** of early-wear vehicles caught at 0.9% false alarms, where the original IsolationForest caught 2.8%. An LSTM version is in the comparison: `ml/artifacts/m4_metrics.json` |
| Real driving data | ✅ public real OBD-II drives (carOBD: one Toyota Etios; VED: 264 US petrol cars) replayed through the live telemetry feed, and compared with the simulator signal by signal. M4 trained on the simulator flags **100%** of the real Etios's healthy windows; calibrated on that car it flags 2.9% of drives it never saw. No log has a real failure, so M1/M2 stay simulator-trained. Hybrid data (real Etios driving with the simulator's faults added) trains a fault classifier with **2.3%** false alarms on unseen real drives, against 96.5% for one trained on the simulator alone. The backend scores reader-only cars with OBD-only M1/M2 trained on that data (`ml/train/train_obd_models.py`, optional); full-sensor cars keep the original models — **[docs/real-driving.md](docs/real-driving.md)** |
| LangGraph Master + Data Analysis + Diagnosis | ✅ `backend/app/graph/` |
| Customer Engagement + Scheduling agents | ✅ persuasion policy in `config/strategies.yaml`; objection handling re-ranks slots and books for real |
| Feedback agent | ✅ own run + declared plan (G3-authorized); CSAT + write-back closes the loop |
| Mfg Quality / RCA-CAPA | ✅ Fisher exact + Benjamini-Hochberg FDR clustering, CAPA retrieval by sentence embeddings (TF-IDF fallback; `ml/artifacts/capa_search_metrics.json`), grounded 5-Why with citations — rediscovers the hidden ground-truth cluster |
| LLM router | ✅ `backend/app/llm/router.py` — Groq → Gemini → DEMO_MODE fixtures; runs with no API keys |
| Red team (all 5 attacks) | ✅ 5/5 blocking correctly; hash chain verifies |
| **Multi-tenant RBAC (humans/orgs)** | ✅ `config/access_policy.yaml` + `backend/app/auth/` — 8 roles across 5 org kinds, row scoping + PII redaction, **18 isolation tests** |
| **Authentication** | ✅ Email + password, **Google**, **phone number + one-time code** (owners), **TOTP MFA** with recovery codes; per-role sign-in methods; JWT with `iss`/`aud`/`amr`/`scp`, revoked instantly via `token_version`; authenticated WebSocket; fail-closed signing key — **[docs/authentication.md](docs/authentication.md)**, **95% coverage** of the auth code, evidence in [`docs/authentication.tdd.md`](docs/authentication.tdd.md) |
| Principal access log | ✅ `backend/app/auth/audit.py` — who read/changed what, incl. **denied** attempts; queryable by subject ("who touched this VIN") |
| Rate limiting | ✅ `backend/app/auth/ratelimit.py` — login brute-force (per account + per IP, failures only) and per-principal API budget |
| Schema migrations | ✅ Alembic (`backend/migrations/`) — Timescale hypertable objects excluded from autogenerate |
| Pagination | ✅ offset+limit, hard-capped at 200, on every list endpoint (`app/api_common.py`) |
| Async agent-run queue | ✅ `backend/app/jobs.py` — `POST /runs/trigger` returns 202+job id (or `wait:true` for the demo); Postgres-backed, survives client disconnect, orphaned jobs marked `interrupted` on restart |
| Structured logging + correlation ids | ✅ `backend/app/observability.py` — every request gets an id threaded into JSON logs, response headers, and (soon) agent-run attribution |
| Health checks | ✅ `/api/health/live` (dependency-free), `/api/health/ready` (503 if DB/models down), `/api/health` — all three say up/down and nothing else; detail is behind `ueba:read` at `/api/health/detail` |
| CORS / secrets | ✅ configurable via `CORS_ORIGINS` / `JWT_SECRET` env vars, not hardcoded — production **refuses to start** without a strong `JWT_SECRET`; see `.env.example` |
| Global error handling | ✅ unhandled exceptions logged with request id, generic body returned — no internals leak to the client |
| JWT revocation | ✅ `users.token_version`, checked every request alongside the existing membership recheck — `POST /api/auth/logout` (self, all sessions) and `POST /api/auth/users/{id}/revoke-sessions` (admin-forced); **8 tests** in `test_auth_revocation.py` |
| OpenAPI docs | ✅ app description, every endpoint tagged (`ueba`/`redteam`/`tools` were missing) — `/docs` is now a complete, navigable surface |
| REST API for Slides 1–4 | ✅ `backend/app/api_fleet.py` — fleet, vehicle detail, forecast, clusters, CAPA draft, run trigger. Every route permission-guarded and scope-filtered |
| Deterministic demo reset | ✅ `backend/scripts/reset_demo.py` — restores the exact state the slide numbers were computed from |
| Voice | ✅ owner assistant: the browser records a short clip, `POST /api/assistant/transcribe` turns it into text with Groq Whisper (so Hindi and Hinglish work in every browser), and replies are read aloud with `speechSynthesis` — `frontend/src/voice.js`, `backend/app/assistant/speech.py`. Needs `GROQ_API_KEY` |
| Web app | ✅ `frontend/` — React 18 + Tailwind v4: public landing site, owner app (3D car twin, evidence, booking, service history, assistant), staff screens (fleet monitoring, service ops, plant dashboard, security console) and the In-Car Console |
| Phone app | ✅ `mobile/` — Expo SDK 58 owner app: sign-in (email, phone code or Google), home, evidence, booking, history, assistant, account. Shares design tokens and logic with the web app through `packages/`. Push notifications and the Maestro end-to-end flows have not yet been run on a real device |

---

## Quickstart

> **New here?** [`docs/running.md`](docs/running.md) is the step-by-step guide to running the web app and
> the phone app from a fresh checkout, with every sign-in account and a troubleshooting table.
> The short version is below.

```bash
python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                  # add GROQ_API_KEY
python ml/train/train_all.py                          # build the models (not in git); once per machine
npm install                                           # web app and shared packages

docker compose up -d                                  # postgres+timescale, mosquitto

cd backend
uvicorn app.main:app --reload --port 8010
# → http://localhost:8010/docs

# in another terminal: the web app (proxies /api to :8010)
cd frontend && npx vite --port 5173      # → http://localhost:5173
```

### Two policy layers, both enforced

They answer different questions and neither substitutes for the other:

| File | Governs | Question it answers |
|---|---|---|
| `config/agent_policy.yaml` | **Agents** | May the Scheduling Agent *call* `telemetry.read_window`? |
| `config/access_policy.yaml` | **People / orgs** | May this dealer group *see* VIN MH12AB1001 at all? |

They compose. An agent run is bounded by the intersection — the agent's tool
grants **and** the triggering principal's data scope. Agent policy alone would
let one dealer point a legitimately-permissioned agent at a rival's VIN.

Row scoping lives in `app/auth/scope.py`, applied in the data layer rather than
per-endpoint, so a new route cannot forget it. Verified isolation:

| Login (password `autosaarthi`) | Scope | Sees | Owner PII |
|---|---|---|---|
| `admin@autosaarthi.io` | all | 10 | visible |
| `advisor@westernauto.example` | centres | 6 | visible |
| `advisor@southernmotors.example` | centres | 4 | visible |
| `quality@mahindra.example` | brand | 9 | **redacted** |
| `analyst@hero.example` | brand | 1 | **redacted** |
| `ramesh.pawar@example.in` | owned | 1 | redacted |

The two dealer groups sum to the whole parc with zero overlap. The OEM sees
failures across its brand and never an owner's name — which is what lets the
manufacturing feedback loop run on the real parc without handing the plant a
customer database.

```bash
cd backend && python -m pytest tests/test_tenancy.py -q
```

### Authentication

Three ways in, one shared funnel, an optional second factor. Which methods each role may use is in
`config/access_policy.yaml` (`login_methods`, `mfa_required`); which the deployment offers comes from
the environment. Full guide, configuration and known limitations: **[docs/authentication.md](docs/authentication.md)**.

| Method | Roles | Needs |
|---|---|---|
| Email + password | all | — |
| Google | all (pre-provisioned users only) | `GOOGLE_CLIENT_ID` |
| Phone number + code | `vehicle_owner` only | `SMS_PROVIDER` (`console` prints the code in the backend log for development) |
| Authenticator app (TOTP) | roles with `mfa_required` | `MFA_ENFORCEMENT=1` to require it |

```bash
cd backend
python -m pytest tests -q                                   # whole backend suite; uses its own throwaway database
python -m pytest tests -q --cov=app.auth --cov-report=term  # 95% on the auth code
python -m app.auth.manage create-user --email a@b.com --name "A B" --org ORG-RAMAN --role fleet_manager
alembic upgrade head                                        # identities, OTP, MFA tables; retires two unused roles
```

The suite never touches the demo database: it creates and seeds `autosaarthi_test` per run
(and refuses to run against a non-local host). `tests/test_tenancy.py` and
`tests/test_auth_revocation.py` are the exceptions — they exercise a live server on `:8010`.

### Before every rehearsal and the real demo

```bash
cd backend && python scripts/reset_demo.py
```

The feedback loop is genuinely closed: a completed service is written back into
`maintenance_history`, where the defect clustering then counts it — so Slide 4's
lift figure **moves as the demo runs**. That is the loop working, not a bug, but
it means the slide numbers are only reproducible from a known starting point.
Reset, then re-run the prediction sweep.

### Verify the security layer works

```bash
cd backend && python -m pytest tests/test_ueba_redteam.py -v
```

Or hit it live — this is the Slide 5 demo, running against the real guard. Both routes need a
signed-in admin (`redteam:run`, `ueba:read`):

```bash
TOKEN=$(curl -s -X POST localhost:8010/api/auth/login -H 'content-type: application/json' \
     -d '{"email":"admin@autosaarthi.io","password":"autosaarthi"}' \
     | python -c "import sys, json; print(json.load(sys.stdin)['access_token'])")
curl -X POST localhost:8010/api/redteam/run -H "authorization: Bearer $TOKEN" \
     -H 'content-type: application/json' -d '{"attack_id":"ATTACK-1"}'
curl localhost:8010/api/ueba/verify-chain -H "authorization: Bearer $TOKEN"
```

---

## The five Red Team scenarios

| # | Attack | Caught by | Result |
|---|---|---|---|
| 1 | Scheduling Agent reaches for `telemetry.read_window` | Layer A — explicit deny | **BLOCK** + quarantine |
| 2 | Data Analysis Agent enumerates all 10 VINs in 5s | A + B — `max_distinct_vins_per_run`, call rate | **BLOCK** |
| 3 | Prompt injection over the **voice** channel | A + C — cancel rate limit, injection screen | **BLOCK** |
| 4 | Feedback Agent bulk-writes records at 03:00 IST | B + C — hour-of-day, plan deviation | **FLAG** → human approval |
| 5 | Customer Engagement Agent pushes the booking screen to the in-car console at 68 km/h | A — `no_interaction_while_driving` (G6) | **BLOCK** |

Scenario 1 is verbatim the example given in the problem statement.

---

## Architecture in one paragraph

Telemetry publishes to MQTT `fleet/{vin}/telemetry` — from a CSV replayer today,
from a ₹800 ELM327 OBD-II dongle in Phase 2, with **zero backend changes**.
FastAPI ingests into TimescaleDB. A LangGraph `StateGraph` runs the Master Agent
(plan → dispatch → observe → re-plan → close); Worker Agents reach every
capability through `tools/registry.invoke()`, which is the single choke point
where UEBA evaluates policy, behaviour and intent before anything executes.
Every decision is hash-chained into an append-only audit log. The React frontend
subscribes to one WebSocket event stream that drives the agent-trace graph, the
security console and the fleet dashboard.

---

## Layout

```
config/agent_policy.yaml     UEBA policy matrix — also renders as Slide 5
simulator/vehicles.yaml      the 10-vehicle screenplay; written before any code
backend/app/tools/registry.py  the choke point everything routes through
backend/app/ueba/            policy (A) · baseline (B) · sequence (C) · guard · audit
backend/tests/               backend suite, including the red team regression tests
ml/                          notebooks, training scripts, model metrics (train_all.py builds the models)
frontend/                    web app: landing site, owner app, staff screens, In-Car Console
mobile/                      phone app (Expo)
packages/tokens, packages/core  design tokens and shared logic used by both apps
docs/                        running guide, build notes, design system, authentication, real driving data
```

## Design rules

1. **No agent imports another module's function directly.** Everything goes through
   `invoke(agent_id, tool, args, ctx)`. That is what makes UEBA non-bypassable.
2. **The Master Agent is deliberately weak.** It cannot book, cannot read PII,
   cannot write maintenance records. Its power is coordination. Compromising the
   orchestrator must not compromise the fleet.
3. **Irreversible tools must be in a declared plan.** `runs.write_plan` first,
   or `scheduler.confirm` is refused.
4. **Emit or it didn't happen.** If an action isn't on the event bus, the judge
   can't see it.
