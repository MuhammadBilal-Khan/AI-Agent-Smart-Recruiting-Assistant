# Recruiting pilot

## Preparation

Name a pilot owner, recruiter lead, hiring manager and support contact. Choose a small set of roles and agree on the pilot dates, expected application volume and feedback meeting cadence. Record the chosen ATS, calendar and billing providers and who owns each connection.

## Trial workflow

Use synthetic applicants for the first walkthrough. Create and approve a requisition, add an application, upload a document, schedule an interview, record a scorecard and prepare an offer. Review the resulting tasks with the recruiter lead.

## Feedback

Submit feedback through `POST /pilot/feedback`. Use `bug`, `usability` or `suggestion` as the category and `normal`, `high` or `blocker` as the priority. Exclude applicant details from feedback. The pilot owner can review entries through `GET /pilot/feedback` and update their status with `POST /pilot/feedback/{feedback_id}/status`.

The recruiter workspace also includes a feedback form and an admin review panel.

## Review

Track time to create a requisition, interview scheduling time, failed jobs, missing feedback and unresolved blockers. Review results weekly with the pilot owner. Record a decision to extend, revise or end the pilot. Start a customer pilot only after the responsible owners have completed the outstanding deployment and launch reviews.
