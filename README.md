# ALAAV

**Cold-night shelter dispatch agent. The LLM proposes, deterministic code decides.**

**Demo video (2:57):** https://youtu.be/Gar2GMGF2uQ

![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB) ![AWS SAM](https://img.shields.io/badge/AWS-SAM-FF9900) ![DynamoDB](https://img.shields.io/badge/Amazon-DynamoDB-4053D6) ![React + Vite](https://img.shields.io/badge/React-Vite-61DAFB) ![Winter Hacks 2026](https://img.shields.io/badge/Winter%20Hacks-2026-1F3A5F)

> **Synthetic shelters, simulated occupancy.** All 12 shelters are invented and every bed count is simulated. This is not an emergency service: in danger, call 112.

On a cold winter night, a volunteer finds people sleeping outside and reports them on a phone. ALAAV picks an eligible shelter, holds the beds in one DynamoDB transaction, asks the shelter to accept or decline, and re-routes by itself if the answer is no or never comes. Sensitive cases go to a human. The clever part: the model never touches a bed. Plain code decides, and it is tested against a real table. It runs on Lambda, API Gateway, DynamoDB and EventBridge Scheduler in `ap-southeast-2`.

[![ALAAV: volunteer phone view and control-room board for the same case](docs/screenshots/hero.png)](docs/screenshots/hero.png)

| **12** | **1** | **3** | **28 / 28** | **296 / 296** |
|:---:|:---:|:---:|:---:|:---:|
| synthetic shelters | DynamoDB transaction per hold | re-routes, then a human | deployed smoke checks passed | backend tests passed in one full run |

## Live demo

**http://alaav-dev-sitebucket-t7xm1vvutcxb.s3-website-ap-southeast-2.amazonaws.com/** (HTTP only: the browser blocks GPS here, so tap the map to place the pin.)

> If your browser shows 'This site can't be reached', change https:// to http:// in the address bar.

> **DEMO ONLY, NOT PRODUCTION AUTH.** These PINs are published seed data in `data/shelters.json`: volunteer `2468`, control room `9753`, shelters `1101` to `1112` (Shelter 01 = `1101`, and so on).

**Try it in 60 seconds**

1. **Volunteer** (default page): set 2 women and 3 children, tap the map, press **Find a shelter**. You get a held shelter, the reason for it, and a countdown.
2. **Shelter** (`#/shelter`): choose the shelter named on that screen, enter its PIN, press **Accept**, or **Decline** to watch the automatic re-route.
3. **Control room** (`#/control`, PIN `9753`): case board, map, audit timeline, shelter capacity, test evidence. Tick "medical" in step 1 to get a case in **Needs review** and assign it by hand.

> **Warning: "Reset demo night" wipes ALL data.** It deletes every case, hold and audit event in the shared demo table, for every visitor, and cannot be undone.

## The problem

On a cold night a volunteer finds a family on the pavement and starts phoning shelters. Does this one take women and children? Does it have beds right now? Did anyone confirm? Calls get lost, two volunteers send people to the same last beds, and a case with a medical problem is handled by whoever picks up. Every minute spent phoning is a minute outside in the cold.

## The one idea: the LLM proposes, code decides

| The LLM may | Deterministic code does |
|---|---|
| Turn a Hindi or Hinglish sentence into counts (optional, **not live**: see status below) | Eligibility, ranking, and the explanation shown to people |
| Ask one clarifying question | Reserve beds: capacity checks, idempotency, versions, re-route cap |
| Nothing else | Accept, decline, expiry, escalation, every audit event |

A bed is a life-safety question. A model can be wrong, or be talked into things by the text it reads, so it has no tool, no field and no code path that can assign a shelter or change inventory. Even an obedient model cannot cause an assignment (`test_obedient_model_through_the_whole_pipeline_cannot_cause_an_assignment`).

## How a case flows

**Happy path.** A report becomes a held bed, then a confirmed one. Amber marks the DynamoDB transactions.

[![Happy path sequence: volunteer report, match, one-transaction hold, shelter inbox, accept, confirmed](docs/architecture/flow-happy-path.png)](docs/architecture/flow-happy-path.svg)

**When it goes wrong.** A decline or a silent shelter ends in a re-route. After 3 failed re-routes a human takes over.

[![Decline and expiry sequence: decline, re-route, re-route cap, scheduler expiry event with expected version, sweeper backstop](docs/architecture/flow-decline-expiry.png)](docs/architecture/flow-decline-expiry.svg)

**States.** Drawn from `backend/src/alaav/states.py`. ARRIVED, RELEASED, CANCELLED and RESOLVED exist in the engine and its tests but have no API route yet.

[![Case and hold state diagram with the re-route cap and manual assign paths](docs/architecture/states.png)](docs/architecture/states.svg)

Click an image for the crisp SVG. Mermaid sources, if you prefer text:

<details>
<summary>Mermaid source: sequence and states</summary>

```mermaid
sequenceDiagram
    actor V as Volunteer
    actor H as Shelter staff
    participant API as API Gateway +<br/>Lambda alaav-api
    participant S as EventBridge<br/>Scheduler
    participant X as Lambda<br/>alaav-expiry
    participant C as Core: matcher +<br/>reservation engine
    participant D as DynamoDB

    V->>API: POST /cases (typed form or Hinglish text)
    Note over API: Text mode asks Bedrock for structure.<br/>Built, not live: on failure the case goes to NEEDS_REVIEW.
    API->>C: group + shelters
    C->>C: match: eligibility, rank, top 2
    C->>D: ONE transaction: beds held, IDEM + HOLD put,<br/>case to IN_PROGRESS, audit
    D-->>C: committed
    C-->>API: hold (same key replays the same hold)
    API->>S: one-time schedule: hold id + version
    API-->>V: held at shelter #1, with explanation

    H->>API: GET inbox (PIN)
    API->>C: inbox
    C->>D: query GSI2
    API-->>H: pending hold with countdown

    alt shelter accepts
        H->>API: POST accept
        API->>C: accept
        C->>D: ONE transaction: HELD to CONFIRMED,<br/>held to occupied, audit
        API-->>V: confirmed
    else shelter declines
        H->>API: POST decline (reason)
        API->>C: decline
        C->>D: ONE transaction: HELD to DECLINED,<br/>beds back, reroutes + 1, audit
        C->>D: re-plan: new hold at the next shelter
        Note over C,D: After 3 failed re-routes the same transaction<br/>sets the case to NEEDS_REVIEW instead.
    else nobody answers (hold lasts about 90 s)
        S->>X: expiry event: hold id + version
        X->>C: expire
        C->>D: ONE transaction, only if still HELD<br/>at that version: EXPIRED, beds back
        Note over C,D: A late or duplicate event finds CONFIRMED<br/>or a newer version and does nothing.
        C->>D: re-plan, as for a decline
        Note over S,X: A 1-minute sweeper rule runs the same expiry<br/>if a schedule is missed.
    end
```

```mermaid
stateDiagram-v2
    direction LR
    state "CASE" as Case {
        [*] --> NEW
        NEW --> IN_PROGRESS: reserve (active hold)
        NEW --> NEEDS_REVIEW: sensitive, low confidence, no shelter
        MATCHED --> IN_PROGRESS: reserve at next shelter
        MATCHED --> NEEDS_REVIEW: no shelter left to try
        IN_PROGRESS --> MATCHED: hold declined or expired
        IN_PROGRESS --> NEEDS_REVIEW: re-route cap: 4th failed hold
        NEEDS_REVIEW --> IN_PROGRESS: control assigns a shelter, one txn
        IN_PROGRESS --> RESOLVED: ARRIVED, engine only
    }
    state "HOLD" as Hold {
        [*] --> HELD
        HELD --> CONFIRMED: shelter accept
        HELD --> DECLINED: shelter decline
        HELD --> EXPIRED: scheduler or sweeper
        HELD --> CANCELLED: operator (engine only)
        CONFIRMED --> ARRIVED: shelter (engine only)
        CONFIRMED --> RELEASED: no-show (engine only)
        CONFIRMED --> CANCELLED: operator (engine only)
    }
```

</details>

## Architecture

![ALAAV architecture: clients, API Gateway, Lambda, the deterministic core, DynamoDB, EventBridge Scheduler, and Bedrock drawn dashed](docs/architecture/architecture.png)

1. A volunteer sends a report through API Gateway.
2. Lambda may ask Bedrock for structure (dashed: built, not live). Real Bedrock calls are refused at the account level (ValidationException: Operation not allowed). We believe this is an account verification hold but have not confirmed it with AWS Support.
3. The matcher ranks shelters. It is a pure function with no model, clock or I/O.
4. The reservation engine holds the beds in one transaction and creates a one-time expiry schedule.
5. The shelter reads its inbox.
6. The shelter accepts or declines, or the Scheduler fires the expiry event.
7. The case is re-planned, or escalated to a human.

The deterministic core is Python modules inside both Lambdas, not a separate service. Vector version: [architecture.svg](docs/architecture/architecture.svg). The single table:

[![Single-table key design: item types with their PK, SK and index keys](docs/architecture/data-model.png)](docs/architecture/data-model.svg)

*One table, seven item types. Click for the SVG.*

## Engineering decisions that matter

1. **One transaction per hold.** One `TransactWriteItems` keeps `available + held + occupied + out_of_service = capacity`, so there is no double booking and no negative capacity.
   Proof: `test_20_concurrent_holds_vs_5_beds` (real table: 5 succeed, 15 rejected).
2. **Idempotency key in the same transaction.** A client retry cannot create a second hold.
   Proof: `test_same_idempotency_key_x10_concurrent`.
3. **Hold versions.** An expiry event carries `expected_version`, so a late event can never release a confirmed hold.
   Proof: `test_stale_expiry_cannot_release_confirmed_hold`, `test_db_level_guard_blocks_stale_expiry_even_if_app_checks_were_bypassed`.
4. **Re-route cap of 3, inside the transaction.** An automatic loop ends in a human, even if application code is wrong.
   Proof: `test_fourth_decline_escalates_case_inside_the_same_transaction`.
5. **Scheduler plus a 1-minute sweeper.** Expiry is on time when the Scheduler works and still happens when it does not.
   Proof: `test_sweeper_expires_holds_whose_schedule_never_fired`; deployed smoke test.
6. **A pure matcher.** Same input, same ranking, no hidden state.
   Proof: `tests/unit/test_matcher_properties.py` (Hypothesis).
7. **Per-shelter PIN, checked server-side.** 5 wrong PINs lock the subject for 60 s, and one shelter cannot act for another.
   Proof: `test_shelter_pin_is_checked_server_side_per_shelter`, `test_repeated_wrong_pins_lock_out_then_recover`.
8. **Raw report text is never stored or logged.** Only counts and a coarse location are kept.
   Proof: `test_raw_text_is_never_stored_anywhere_in_the_table`, `test_raw_text_is_never_logged`.
9. **CORS allow-list** (localhost dev and the site bucket only), so other websites cannot call the API from a browser.
   No automated test. Checked by hand on 2026-12-19: an `OPTIONS` request from an unlisted origin gets no `access-control-allow-origin` header (`template.yaml`, `HttpApi`).
10. **API throttling:** default 10 burst / 5 per second; reset-night 2 / 1.
    No automated test. Read back from the deployed stage with `aws apigatewayv2 get-stage` on 2026-12-19.

Manual review by a human reuses the same transaction. [failure-modes.md](docs/failure-modes.md) lists more rows, each with a named test.

## When things go wrong

- **Shelter declines.** Beds return in the same transaction and the case moves to the next shelter, skipping the decliner.
  Proof: `test_decline_returns_beds_and_reroutes_to_next_shelter_excluding_the_decliner`.
- **Shelter never answers.** The hold expires (about 90 s to two minutes), beds return, the case re-routes.
  Proof: `test_expiry_event_expires_hold_and_reroutes`; deployed smoke test.
- **Two volunteers race for the last beds.** Exactly one hold wins; the others are refused with `INSUFFICIENT_CAPACITY`.
  Proof: `test_20_concurrent_holds_vs_5_beds`.
- **Occupancy data is stale.** The matcher ranks it lower, and the transaction re-checks capacity anyway.
  Proof: `test_stale_capacity_view_falls_through_to_the_next_candidate`.
- **Sensitive case** (medical, children alone, group over 6, low confidence). Never auto-assigned; a control-room reviewer picks a shelter.
  Proof: `test_sensitive_cases_escalate_and_never_get_a_hold`.
- **LLM unavailable.** The case goes to human review and the UI says "AI is unavailable".
  Proof: `test_failsafe_routes_to_human_review` (fake model); observed on the deployed site.

## AWS services actually used

| Service | Role | In `template.yaml` |
|---|---|---|
| Lambda (Python 3.12, arm64) | API; expiry and sweeper | `ApiFunction`, `ExpiryFunction` |
| API Gateway HTTP API | Routes, CORS, throttling | `HttpApi` |
| DynamoDB | Single table, 2 GSIs, 24 h TTL | `AlaavTable` (`AlaavTestTable` is for tests only) |
| EventBridge Scheduler | One expiry schedule per hold (made at runtime by `expiry.py`) | `SchedulerRole` |
| EventBridge rule | 1-minute sweeper | `ExpiryFunction` > `Sweep` |
| S3 | Static website for the UI | `SiteBucket`, `SiteBucketPolicy` |
| CloudFormation / SAM, IAM, CloudWatch Logs | One stack, a role per function, 7-day logs | whole file; `ApiLogGroup`, `ExpiryLogGroup` |

**Not used:** Bedrock, CloudFront, Transcribe, Strands Agents, SES, Amazon Location. The Bedrock IAM permissions are in the template. Real Bedrock calls are refused at the account level (ValidationException: Operation not allowed). We believe this is an account verification hold but have not confirmed it with AWS Support. CloudFront creation was refused: AWS said the account must be verified before adding new CloudFront resources.

## Screenshots

The screenshots here and the hero image show the current UI, captured against a **mock API** with made-up cases, not the live backend. The one exception is the audit timeline linked below the grid.

<table>
<tr>
<td align="center"><img src="docs/screenshots/01-volunteer-hold-mobile.png" width="260" alt="Volunteer phone view: beds held at a synthetic shelter, with the reason and a countdown"><br><sub>1. Beds held, with the reason and a countdown.</sub></td>
<td align="center"><img src="docs/screenshots/02-shelter-inbox-mobile.png" width="260" alt="Shelter inbox: a pending request with Accept and Decline buttons and a countdown"><br><sub>2. The shelter's inbox: Accept or Decline before the timer ends.</sub></td>
</tr>
<tr>
<td align="center"><img src="docs/screenshots/04-shelter-decline-reason-mobile.png" width="260" alt="Shelter decline dialog with a reason dropdown, and the volunteer timeline showing the re-route"><br><sub>3. Declining with a reason releases the beds and re-routes.</sub></td>
<td align="center"><img src="docs/screenshots/05-volunteer-confirmed-mobile.png" width="260" alt="Volunteer phone view: green screen, the shelter is expecting them"><br><sub>4. The volunteer sees the confirmed shelter.</sub></td>
</tr>
<tr>
<td align="center"><img src="docs/screenshots/08-control-board-after-reroute.png" width="420" alt="Control room case board with five cases across status columns"><br><sub>5. Control-room board: confirmed, re-routed, and two needs-review cases.</sub></td>
<td align="center"><img src="docs/screenshots/09-control-reviewer-assign.png" width="420" alt="Control room reviewer panel assigning a needs-review case to a special-needs shelter"><br><sub>6. A reviewer assigns a sensitive case by hand.</sub></td>
</tr>
<tr>
<td align="center"><img src="docs/screenshots/11-control-map.png" width="420" alt="Control room map of synthetic shelters with a dashed line from a case to its held shelter"><br><sub>7. Map and audit timeline (OpenStreetMap tiles).</sub></td>
<td align="center"><img src="docs/screenshots/13-control-evidence.png" width="420" alt="Evidence tab showing the real test run results, all 296 tests passing"><br><sub>8. The Evidence tab shows real results (the 2026-12-20 run).</sub></td>
</tr>
</table>

Every page carries the "occupancy is simulated" banner, and the shelters shown are synthetic. All screenshots: [docs/screenshots](docs/screenshots/), including the [audit timeline of a hold that expired through EventBridge Scheduler](docs/screenshots/10-control-audit-timeline.png) (captured on the deployed stack, with the previous UI).

## Test evidence

Source: [`eval/results/`](eval/results/). Real DynamoDB table `alaav-test`.

- **296 passed, 0 failed, 0 errors** in one full run (19 minutes, 2026-12-20), with 0 items left in the test table.
- The run before it, on 2026-12-19, had 289 passed and 7 `SSL: CERTIFICATE_VERIFY_FAILED` setup errors. Windows logs show the laptop went to sleep in the middle of that run, and the errors came right after it woke. Certificate verification was never disabled. That rerun record is still in [`test-rerun-ssl-flake.json`](eval/results/test-rerun-ssl-flake.json).
- **3 real-Bedrock tests (`test_bedrock_real.py`) were excluded**, because Bedrock is blocked.
- **Deployed smoke test: 28 of 28 checks passed** against the live API, Lambda and EventBridge Scheduler ([`smoke-latest.json`](eval/results/smoke-latest.json)).
- The Scheduler fired holds 2 to 32 s late across runs, so the UI says "about 90 seconds to about two minutes".
- Mutation checks removed individual guards (capacity, version, re-route cap, manual-assign guards) and a test failed each time. This was not a full mutation-testing run.

Reproduce (setup is in the next section):

```powershell
.\.venv\Scripts\python -m pytest tests\unit                                          # fast, no AWS
.\.venv\Scripts\python -m pytest --ignore=tests\integration\test_bedrock_real.py     # long, real alaav-test table
.\.venv\Scripts\python scripts\smoke_test.py                                         # deployed API, about 4 minutes
```

## Run it locally

Needs Python 3.12, Node 22, AWS CLI, SAM CLI, an AWS profile `alaav` and region `ap-southeast-2`. Developed on native Windows and PowerShell, no Docker.

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r backend\requirements-dev.txt -r backend\requirements.txt
sam build; sam deploy                              # tables, API, Lambdas, scheduler role, S3 site bucket
.\.venv\Scripts\python scripts\seed_shelters.py    # synthetic shelters and demo roles into alaav-dev
cd frontend; npm install; npm run dev              # http://localhost:5173 (a CORS-allowed origin)
```

Integration and concurrency tests use **only** the `alaav-test` table: the fixture refuses any table name that does not end in `-test`, purges leftovers first and asserts the table is empty afterwards. To publish the UI, run `npm run build` and upload `frontend/dist` to the bucket named in the stack output `SiteBucketName`. Run "Reset demo night" before a demo so occupancy timestamps are fresh.

## Repo map

```
backend/src/alaav/  engine, matcher, flow, states, auth
backend/handlers/   Lambda entry points (api, expiry)
frontend/src/       React app: 3 roles + evidence tab
data/shelters.json  12 synthetic shelters, demo PINs
eval/               results from real runs; 50 samples
scripts/            seed, smoke test, extraction eval
tests/              unit, integration, concurrency
docs/               failure modes, writeup, diagrams
template.yaml       the whole AWS stack (SAM)
CLAUDE.md           the rules this repo was built under
```

## Limitations and honest status

- **Real:** the reservation engine, matcher, accept/decline/expiry/re-route, manual review, three role-based UIs, and the deployed stack.
- **Simulated or synthetic:** shelters, occupancy, and distances (straight-line, not routes).
- **Blocked:** AI extraction (Phase 5). It is built, with a strict schema, one retry and a fail-safe to human review. It is **not evaluated. There are no accuracy numbers.** Real Bedrock calls are refused at the account level (ValidationException: Operation not allowed). We believe this is an account verification hold but have not confirmed it with AWS Support. The Hinglish text box therefore fails safe to human review. The typed form is the real input.
- **Not built:** Hindi voice (Transcribe), Strands orchestration, SES or SMS, automated frontend tests, a real-phone test.
- **Hosting is HTTP-only** S3 website hosting. CloudFront creation was refused: AWS said the account must be verified before adding new CloudFront resources. The demo volunteer PIN is inside the JS bundle (it is also in this repo).
- **Auth is a demo.** A 4-digit PIN can be brute-forced offline. This is not production authentication, and the project is not production ready.
- **Next:** score the extraction against the 50-sample set once Bedrock is available, add voice, move to HTTPS.

Details: [failure-modes.md](docs/failure-modes.md), [writeup.md](docs/writeup.md), [demo-script.md](docs/demo-script.md).

## AI tools disclosure

Written with **Claude Code** (Anthropic; Claude Sonnet 5.5 in the later phases) under the rules in `CLAUDE.md`. The human author set the requirements, made the product and architecture decisions, supplied the AWS account and approved every deploy. Claude wrote code, tests and docs, and ran the tests reported above. The repository is new; no code was copied from other projects.

## Credits and licences

Python: boto3 (Apache-2.0), pydantic (MIT), pytest (MIT), **Hypothesis (MPL-2.0)**. Frontend: React (MIT), Vite (MIT), Tailwind CSS (MIT), **MapLibre GL JS (BSD-3-Clause)**, TypeScript (Apache-2.0). Map tiles and data: **© OpenStreetMap contributors** (ODbL), from the public OSM tile server, for this demo only. Badges: shields.io static badges.
