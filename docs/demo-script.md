# Demo video script (target 2:50, hard limit 3:00)

One story: report arrives -> shelter chosen with a reason -> beds held -> shelter declines -> automatic recovery -> sensitive case escalated to a human -> concurrency proof -> honest close.

## Before EVERY take (non-negotiable)

1. **Reset the night.** Control room > **Reset demo night** > confirm. This puts shelter occupancy timestamps back to "minutes ago" (otherwise the explanations say "updated 1000 min ago"). Shelter 03 is *deliberately* seeded as stale (140 min) to show the stale-occupancy rule; that is expected.
2. Open these tabs, signed in, in this order: (1) volunteer page on a phone-sized window, (2) shelter page signed in to the shelter the matcher will pick (see step A: it is the nearest eligible shelter to the pin, usually Shelter 04 for a pin near Connaught Place), (3) control room on a desktop-sized window, (4) AWS Console: CloudFormation stack `alaav-dev`, DynamoDB table `alaav-dev` > Explore items, EventBridge Scheduler > Schedules, (5) a PowerShell window at the repo root.
3. Site URL (HTTP, from stack output `SiteUrl`). **Do not say or imply GPS works.** On this HTTP origin the browser blocks it; use the **map pin**.
4. Demo PINs: volunteer `2468`, control `9753`, shelters `1101`..`1112` (SYN-04 = `1104`, SYN-12 = `1112`).
5. Do **not** use the Hindi/Hinglish text box on camera. Bedrock is blocked for this account.
6. Run `scripts\smoke_test.py` **off camera** beforehand only if you want a fresh evidence file; it resets the night when it ends, so reset again after.

## Timeline

| Time | On screen | Say |
|---|---|---|
| 0:00-0:15 | Volunteer page, banner "Demo data: occupancy is SIMULATED" visible | "On a cold night a volunteer finds people outside and has to phone around for a bed. ALAAV makes that one reliable loop. All data you see is simulated and the shelters are synthetic." |
| 0:15-0:40 **A. Report** | Set 2 women, 3 children, tap the map near Connaught Place, **Find a shelter** | "A volunteer reports who is outside and drops a pin. Plain rules, no AI, find an eligible shelter." Point at **Why this shelter** text: eligible, km straight-line, beds, occupancy age. "Distances are approximate straight-line." |
| 0:40-0:55 | Same screen, hold card with countdown; then shelter tab showing the request | "The beds are held with one atomic DynamoDB transaction. The shelter sees it with a countdown." |
| 0:55-1:15 **B. Decline** | Shelter tab: **Decline**, reason "No staff available", confirm; switch to volunteer tab | "The shelter declines. The beds go back in the same write and the case re-routes. Nobody phoned anyone." Volunteer timeline shows decline then a new hold at another shelter. |
| 1:15-1:30 | Second shelter tab/login: **Accept** > **Yes, confirm**; volunteer screen turns green | "The next shelter accepts. The volunteer sees it." |
| 1:30-1:50 **C. Control room** | Control room, open this case: audit timeline | "The audit timeline says who fired every step: shelter via API, system, and for expiry, EventBridge Scheduler or the one-minute sweeper." |
| 1:50-2:15 **D. Sensitive case** | Volunteer: 1 woman, 1 child, tick **medical**, pin, submit. Shows "A human will review this case". Control room > card > **Assign to shelter** > pick Shelter 12 (special-needs), type a note, **Yes, assign** | "A medical concern is never auto-assigned. A reviewer picks a shelter, even one the matcher never uses, and the same capacity-checked transaction still applies." Shelter accepts (SYN-12 / `1112`) if time allows. |
| 2:15-2:30 **E. AWS visible** | Console: CloudFormation stack resources; DynamoDB items; EventBridge Scheduler schedules | "Lambda, API Gateway, DynamoDB, EventBridge Scheduler, S3, all from one SAM template." |
| 2:30-2:45 **F. Concurrency** | PowerShell: `.\.venv\Scripts\python -m pytest tests\integration\test_reservation_engine.py -k test_20_concurrent -q` (takes about 14 s; speak over it or cut). Then control room > **Evidence** tab > card "Concurrency: 20 requests, 5 beds" | "Twenty simultaneous requests for five beds, on a real DynamoDB table: exactly five succeed, fifteen are rejected, capacity never goes negative." |
| 2:45-2:50 | Evidence tab, test-run card | "Last full run: 289 passed and 7 errors from a network certificate flake, all 7 passed on rerun. The AI extraction path is built but blocked by AWS account verification, so it is not evaluated." |

## About the expiry (hold timing): what to say, what not to say

- The hold lasts **90 seconds by configuration**, but the per-hold EventBridge Scheduler schedule is **not exact**: measured 2 to 32 seconds late, and twice the one-minute sweeper expired it first. So say **"about two minutes"**, never "exactly 90 seconds", and never promise which mechanism fires.
- **Do not wait for an expiry live.** Either (a) start one extra case before the take and leave its hold unanswered, so the re-route has happened by the time you show the control-room timeline, or (b) skip the expiry and use the shelter **decline** as the recovery shown (it is instant). If you show an expiry, the timeline line "by EventBridge Scheduler" or "by Sweeper (1-min backstop)" is whichever actually happened; read it, don't guess.

## Things not to claim

- No GPS ("map pin" only). No voice input (not built). No real shelters, real occupancy or real people.
- No AI accuracy numbers (none exist). If asked about the Hindi text box: "built and tested with fakes, blocked by AWS account verification, not evaluated."
- Do not call the PINs security. They are published demo PINs.
- The site is HTTP S3 website hosting because CloudFront was refused for this account; if asked, say exactly that.

## After the take

Reset the night again. Check the video plays signed-out (public or unlisted link in a private window) and is under 3:00.
