# ALAAV - CLAUDE.md (project spec + engineering rules)
Cold-night shelter coordination for Winter Hacks 2026 (WeMakeDevs x AWS Builder Center). Read this file fully at the start of every session.

## 0. Hackathon rules (violations = disqualification)
- Build clock started Dec 17, 2026 8:00 AM IST. Repo is brand new. NO old code, NO copying from my other projects (e.g. PayCore). Never rebase/squash/rewrite git history. Commit small, honest messages.
- Deliverables: public GitHub repo, public/unlisted YouTube demo < 3:00 (must play signed-out), writeup (problem, build, where AWS fits). Only what is submitted is judged.
- Disclose AI tools (Claude Code) in README/writeup. Credit all libraries and licences.
- AWS usage must be visible in the demo video.
- Deadline Dec 20 midnight IST. Internal freeze Dec 20 12:00, submit by 18:00.

## 1. Environment
- Native Windows 11, PowerShell, VS Code. NO WSL, NO Docker. Use PowerShell syntax and Windows-safe paths. Avoid `sam local` and `--use-container`; use pure-Python dependencies where possible.
- AWS CLI profile `alaav`, region ap-southeast-2 (Bedrock Nova 2 Lite via global inference profile, check actual availability). Never put keys in chat, code or Git. `.gitignore` must exclude env files, build output, node_modules, .aws-sam.
- Python 3.12 backend, React + Vite + TypeScript + Tailwind + MapLibre frontend, AWS SAM for infra.
- Verify service availability, model IDs, IAM permissions (incl. inference-profile + foundation-model ARNs for Bedrock) and SDK versions BEFORE depending on them. Say what you could not verify.

## 2. Product
A volunteer sends a Hindi/Hinglish voice or text report about people sleeping outside on a cold night. ALAAV extracts structure, finds eligible shelters, reserves beds safely, asks the shelter to confirm, recovers automatically from decline/expiry, and escalates sensitive cases to a human.
Beneficiary (person outside) is not the operator (volunteer / control room).
CORE PRINCIPLE: THE LLM PROPOSES. DETERMINISTIC CODE DECIDES. The model never controls inventory, never bypasses eligibility, never authorizes sensitive dispatch.

## 3. Quality and honesty rules
- Smaller and fully working beats larger and unfinished. No fake buttons, hardcoded success, decorative AI, fake live data, fabricated metrics.
- Occupancy data is SIMULATED (say so in the UI, README and demo). Shelter locations come from public lists where verifiable; label anything else synthetic.
- Never claim a test passed unless it was actually run in this session. Show real output.
- Do not claim production readiness. Demo role PINs are NOT production auth; say so.
- No new framework or paid service without explaining why. No unnecessary microservices/abstractions.
- If you find a flaw in this spec: explain flaw, impact, better design; ask approval if it changes the product materially.

## 4. Scope by priority (never sacrifice P0 for later tiers)
P0: correct reservation transactions; typed-input end-to-end flow; deterministic matching; shelter confirm/decline; safe re-routing; core UI.
P1: Bedrock extraction + Strands orchestration; control-room map; audit timeline; concurrency evidence.
P2: Hindi voice via Transcribe (if poor quality by Dec 18 noon, keep typed Hinglish as primary); CloudWatch dashboard; visual polish.
P3: forecasting/dusk brief, AgentCore, Amazon Location routing, anything else.
Out of scope: WhatsApp, SNS SMS to India (DLT registration), native app, real auth, ML forecasting.

## 5. Architecture
React PWA (Amplify Hosting or S3+CloudFront) -> API Gateway HTTP API -> Lambda (Python 3.12).
Voice: browser MediaRecorder -> S3 presigned upload -> Transcribe hi-IN batch -> EventBridge -> agent Lambda.
Agent: Strands Agents SDK + Amazon Bedrock (Nova 2 Lite, global.amazon.nova-2-lite-v1:0 if available).
State: DynamoDB single table (transactions). Hold expiry: EventBridge Scheduler one-time schedule per hold (DynamoDB TTL is imprecise; TTL only for 24h privacy cleanup).
Notify: shelter page (primary loop) + SES email to a verified address for the demo.
Observability: structured JSON logs, CloudWatch dashboard (P2).

## 6. Reservation engine (highest priority)
Requirements: no negative capacity; no double booking; idempotent requests; atomic capacity updates; correct release/rollback; safe under concurrency; expired holds cannot be confirmed; a delayed/stale expiry event can never release a confirmed reservation; every transition validated; every important action writes an audit event.
Capacity accounting per shelter: available + held + occupied + out_of_service = capacity (invariant, tested). HELD counts as held; CONFIRMED/ARRIVED count as occupied.
Hold transaction (TransactWriteItems): (1) update shelter: available -= n, held += n, version += 1, condition available >= n AND category eligible; (2) put HOLD with condition attribute_not_exists(PK) (idempotency key); (3) update CASE state with condition on its current state/version; (4) append audit event. Revalidate capacity INSIDE the transaction; never trust cached values.
Expiry/stale-event guard: expiry event carries hold_id + expected_version; conditional update only if state is still HELD and version matches.
Bounded retries with jitter on TransactionConflict/throttling; never retry non-retryable condition failures; no retry storms.
Re-route cap (max 3 re-routes per case, then escalate to a human): MUST be enforced INSIDE the hold transaction as a condition on the CASE item (e.g. `reroutes < :max` on the case update), not in application code before it. The `reroutes` counter already exists on the case and is incremented on DECLINED/EXPIRED. Implemented in Phase 4; until then it is NOT enforced.
TEST FIRST (before implementation): 5 beds, 20 simultaneous reserve attempts => exactly 5 succeed, 15 rejected/rerouted, available never < 0, no duplicate active holds. Run against a REAL DynamoDB table in my AWS account (mocks do not prove concurrency). Integration/concurrency tests use ONLY the dedicated `alaav-test` table (the fixture refuses any non-`*-test` table, purges leftovers before the run and asserts the table is empty after it); `alaav-dev` stays empty until real seed data is loaded deliberately. Do not weaken tests to pass.

## 7. State machines (proposal; audit may refine, ask before changing)
Reservation (hold) states: HELD, CONFIRMED, ARRIVED, DECLINED, EXPIRED, RELEASED, CANCELLED. (ACKNOWLEDGED was CUT by decision on 2026-12-17: shelter actions are only Accept / Decline.)
- HELD -> CONFIRMED (shelter Accept) | DECLINED (shelter Decline); HELD -> EXPIRED (scheduler); HELD -> CANCELLED (operator)
- CONFIRMED -> ARRIVED (shelter); -> RELEASED (no-show, operator/timeout); -> CANCELLED (operator)
- DECLINED/EXPIRED/CANCELLED return beds in the SAME transaction as the state change (no separate RELEASED step); RELEASED is only for CONFIRMED no-show. Then the case re-plans (max 3 re-routes, then escalate).
Case states: NEW, NEEDS_REVIEW, MATCHED, IN_PROGRESS (has active hold), RESOLVED (arrived), FAILED, CANCELLED.
Human review assignment (added 2026-12-19, P1): case NEEDS_REVIEW -> MATCHED -> IN_PROGRESS, fired ONLY by role `control`, as ONE transaction (the reserve transaction: shelter `available >= n`, idempotency item, HOLD put, case condition `status = NEEDS_REVIEW`, audit `CASE_REVIEW_ASSIGNED` (actor control) + `HOLD_CREATED`). The reviewer may pick ANY category incl. SPECIAL (that is the point of human review); a shelter without enough free beds (incl. fully out of service) is refused by the transaction with `INSUFFICIENT_CAPACITY`. The case condition is `NEEDS_REVIEW` only, so a reviewer can never race the auto-planner (which touches NEW/MATCHED). The re-route cap does NOT apply to a human assignment (it stops automatic loops, not a person's decision). Optional reviewer note: max 200 chars, stored on the audit event only (24h TTL), never logged, visible to `control` only. If a manually assigned hold is declined/expired the case re-plans as usual; a case that still needs review goes back to NEEDS_REVIEW. Illegal use returns structured errors: `CASE_STATE_CONFLICT` (not in NEEDS_REVIEW), `CASE_NOT_FOUND`, `SHELTER_NOT_FOUND`, `INSUFFICIENT_CAPACITY`, `FORBIDDEN`, `VALIDATION_ERROR`.
Define for each transition: who may trigger it, preconditions, transaction boundary, idempotent behavior, recovery. Illegal transitions return structured errors. Every transition writes an audit event.

## 8. Deterministic matching (no LLM)
Eligibility: women/children -> WOMEN or FAMILY; mixed family -> FAMILY; men -> MEN. Human review (NEEDS_REVIEW): medical concern, children alone, group > 6, confidence < 0.8, missing critical fields.
Rank by: eligibility, available beds, ETA/distance, occupancy freshness (stale > 2h penalized), capacity risk (available < 3). Return top 2; reserve #1; keep #2 as instant fallback.
Explainable result, e.g. "Shelter A: family eligible; 1.8 km; 4 beds available; occupancy updated 8 min ago." Store the explanation on the case and show it in the UI.

## 9. AI extraction and agent
Strict JSON schema, field-level confidence, missing-field list, clarification question when needed, no fabricated info. Fields: landmark, location, adults, women, children, elderly, medical, confidence, missing.
Strands agent with 5 allowlisted tools: extract_report, find_shelters, reserve_bed, notify_shelter, escalate_to_human. Only deterministic backend functions modify inventory. The model writes only: structured extraction, one clarifying question, Hindi message text. Validate model output against the schema; on invalid output retry once, then escalate.

## 10. Reliability
Idempotency keys; structured error responses; conditional state updates; safe transaction retries; expiry handling; failure recovery; audit log. Document failure scenarios (shelter declines, shelter silent, duplicate submit, Lambda retry, transcribe failure, Bedrock throttling/invalid output) and expected recovery in docs/failure-modes.md.

## 11. Security and privacy
Least-privilege IAM per Lambda; env-based config; input validation on every endpoint; role separation (volunteer / shelter / control-room) with demo PINs, clearly labeled non-production; restricted audio bucket (private, presigned URLs, short expiry, auto-delete); no names/photos/identity; coarse location; cases auto-expire after 24h; no secrets in Git.

## 12. Tests (run for real, show output)
Unit: eligibility, ranking, extraction validation, state transitions, policy gates.
Integration: case creation, shelter selection, reservation, confirm, decline, expiry, re-route.
Concurrency: 20 vs 5 beds. Idempotency: repeated identical request => one active hold. Stale-expiry: late expiry event cannot release CONFIRMED.
Invariant test: available+held+occupied+out_of_service = capacity after every scenario.
AI eval: >= 50 synthetic Hindi/Hinglish reports with ground truth; field-level accuracy; report failures and limitations honestly; label data synthetic.
Save test run results to JSON in /eval/results so the UI can display "last run" evidence (never invented numbers).

## 13. Frontend (keep it shippable)
Direction: professional emergency-ops look; dark navy/charcoal, warm amber accent, high contrast, clear status colors, responsive, subtle purposeful motion. No generic admin template.
Three experiences (keep each lean): (A) Volunteer page: large mic button + text fallback, submit state, extracted fields, assignment and reservation progress, clear escalation message. (B) Control room (tabs): live map + shelter capacity, case board with risk flags, explainable match, audit timeline, evidence panel (real test results). (C) Shelter page: incoming requests, group composition, beds needed, case ref, Accept / Decline with clear status.
Every visible button must do what it says. Banner on every page: "Demo data: occupancy is simulated."

## 14. Workflow
Work incrementally; never generate the whole project at once. Phases:
0 audit -> 1 repo + infra skeleton -> 2 reservation engine -> 3 matcher -> 4 API + cases -> 5 extraction + Strands -> 6 volunteer UI -> 7 shelter UI -> 8 control room -> 9 integration/reliability tests -> 10 deploy, docs, demo.
Each phase: state intent, risks, implement the smallest complete unit, run tests and show real output, review for security/correctness, list remaining problems, commit. Do not continue past a failing critical test. Do not silently change architecture or requirements.
Time budget: Dec 17 night = phases 0-2 started; Dec 18 = phases 2-5 working typed flow; Dec 19 = phases 6-9; Dec 20 = freeze at 12:00, video, README, submit by 18:00.

## 15. Data model (single table `alaav`)
SHELTER#id/META (name, lat, lng, category MEN|WOMEN|FAMILY|SPECIAL, capacity, available, held, occupied, out_of_service, version, last_updated, manager_contact)
CASE#id/META (created_at, transcript, extracted{...}, status, explanation, ttl); CASE#id/EVT#ts#n (append-only audit)
HOLD#case#shelter/META (beds, state, version, expires_at, idempotency key)
GSI1: status + created_at for the case board.

## 16. Submission checklist
README (problem, architecture diagram, AWS service mapping, setup steps, safety/privacy, test evidence, honest limitations, AI disclosure) + docs/PR-FAQ.md + docs/failure-modes.md + demo video < 3:00 telling one story: report arrives -> understood -> shelter chosen (with explanation) -> beds held -> shelter responds -> failure triggers auto-recovery -> sensitive case escalated -> concurrency test shown.

## 17. Behavior in this repo
Be blunt. Do not praise weak decisions. Prefer reliability and clarity over quantity of code. After each task: run tests, show output, list what is still untested.
