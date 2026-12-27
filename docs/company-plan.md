# RecruitRAG company plan

Written 26 December 2026. This is the plan to follow; [delivery-phases.md](delivery-phases.md) records how the platform got here.

## The decision

Sell one thing: **from application to accepted offer, with the admin work done for you and a person making every rejection.**

Do not sell "an ATS with AI". That market is crowded and buyers compare long feature lists. Small companies without a recruiting team lose good candidates because nobody replies, schedules, or chases feedback. That is the job we take over.

| | |
|---|---|
| **First customer** | A company of 20 to 200 people hiring 5 to 50 people a year, where a founder, office manager, or single HR person does it alongside another job |
| **Not yet** | Enterprises (they need SSO contracts, audits and HRIS integrations) and staffing agencies (they need client portals) |
| **Promise** | Every applicant is assessed and answered, and strong ones are offered an interview time, without anyone chasing |
| **Why us** | Evidence for each score, names hidden during review, no automatic rejections, and an audit trail. Competitors add these; we start from them |

## Where the project stands

| Area | State | Verdict |
|---|---|---|
| Tenant isolation, encryption, audit, erasure | Enforced by PostgreSQL and checked in CI | Strong. Rare at this stage, and a sales asset |
| Scoring with evidence | Works without external AI; keyword and similarity based | Good enough to pilot. Accuracy on real resumes is unmeasured |
| Autopilot, booking, live pipeline | Built and tested | The core of the product |
| New customers | Background work ran only for hand-listed organizations; a sole administrator could not publish a job | **Blocked self-service. Fixed in milestone 1** |
| Interview to hire | Stopped after booking | **Half the promise was missing. Built in milestone 1** |
| Email, sign-in, payments | Code exists; never run against real accounts | Needs the owner's accounts |
| Hosting, monitoring, backups in production | Built and rehearsed on one computer with stand-in services; not on a real server | Your accounts, then `docs/go-live.md` |
| Real customers | None | The largest risk in this plan |

## How it works

```mermaid
flowchart LR
  A[Application] --> B[Score with name hidden]
  B -->|strong| C[Invite to book]
  B -->|unclear or weak| P1{{Person decides}}
  P1 -->|invite| C
  P1 -->|decline| X[Polite decline]
  C --> D[Candidate picks a time]
  D --> E[Calendar invitations and reminder]
  E --> F[Interviewer scorecard]
  F --> P2{{Person decides}}
  P2 -->|offer| G[Private offer link]
  P2 -->|decline| X
  G -->|accepts| H[Hired]
```

```mermaid
flowchart TB
  Web[Next.js web] --> API[FastAPI]
  API --> DB[(PostgreSQL, isolated per customer)]
  DB --> W[Worker: scoring, email, reminders]
  W --> Mail[SMTP]
  Id[WorkOS] --> Web
  Pay[Stripe] --> API
```

Engineering rules that do not change:

- A person confirms every rejection and every offer.
- Anything that cannot be scored goes to a person, never to a decline.
- Every automatic step can be retried without repeating its effect.
- The database, not application code, is the last line of customer isolation.
- One PostgreSQL job queue until it is measurably too slow. No new infrastructure before then.

## Roadmap

A milestone is finished when its gate is met, not when its code is written.

| Milestone | What it delivers | Gate |
|---|---|---|
| **1. Complete the hire** (this change) | Work runs for every customer automatically; solo administrators can publish; calendar invitations, rescheduling, reminders, interviewer scorecards, offers with online acceptance | One person goes from application to hired in the browser; isolation check passes on PostgreSQL |
| **2. Live** | Hosted environment, real email domain, live sign-in, error monitoring, tested restore | A stranger signs up and hires a test candidate with no help |
| **3. Three pilots** | Free for 60 days with three real companies; scoring compared with their own judgement | Two of three ask to keep it |
| **4. Paid** | Prices below, plan limits, Google and Microsoft calendar availability, video links | First three paying customers |
| **5. Trust** | Selection-rate reports by voluntary self-identification, independent bias audit, privacy terms, penetration test | A customer's lawyer approves it |
| **6. Growth** | Job board posting, HRIS handoff, SSO contracts | Chosen by what lost deals asked for |

Calendar availability waits for milestone 4 because calendar invitations already reach any Google or Outlook calendar by email. What is missing until then is reading an interviewer's existing appointments.

## Pricing to test

Published entry prices for comparable tools run from about $157 to $300 a month, and sources disagree on the exact figures. These prices are a hypothesis, not a result.

| Plan | Monthly | For |
|---|---|---|
| Starter | $99 | 3 open jobs |
| Growth | $249 | 15 open jobs, automation rules, analytics |
| Custom | From $750 | SSO, audit support, custom terms |

Charge per company with unlimited users. Charging per seat would discourage inviting interviewers, and interviewers are how the product spreads.

As an illustration only: 40 customers averaging $180 a month is $7,200 a month. That would test whether this can support a founder full time.

## What to measure

| Measure | Pilot target | Why |
|---|---|---|
| Time from application to first response | Under 1 hour | The promise |
| Strong candidates who book | Over 60% | Shows the invitation works |
| Autopilot decisions a person would reverse | Under 10% | The trust limit; above it, raise the score threshold |
| Scorecards returned within 24 hours | Over 80% | The usual bottleneck |
| Pilots that ask to continue | 2 of 3 | Decides whether milestone 4 happens |

## Risks

| Risk | Response |
|---|---|
| **Nobody has asked for this yet** | Talk to 15 companies before building past milestone 2 |
| **Scoring misses good people who describe skills differently** | No automatic rejection; compare with human decisions during pilots before making any accuracy claim |
| **Employment AI law.** New York City requires an annual independent bias audit where a tool substantially drives the decision. EU high-risk duties for this category were postponed to 2 December 2027. Colorado's position needs checking | Notify applicants, keep evidence and human decisions, then complete milestone 5. Get legal advice before selling in these places |
| **Invitations land in spam** | Verified sending domain with SPF, DKIM and DMARC before the first pilot |
| **A private link is forwarded** | Links are random, stored only as hashes, expire, and reach one application only |
| **One person knows the whole system** | Runbook, restore drill, and CI are part of milestone 2 |

## What only the owner can do

1. Choose a name and domain, and open accounts for hosting, email, WorkOS, and Stripe.
2. Have 15 conversations with companies that fit the first-customer description.
3. Hire a lawyer for the terms, privacy notice, and hiring-law review.
4. Decide after milestone 3 whether to continue. If fewer than two pilots want to keep it, change the customer or the promise before writing more code.

## Sources

- Prices: [Breezy HR pricing review](https://pin.com/blog/breezy-hr-pricing), [Ashby and Workable comparison](https://www.g2.com/compare/ashby-ashby-vs-workable)
- EU timing: [Council of the EU announcement](https://eeas.europa.eu/delegations/chile/artificial-intelligence-council-gives-final-green-light-simplify-and-streamline-rules_en), [Gibson Dunn summary](https://www.gibsondunn.com/eu-ai-act-omnibus-agreement)
- United States: [Washington University employment AI overview](https://law.washu.edu/ai-policy-and-regulation-resources/labor-employment/)
