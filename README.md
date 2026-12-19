# ALAAV: cold-night shelter coordination

Built for Winter Hacks 2026 (WeMakeDevs x AWS Builder Center). Build clock started 2026-12-17 08:00 IST in a brand-new repository.

> **DEMO DATA.** All 12 shelters are **SYNTHETIC** (invented names, approximate Delhi neighbourhood coordinates, not real shelters). Occupancy is **SIMULATED**. Role PINs are **demo-only and published in this repo; they are not production authentication.** This is not an emergency service: in danger, call 112.

## Try it

**Live demo (HTTP only; see limitations): http://alaav-dev-sitebucket-t7xm1vvutcxb.s3-website-ap-southeast-2.amazonaws.com/**

> **Demo-only PINs, NOT production authentication.** They are published seed data (`data/shelters.json`): volunteer `2468`, control room `9753`, shelters `1101` to `1112` (Shelter 01 = `1101`, and so on). Everything on the site is synthetic or simulated.

Three steps, about two minutes:

1. **Volunteer** (the default page, best on a phone-sized window): set 2 women and 3 children, tap the map to drop a pin, press **Find a shelter**. You get a held shelter, a "why this shelter" explanation and a countdown. (GPS does not work on this HTTP site; use the map pin. Leave the Hindi/Hinglish box alone: the AI behind it is blocked, see below.)
2. **Shelter** (`#/shelter`, or the "Shelter" switch at the top): pick the shelter named on the volunteer screen, enter its PIN, then **Accept** (or **Decline** to watch an automatic re-route). The volunteer screen updates within 5 s.
3. **Control room** (`#/control`, PIN `9753`): see the case board, the audit timeline (who fired each step), the map, shelter capacity and the **Evidence** tab. A medical case (tick "Someone needs medical help" in step 1) lands in **Needs review**, where you can **Assign to shelter**.

> **Warning: "Reset demo night" deletes ALL data.** It removes every case, hold and audit event in the shared demo table and puts every shelter back to its seed counters. It cannot be undone, and it wipes other visitors' cases too. Use it only before a fresh demo.

Each hold is released automatically after about 90 seconds to about two minutes if the shelter does not answer.

## Problem

On a cold night a volunteer finds people sleeping outside and has to phone around: which shelter takes women and children? Does it have beds right now? Did anyone confirm? If a shelter says no, who tries the next one? Calls get lost, two volunteers send people to the same last beds, and sensitive cases (a medical problem, children alone) get handled by whoever picks up.

## What it does

1. A **volunteer** reports a group (men / women / children, family or not, medical concern, a map pin) on a phone-sized page.
2. **Deterministic code** (no AI) finds eligible shelters, ranks them (fresh occupancy, straight-line distance, free beds) and explains why.
3. The top shelter is **held** with an atomic DynamoDB transaction (no double booking, no negative capacity). The shelter sees the request and **accepts or declines**.
4. If it **declines or the hold expires**, the beds return in the same transaction and the case is re-routed automatically (max 3 re-routes, enforced inside the transaction), then handed to a human.
5. **Sensitive cases** (medical concern, children alone, group over 6, unconfirmed mixed group, low confidence, no location) are **never auto-assigned**. A control-room reviewer sees every shelter with the matcher's reasons and can assign one by hand, through the same capacity-checked transaction.
6. The **control room** shows a case board, a map, an audit timeline (who fired each step), shelter capacity and the test evidence.

**Core principle: the LLM proposes, deterministic code decides.** The model, if enabled, may only turn a Hindi/Hinglish sentence into counts. It never picks a shelter, never touches inventory, never authorises anything.

### Honest status of the AI part

The Bedrock extraction path (Nova 2 Lite, strict schema, one retry, fail-safe to human review, prompt-injection defences) is **built and unit/integration tested against fakes. It is blocked by AWS account verification and has NOT been evaluated against a real model.** There are no accuracy numbers because none were measured. The typed form is the primary, fully working input. A 50-sample synthetic Hindi/Hinglish evaluation set exists (`eval/hinglish_samples.json`, labels checked by tests) but has never been scored by a model.

## Architecture

```mermaid
flowchart LR
  subgraph Browser
    V[Volunteer page] --- S[Shelter page] --- C[Control room]
  end
  Browser -->|HTTP| W[(S3 static website)]
  Browser -->|HTTPS + role/PIN headers| G[API Gateway HTTP API]
  G --> L["Lambda: api (Python 3.12, arm64)"]
  L -->|TransactWriteItems| D[(DynamoDB single table)]
  L -->|one-time schedule per hold| E[EventBridge Scheduler]
  E -->|expiry event: hold_id + expected_version| X[Lambda: expiry]
  R[EventBridge rate 1 min] --> X
  X -->|conditional update| D
  L -.->|optional text extraction, BLOCKED| B[Amazon Bedrock]
```

- **Reservation engine** (`backend/src/alaav/engine.py`): hold = one `TransactWriteItems` (shelter counter with `available >= n` and category guard, idempotency item, hold item, case condition incl. the re-route cap, audit event). Release on decline/expiry returns beds in the same transaction as the state change. An expiry event carries `hold_id` + `expected_version`, so a late event can never release a confirmed hold.
- **Capacity invariant** per shelter: `available + held + occupied + out_of_service = capacity` (checked in tests and shown in the UI).
- **Expiry**: per-hold EventBridge Scheduler schedule, plus a 1-minute sweeper as a backstop.
- **Privacy**: no names or photos; GPS stored to ~110 m; free text never logged (allow-list logger); all case/hold/audit items get a 24 h TTL.

## AWS services actually used

| Service | Use |
|---|---|
| AWS Lambda | API function and expiry/sweeper function (Python 3.12, arm64) |
| Amazon API Gateway (HTTP API) | REST API, explicit CORS origins, throttling (default 10 burst / 5 rps; reset-night 2 / 1) |
| Amazon DynamoDB | single table, transactions, two GSIs (case board, shelter inbox), TTL for 24 h privacy cleanup. A separate `alaav-test` table is used only by tests |
| Amazon EventBridge Scheduler / Events | one-time schedule per hold; 1-minute sweeper rule |
| Amazon S3 | static website hosting of the UI (see limitations) |
| AWS CloudFormation / SAM | all infrastructure in `template.yaml` |
| AWS IAM, CloudWatch Logs | least-privilege roles per function, structured JSON logs (7-day retention) |

**Not in use:** Bedrock (permissions are in the template; calls are blocked by the account hold), CloudFront (creation was refused: "Your account must be verified before you can add new CloudFront resources"), Transcribe, Strands Agents, SES, Amazon Location. See limitations.

## Run it

Needs Python 3.12, Node (22 was used), AWS CLI + SAM CLI, an AWS profile `alaav`, region `ap-southeast-2`. Native Windows / PowerShell was the dev environment; no Docker.

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r backend\requirements-dev.txt -r backend\requirements.txt
sam build; sam deploy                        # creates the stack: tables, API, Lambdas, scheduler role, S3 site bucket
.\.venv\Scripts\python scripts\seed_shelters.py   # synthetic shelters + demo roles into alaav-dev
cd frontend; npm install; npm run dev        # http://localhost:5173 (the CORS-allowed dev origin)
```

Build the UI for the bucket with `npm run build` and `aws s3 sync frontend\dist s3://<SiteBucketName> --delete` (the bucket name is a stack output). **Run `POST /admin/reset-night` (Control room > "Reset demo night") before every demo** so shelter occupancy timestamps are fresh.

Demo PINs (published seed data, `data/shelters.json`): volunteer `2468`, control `9753`, shelters `1101`..`1112`.

Tests (they use the real `alaav-test` DynamoDB table, never `alaav-dev`):

```powershell
.\.venv\Scripts\python -m pytest tests\unit                      # fast, no AWS
.\.venv\Scripts\python -m pytest                                 # everything (long: ~1h50m on the last run)
.\.venv\Scripts\python scripts\smoke_test.py                     # against the DEPLOYED API, ~4 min
```

## Test evidence (exact, honest)

Source files: `eval/results/test-run-latest.json`, `eval/results/test-rerun-ssl-flake.json`, `eval/results/smoke-latest.json`.

- **Full backend run (2026-12-19, real DynamoDB `alaav-test`): 289 passed, 7 errors, 0 items left in the table afterwards.** The 7 errors were all `SSL: CERTIFICATE_VERIFY_FAILED` against DynamoDB during fixture setup of consecutive tests (a network/TLS problem on the dev machine, not a logic failure). **The 7 were rerun alone and all 7 passed** (15 passed in that rerun, including 8 neighbours). So all 296 tests have passed, but **there is no single fully clean run**. We did not disable certificate verification.
- `test_bedrock_real.py` (3 tests) was excluded from that run because Bedrock is blocked; it would fail.
- Unit tests: 171 passed in the last unit-only run (before the P1 additions; the full run above includes everything).
- **Concurrency:** 20 simultaneous reserve attempts for 5 beds: exactly **5 succeeded, 15 rejected** (`INSUFFICIENT_CAPACITY`), available never below 0. Same-key request x10 (sequential and concurrent): **one** hold. Late expiry event vs a confirmed hold: no-op (`STALE_VERSION`), hold stays CONFIRMED. Accept vs expiry race, 12 rounds: 12 confirmed, 0 expired.
- **Mutation checks** (guard removed -> a test fails): done for the reservation capacity/version guards, matcher rules, re-route cap, and the manual-assign guards (case-status condition, engine role check, capacity guard, API role list, note logging). Not a full mutation-testing run.
- **Deployed smoke test (real API Gateway + Lambda + EventBridge Scheduler): 28/28 checks passed** on the last run. An earlier check ("expiry fired by the Scheduler, not the sweeper") was a race between two designed mechanisms and failed in 2 of 6 runs; it was split into a hard assertion (expired automatically exactly once and re-routed) and an informational note on which path fired.
- **Scheduler timing is not exact.** Across smoke runs the Scheduler fired the 90 s hold expiry 2 to 32 s late (and twice the 1-minute sweeper got there first). So "90 s" in the UI means "about 90 s to about two minutes".
- Screenshots (13, numbered, taken in a headless browser against the deployed API; 12 are of the final UI flow, plus one Evidence-tab capture of the current results): `docs/screenshots/`.

## Limitations (read before judging)

- Occupancy is simulated and shelters are synthetic. Distances are straight-line, not routes or ETAs.
- **No Hindi voice** (Transcribe not built), **no Strands agent**, no SES/SMS/WhatsApp. The typed form is the real input. The Hinglish text box exists but depends on Bedrock, which is blocked for this account, so it currently fails safe to human review and says "AI is unavailable".
- **Hosting is HTTP-only S3 website hosting** (public-read bucket holding only the built UI) because CloudFront is blocked by the same account-verification hold. Consequence: the browser blocks "Use my GPS" on that origin; use the map pin. The demo volunteer PIN is inside the JS bundle (it is also in this repo).
- Auth is demo role/PIN only (SHA-256 hashed per subject, 5 wrong PINs lock 60 s). A 4-digit PIN is brute-forceable offline. Not production authentication.
- DynamoDB GSI reads (case board, shelter inbox) are eventually consistent; every action is still validated inside a transaction.
- No automated frontend tests. Only tested in Edge (headless) at phone, tablet and desktop sizes; no real-phone test.
- The 7-day CloudWatch retention and 24 h data TTL are privacy choices, not a compliance claim. Not production ready.

## AI tools disclosure

This repository was written with **Claude Code** (Anthropic; model Claude Sonnet 5.5 in the later phases) working under the engineering rules in `CLAUDE.md`. The human author set the requirements, made the product/architecture decisions, supplied the AWS account, and approved every deploy. Claude wrote code, tests and docs, and ran the tests shown above. No code was copied from other projects; the repository is new.

## Credits and licences

Python: boto3 (Apache-2.0), pydantic (MIT), pytest (MIT), **Hypothesis (MPL-2.0)**. Frontend: React (MIT), Vite (MIT), Tailwind CSS (MIT), **MapLibre GL JS (BSD-3-Clause)**, TypeScript (Apache-2.0). Map tiles and data: **(c) OpenStreetMap contributors** (ODbL), served by the public OSM tile server for this demo only. Infrastructure: AWS SAM / CloudFormation.
