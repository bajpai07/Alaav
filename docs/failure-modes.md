# Failure modes: what the system does, and which test proves it

Every row names a test in this repository. "Real table" = runs against the real DynamoDB `alaav-test` table. "Deployed" = `scripts/smoke_test.py` against the live stack. "Fake" = a test double stands in for the service, so the row proves our handling, not the service itself.

Test file shorthand: **RE** `tests/integration/test_reservation_engine.py`, **FA** `test_flow_api.py`, **RC** `test_reroute_cap.py`, **TC** `test_text_cases.py`, **MA** `test_manual_assign.py`, **SI** `test_shelter_inbox.py`, **CR** `test_control_room_api.py`, **U** `tests/unit/...`.

## Reservation and concurrency

| Failure / stress | What the system does | Proof |
|---|---|---|
| 20 requests race for 5 beds | exactly 5 holds; 15 rejected with `INSUFFICIENT_CAPACITY`; `available` never < 0 | RE `test_20_concurrent_holds_vs_5_beds` (real table) |
| Many attempts to hold for one case | exactly one active hold; the rest `CASE_STATE_CONFLICT` | RE `test_same_case_many_concurrent_attempts_gives_one_active_hold` |
| Duplicate submit / client retry with the same key | one hold, one case; replay returns the same hold | RE `test_same_idempotency_key_x10_sequential` / `_concurrent`; FA `test_duplicate_submit_with_same_idempotency_key_creates_one_case_and_one_hold`; deployed smoke "duplicate submit" |
| Same key reused with different parameters | rejected (`IDEMPOTENCY_KEY_REUSED`), nothing changes | RE `test_idempotency_key_reused_with_different_params_is_rejected` |
| Request needs more beds than available / wrong category | refused inside the transaction, no side effects | RE `test_request_larger_than_available_is_rejected`, `test_ineligible_category_rejected_without_side_effects` |
| DynamoDB transaction conflicts / throttling | bounded retries with jitter; gives up cleanly with `CONFLICT_RETRY_EXHAUSTED` (safe to retry); a real condition failure is never retried | U `test_retry_exhaustion.py` (fake client); RE concurrency run shows 4 requests that had to retry on contention |
| Cached shelter view is stale (matcher thinks beds exist) | the transaction says no; the flow falls through to the next candidate | FA `test_stale_capacity_view_falls_through_to_the_next_candidate` |
| Invariant `available + held + occupied + out_of_service = capacity` | checked after scenarios; shown in the shelter and control-room UIs | `assert_invariant` used throughout RE/FA/MA; deployed smoke step 9 (all 12 shelters) |

## Shelter responses and expiry

| Failure | Behaviour | Proof |
|---|---|---|
| Shelter declines | beds return in the same transaction; case re-routes to the next shelter, excluding the decliner | FA `test_decline_returns_beds_and_reroutes_to_next_shelter_excluding_the_decliner`; deployed smoke step 5 |
| Decline delivered twice | second is a no-op, no second re-route | RE `test_decline_returns_beds_atomically_and_second_delivery_is_noop`; FA `test_decline_twice_is_a_noop_and_does_not_reroute_twice` |
| Shelter silent | hold expires; beds return; case re-routes | FA `test_expiry_event_expires_hold_and_reroutes`; **deployed** smoke step 8 (real Scheduler or sweeper, exactly one EXPIRED event) |
| Late/stale expiry event arrives after Accept | no-op; hold stays CONFIRMED | RE `test_stale_expiry_cannot_release_confirmed_hold`; FA `test_late_expiry_event_cannot_release_an_accepted_hold`; RE `test_db_level_guard_blocks_stale_expiry_even_if_app_checks_were_bypassed` |
| Accept after the deadline but before the scheduler ran | refused `HOLD_EXPIRED` | RE `test_expired_hold_cannot_be_confirmed_even_before_scheduler_runs` |
| Accept and expiry race | exactly one wins (12/12 rounds confirmed) | RE `test_confirm_vs_expiry_race_exactly_one_wins` |
| Scheduler never fires / schedule creation fails | non-fatal; the 1-minute sweeper expires overdue holds | FA `test_sweeper_expires_holds_whose_schedule_never_fired`; deployed smoke (sweeper fired first in 2 of 6 runs, case still recovered) |
| Crash between case creation and hold | sweeper re-plans cases stuck without a hold for 30 s+ | FA `test_sweeper_replans_a_case_stuck_without_a_hold` |
| Expiry event for a deleted hold (night reset) | no-op | FA `test_expiry_event_for_deleted_hold_is_a_noop` |
| Scheduler timing is imprecise | observed 2 to 32 s late; correctness does not depend on it | smoke note in `eval/results/smoke-latest.json` |
| Illegal transition / wrong actor / unknown hold | structured error, nothing written | RE `test_illegal_transitions_return_structured_errors`, `test_wrong_actor_is_forbidden`, `test_unknown_hold` |
| Every transition | exactly one audit event | RE `test_every_transition_writes_exactly_one_audit_event` |

## Re-routes and human review

| Failure | Behaviour | Proof |
|---|---|---|
| Four shelters in a row fail | 4th failure escalates to NEEDS_REVIEW inside the same transaction; reserve refuses beyond the cap | RC `test_fourth_decline_escalates_case_inside_the_same_transaction`, `test_reserve_transaction_itself_refuses_when_cap_is_exceeded`; FA `test_three_reroutes_then_escalate_to_needs_review` |
| No eligible shelter | escalate with reasons, no hold | FA `test_no_eligible_shelter_escalates_with_reason` |
| Medical / children alone / group > 6 / unconfirmed mixed group / low confidence | never auto-assigned | FA `test_sensitive_cases_escalate_and_never_get_a_hold`; deployed smoke step 7 |
| Reviewer assigns a case by hand | atomic, control-only, audited; SPECIAL allowed; no capacity -> refused | MA (15 tests incl. `test_fully_out_of_service_shelter_is_refused_and_nothing_changes`, `test_two_reviewers_racing_for_one_case_get_exactly_one_hold`) and 5 mutation checks |
| Reviewer note | never logged; control role only | MA `test_note_is_never_logged_and_only_control_can_read_it` |

## Input, auth, privacy

| Failure | Behaviour | Proof |
|---|---|---|
| Malformed / oversized / non-JSON body, bad fields | 400 structured error, nothing created | FA `test_invalid_case_input_is_400_with_structured_error_and_creates_nothing`, `test_malformed_and_oversized_bodies` |
| Wrong role / wrong PIN / another shelter's PIN | 403 / 401, nothing changes | FA `test_endpoints_require_the_right_role_and_pin`, `test_shelter_pin_is_checked_server_side_per_shelter`; SI `test_inbox_requires_the_shelters_own_pin`; deployed smoke step 4 |
| PIN guessing | 5 wrong PINs lock the subject for 60 s (429) | FA `test_repeated_wrong_pins_lock_out_then_recover` |
| Request content in logs | allow-list logger; bodies/landmarks never logged | FA `test_request_content_is_never_logged`; MA note test |
| Location precision | stored to ~110 m | FA `test_location_is_stored_coarsely` |
| PIN or hash leakage | never returned | FA `test_shelter_list_has_labels_and_never_leaks_pins` |

## AI extraction (built, not evaluated: Bedrock calls are refused at the account level (we believe an account verification hold, unconfirmed))

All rows below use a **fake** model client. They prove our handling of model behaviour, not the behaviour of a real model.

| Failure | Behaviour | Proof |
|---|---|---|
| Model returns invalid JSON / schema violation | one retry that tells the model why, then fail-safe: all zeros, confidence 0 -> human review | U `test_extraction.py`: `test_invalid_then_valid_retries_once_and_tells_the_model_why`, `test_invalid_twice_fails_safe_with_exactly_two_calls`, `test_failsafe_routes_to_human_review` |
| Bedrock throttling / service down / unexpected exception | one retry on throttle, then fail-safe, never a crash | U `test_throttle_then_ok_retries_once`, `test_service_down_fails_safe_without_raising`, `test_unexpected_exception_type_also_fails_safe` |
| Prompt injection in the report text | text is delimited as data; the model has no tools; the output schema has no field for an action or shelter; an obedient model still cannot assign anything | U `test_injection.py`; TC `test_obedient_model_through_the_whole_pipeline_cannot_cause_an_assignment`, `test_valid_but_steered_values_still_go_through_the_matcher_not_the_text` |
| Model contradicts itself (children alone but adults counted) | confidence capped, goes to review | U `test_children_alone_flag_contradicting_the_counts_forces_review` |
| Raw text storage | never stored, never logged | TC `test_raw_text_is_never_stored_anywhere_in_the_table`, `test_raw_text_is_never_logged` |
| Duplicate submit of a text report | the model is not called again | TC `test_duplicate_submit_does_not_call_the_model_again` |
| **Real Bedrock is unavailable (current state)** | the Hinglish box fails safe: case goes to human review and the UI says "AI is unavailable" | observed on the deployed site; real-model calls return `ValidationException: Operation not allowed` / `AccessDeniedException: account being verified` (see README) |

## Not covered / not claimed

- Transcribe failure: no voice path was built.
- Real-model extraction accuracy: never measured.
- Browser behaviour on a real phone, GPS on HTTPS, and automated frontend tests.
- Regional outages, DynamoDB/Lambda service failures beyond the retry/throttle handling tested above.
- A full mutation-testing run (only targeted guard removals were checked).
