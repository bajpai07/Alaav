# ALAAV: when the cold night is one phone call too slow

**Demo video:** https://youtu.be/Gar2GMGF2uQ · **Code:** https://github.com/bajpai07/Alaav

## The problem this season

The coldest hours of the night are when a bed matters most, and when coordination is weakest. A volunteer finds a woman with two children on a pavement. The first shelter doesn't answer. The second says "maybe". The third has beds, but only for men. Meanwhile another volunteer is sending a different family to the same last beds. Nobody knows who confirmed what, and sensitive cases, a person who is unwell, children with no adult, get handled by whoever picks up.

ALAAV turns that chain of phone calls into one reliable loop: report, match, hold, confirm, recover, escalate.

## What we built

A volunteer opens a phone-sized page, enters how many men, women and children are outside, whether they are one family, whether someone needs medical help, and drops a pin on the map. ALAAV then:

- **finds eligible shelters** with plain, explainable rules and ranks them by fresh occupancy, straight-line distance and free beds, showing the reason in words;
- **holds the beds** in one atomic DynamoDB transaction, so two volunteers can never take the same bed and a shelter never goes below zero;
- **asks the shelter to accept or decline** on its own page, with a countdown;
- **recovers automatically**: on a decline or silence the beds are released in the same write and the next shelter is tried, up to three times, then a human takes over;
- **escalates sensitive cases** (medical concern, children alone, large or unconfirmed mixed groups, no location) to a control-room reviewer, who sees every shelter with the matcher's reasons and can assign one by hand through the same capacity-checked transaction.

The control room adds a live case board, a map, an audit timeline showing who fired each step (shelter, scheduler, sweeper, reviewer) and the real test results.

## The principle: the LLM proposes, deterministic code decides

Bed inventory is a safety matter, so the model never touches it. The only job a language model may have is to read a Hindi or Hinglish sentence and propose counts in a strict schema. Eligibility, ranking, holding, releasing and escalating are ordinary tested code. The model has no tools, its output has no field that can name a shelter or an action, a bad answer is retried once and then fails safe to human review, and report text is never stored or logged. Prompt-injection tests run an "obedient" model through the whole pipeline and show it still cannot cause an assignment.

## Where AWS fits

API Gateway and Lambda serve the API. DynamoDB holds all state and its transactions make double-booking impossible. EventBridge Scheduler creates a one-time expiry per hold, with a one-minute rule as a backstop; every expiry carries the hold version, so a late event can never release a confirmed bed. S3 hosts the UI. SAM and CloudFormation define everything in one template. Bedrock (Nova 2 Lite) extraction is built but not evaluated; calls are currently refused (see below).

## What is real and what is simulated

**Real:** the reservation engine, matcher, state machine, audit log, API, expiry, re-routing, human review and three web pages, deployed in AWS and exercised end to end. Tests run on a real DynamoDB table: 20 simultaneous requests for 5 beds give exactly 5 holds and 15 rejections; ten identical requests create one hold; a late expiry cannot release a confirmed bed. The last full run, on 2026-12-20, was 296 passed with no failures or errors. The deployed smoke test passed 28 of 28 checks.

**Simulated or synthetic:** all twelve shelters are invented, at approximate Delhi coordinates, with simulated occupancy. Distances are straight-line. Role PINs are demo-only and published; this is not production authentication.

**Built but not evaluated:** the Bedrock extraction path is tested against fakes only. Real model calls are refused at the account level (ValidationException: Operation not allowed). We believe this is an account verification hold, but have not confirmed it with AWS Support, so we have no accuracy numbers and claim none. The typed form is the real input. CloudFront was refused, so the UI is on S3 website hosting over HTTP; GPS does not work there, the map pin does. Hindi voice input was not built.

## Limits and next steps

This is a demonstration on synthetic data, not a production service. Next: finish account verification to evaluate real Hindi extraction and serve over HTTPS, replace demo PINs with real authentication, onboard real shelters with consent and real occupancy, and test on real phones with volunteers.

A cold night should never be lost to a missed call, and a bed should never be promised twice.

*AI coding tool used: Claude Code (implementation under my own architecture and design; disclosed in the README with library credits).*
