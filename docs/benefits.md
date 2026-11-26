# The business case

## What it is for

Couples and planners ask several venues at once. A clear proposal on the same day, with the real date
situation, is often what gets the site visit. This agent writes that first proposal from the first
email, so your events team reviews a finished draft instead of starting from a blank page.

**What you get.** A complete first proposal (spaces, layout, menus, total) ready for approval within the
hour, and a quote record the follow-up agent can chase.

## What to measure

`make report` reads the database. Track these before and after you start:

| Measure | Where it comes from | Why it matters |
|---|---|---|
| Time from enquiry to a proposal in the queue | `received_at` against the draft time (shown when a real mailbox is connected) | the same-day promise |
| Enquiries answered the same day | your mailbox, compared with the queue | what the guest feels |
| Share of drafts approved as written | `make report`, edits and rejections | trust in the numbers |
| Share flagged for a person, and why | `make report`, `show <id>` | which rules fire most |
| Site visits booked from proposals | your events team's own log | the real outcome |
| Proposal value by status | `make report` | pipeline size |

ROI figures in a product list are illustrations. Measure your own before and after for four weeks.
This repo does not claim a result for your hotel.

## Honest caveats

- The agent is only as right as `knowledge/`. A wrong hire rate becomes a wrong proposal. A person reads
  the proposal document before it is sent.
- The date check is only as current as your calendar export. Re-export it before you go live and keep it fresh.
- It never confirms a date, holds a space or agrees a discount. The events team still does those, so the
  time saved is the drafting, not the negotiation.
- Large or unusual events always go to a person. That is by design.
- In `shadow` mode nothing is sent. You get the learning first.
