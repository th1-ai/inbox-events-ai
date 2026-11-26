# Workflow: from first email to a proposal draft

Objective: turn each event enquiry into a priced proposal your events team can send, with the
real date situation, and a quote record the follow-up agent can chase. Nothing leaves the
building: every draft waits for a person.

Run it on a schedule (`make schedule ARGS="--all"`, every 5 minutes) or by hand.

## One pass

```bash
make run                         # one real pass
make run ARGS="--dry-run"        # compute and print, write nothing
make run ARGS="--limit 5"        # at most 5 emails per mailbox
```

The pass does this, in order:

1. **Intake.** Picks `handoff` or `imap` (logged: `intake: imap (no handoff folder)`). In `imap`
   mode it reads each mailbox read only and skips mail it has seen. In `handoff` mode it claims
   files from `queue/events/`.
2. **Prefilter** (imap mode). Auto-replies, bounces, bulk mail, the hotel's own mail and
   newsletters are dropped with a reason. No model is called for them.
3. **Gate** (imap mode, model). "Is this an enquiry for a wedding, a meeting, a conference or a
   private event?" Accepted only when `is_mine` and confidence is at least `intake.gate_confidence`.
4. **Extract** (model). Event type, date, guests, layout, menus, extras, questions.
5. **Plan** (rules). Space fit, date check and the two nearest free dates, season band, price
   lines, minimum spend, site-visit slots, proposed hold.
6. **Document** (rules). `data/exports/proposals/<quote_id>.md`, bad news first.
7. **Cover email** (model). Short, around the document. Every amount must be in the proposal.
8. **Gates** (rules). Any reason below sends the item to `needs_human` with the draft kept.
9. **Queue.** `pending_review` or `needs_human`; the handoff done file is written.

## Reasons that always send a draft to a person

| Reason | Where it comes from |
|---|---|
| more guests than `events.max_auto_guests` (250) | config |
| no space holds the guests in that layout | `knowledge/spaces.csv` |
| date taken (the draft opens with it and offers free dates) | calendar |
| no calendar loaded, or no date in the email | calendar |
| the guest asks for a discount, or says "we want to book" | extract + `events.discount_keywords` |
| budget more than `events.budget_gap_pct` under the total | extract + plan |
| extraction confidence under `events.min_confidence` | extract |
| extras not on the price list | `knowledge/event-extras.yaml` |
| guest wrote in a language not in `hotel.languages` | extract |
| an amount in the email that is not in the proposal | rules |

## When the pass stops with exit code 3

The provider is `interactive`. Read each `data/pending/*.prompt.md`, write the answer as JSON
that matches the `.schema.json` beside it to the `.answer.json`, then run the same command again.
Answer `gate` and `extract` exactly as the schema says. Do not invent facts the email lacks.
The retry resumes at the step that was waiting, and the quote number is not used twice.

## Check the result

```bash
make review
python3 tools/review.py show <id>
make report
```

`show` prints the draft, every price line with its explanation, the proposed holds and the path of
the proposal document. Read the document, not only the cover email.

## Edge cases

- **A reply in a proposal thread** (`quote_reply`, `thread_reply`): matched by the `[Q-EVT-...]` tag,
  by the message ids, or by the sender. The question is answered from `knowledge/event-menus.yaml`
  notes only. If the notes do not answer it, the item is `needs_human`.
- **Not found proposal for a reply:** `needs_human` with an empty draft. Write the answer with
  `review.py edit`.
- **Another agent already claimed the email:** skipped with `claimed by <owner>`. That is correct.
- **A date that is not in the future:** the plan still runs; the events team sees the date in the
  document and fixes it.
