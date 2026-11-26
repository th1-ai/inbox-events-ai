# How Inbox Events AI works

Inbox Events AI ("The Proposal Writer") reads event enquiries (weddings, meetings,
conferences, private events) and writes a proposal your events team can send. This page is
the design. Every decision that is not in the spec is listed under "Design decisions".

It is one of nine repos in the Inbox Engine pack: one router and eight agents that share one
handoff folder. This repo works alone first. The router is optional.

## The loop in one picture

```mermaid
flowchart TD
    A[make run / tools/run.py --once] --> B{intake mode}
    B -->|handoff| C[claim files from queue/events/]
    B -->|imap| D[fetch unread mail, read only]
    D --> E[prefilter: auto mail, own mail, newsletters]
    E --> F[gate LLM task: is this ours?]
    F -->|no| S[item skipped, reason logged]
    F -->|yes| G[claim_email in claims/]
    C --> H[extract LLM task]
    G --> H
    H --> I[space fit]
    I --> J[date check + nearest free dates]
    J --> K[season band]
    K --> L[price lines, total invariant, minimum spend]
    L --> M[site visit slots]
    M --> N[proposal document]
    N --> O[reply LLM task: short cover email]
    O --> P{deterministic gates}
    P -->|any gate fires| Q[needs_human, draft kept]
    P -->|none| R[pending_review]
    Q --> T[hold suggestion + quote record]
    R --> T
    T --> U[handoff done file, quote file after approval]
```

Replies in an existing proposal thread (intents `quote_reply` and `thread_reply`) skip steps
3 to 8. The agent finds the proposal, answers the question from `knowledge/event-menus.yaml`
notes only, and queues the answer. A discount ask or "we want to book" always goes to a person.

## What decides, and what writes

| Step | Who decides | Notes |
|---|---|---|
| Intake and prefilter | rules | `tools/intake.py` |
| Gate (standalone mode) | LLM task `gate` | accepted only when `is_mine` and confidence at least `intake.gate_confidence` |
| Extract | LLM task `extract` | event type, date, guests, layout, menus, extras, questions |
| Space fit, date check, alternates, season, price, slots | rules | `tools/proposal_engine.py`, no I/O |
| Cover email | LLM task `reply` | short, around the proposal document |
| Amount check | rules | every amount in the email must be in the proposal |
| Gates | rules | the model never decides what needs a person |
| Holds and calendar | nobody | the agent only proposes a hold; it never edits the calendar file |

Every decision leaves a log line a colleague can check, for example
`offered alternates: 2027-05-29, 2027-06-05 (same weekday, all spaces free)` or
`gate: date taken: check before sending`.

## Modes

- **shadow** (default): everything is drafted and queued. Approve, edit and reject record the
  decision. Nothing is sent. The handoff files and the quote files are internal state, so
  they are written in shadow mode too.
- **live**: an approved draft is sent by `python3 tools/review.py send`. Guest-facing sends stay
  locked to `draft`: config validation refuses `send` with one readable line, and
  `send_email` must stay in `review.require_approval_for`.
- `--dry-run` writes nothing: no item, no proposal row, no file, no sequence number, no claim,
  no heartbeat. The only exception is the `runs` table, which gains a row flagged `dry_run`.

## Intake: three ways to get an email

| `intake.mode` | What happens |
|---|---|
| `imap` | The agent reads its own mailboxes (read only, `BODY.PEEK`, never marks, moves or deletes), applies the prefilter, runs the `gate` task. |
| `handoff` | The agent reads `queue/events/` in the shared folder. It never opens a mailbox for intake. |
| `auto` (default) | Handoff when `<dir>/CONTRACT` reads `inbox-handoff/1` and the router heartbeat is younger than `router_stale_minutes`. Otherwise imap. The choice is logged on every pass. |

Both ways create the same item: `source = "email"`, `external_id = dedup_key`. The unique key in
`core.store` makes a double feed impossible. A test runs one fixture email through both ways
and asserts the same `dedup_key`, the same email payload and the same proposal total.

The folder contract `inbox-handoff/1` lives in `tools/handoff.py`. Writes are atomic
(`tmp/` then `os.replace`), claims are exclusive (`O_EXCL`), and nothing is written on
`--dry-run`.

## Data model

Core tables (`items`, `events`, `runs`, `kv`, `sequences`) plus three tables from
`store.migrate()` in `tools/proposal_store.py`:

- `proposals`: one row per `quote_id` and `version`. `status` is `draft | approved | sent |
  replied | accepted | declined | expired`.
- `proposal_lines`: `venue | uplift | menu | extra | min_spend | tax`, with an `explain` text per line.
- `space_holds_proposed`: `proposed | applied | dropped`. A person applies a hold in the calendar.

## Idempotency

- `(source, external_id)` is unique, and the id is the `dedup_key`.
- Stage caches in the item payload (`_gate`, `_extract`, `_plan`) start with an underscore, so a
  payload refresh keeps them. With the `interactive` provider a later call can pend after an
  earlier one resolved. The retry resumes at the pending stage.
- `quote_id` is allocated once, when the plan is built, then cached in `_plan`. A retry never burns
  a second number. `store.next_sequence("quote")` is not incremented on `--dry-run`.
- The standalone claim in `claims/` is created only after the gate has resolved. A gate that
  pends leaves no claim behind.
- `proposals` has a unique key on `(quote_id, version)`. Re-persisting the same plan is a no-op.

## What runs when

| Workflow | Command | Cadence | Provider |
|---|---|---|---|
| main loop | `tools/run.py --once` | every 5 minutes (`schedule.main`) | any |

The cadence comes from the `schedule:` block in `config/agent.yaml`. `make schedule ARGS="--all"`
prints the snippet.

## Design decisions (where the spec was silent)

1. **Space choice.** Spaces named in the email that fit are used. Otherwise the tightest fit
   (smallest capacity that holds the guests, then lowest hire) is chosen. `space_count` asks for
   more than one room. Other rooms that also fit are listed as options in the document.
2. **Lapsed holds.** `space_calendar.csv` has an optional fifth column `hold_until`. A `held` row
   whose `hold_until` is before today is free. A `held` row with no `hold_until` blocks.
3. **No calendar file means no availability claim.** The date status is `unverified`, the draft
   never says the date is free, and the item is `needs_human`.
4. **No date.** With only a month and a weekday, the first matching future date where all spaces are
   free is used. With neither, the item is `needs_human` and the price uses `events.default_band`.
5. **Today.** `AGENT_TODAY` (a `YYYY-MM-DD` string) overrides the clock. The demo and the tests use
   it so the sample dates stay in the future.
6. **Menus without a choice.** A menu with `default_for: [wedding]` is added for that event type.
   Day-delegate menus are billed per person per day (`per_day: true`).
7. **Minimum spend.** Applies to venue, uplift, menus and extras (before tax). Per event type, in the
   hotel currency, in the front matter of `knowledge/event-terms.md`.
8. **Unpriced extras.** An extra not on the price list is named in the document as "to be quoted" and
   fires a gate. The agent never invents a price.
9. **Rejecting a proposal draft** keeps `proposals.status = draft` and records the decision in the
   `review_note` column. `declined` means the guest said no.
10. **Quote files** are written in shadow mode at approval with `"shadow": true`, and in live mode
    after the send. When no handoff folder exists, the quote stays in the database only.
11. **`item_id` in the done file** is the store id (a hex string), not a number.
12. **Fixture ids.** The mock LLM provider finds answers by `dedup_key`:
    `fixtures/expected/<task>/<dedup_key>.json`. `fixtures/expected/INDEX.md` maps each key to its email.
13. **Core already has what the pack needs.** Attachments, the `Message-ID`, `In-Reply-To`, `References`,
    `Auto-Submitted` and `List-Unsubscribe` headers, and one adapter per mailbox come from `core/`
    (`ImapEmail.for_mailbox`). This repo has no mail code of its own: `tools/intake.py` only turns a message
    into an `Inbound`.
14. **Sample emails live in `fixtures/inbound/`** (what the mock mail adapter reads) and the router sample in
    `fixtures/handoff/`. The same email appears in both, with the same `Message-ID`, so the key is the same.
15. **A standalone pass never claims before the gate.** It checks `claims/` for another owner first, runs the
    gate, and only then creates its claim. With no handoff folder there is nothing to claim.
16. **After a decision** `tools/quotes.py` keeps three records in step: the `proposals` row, the quote file and
    the handoff done file. `tools/review.py stale` closes the shadow-era quote files at go-live.
17. **A future router heartbeat** (more than a minute ahead of the clock) counts as stale.
