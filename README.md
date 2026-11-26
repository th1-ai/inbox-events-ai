# Inbox Events AI: "The Proposal Writer"

Drafts wedding and meeting proposals from the first email.

It is a template repo. Clone it, open Claude Code in the folder, and your own Claude sets it up
for your hotel. It starts in **shadow mode**: it drafts and queues, and sends nothing until you say so.

> Part of the Inbox Engine pack: 1 router and 8 agents that share one handoff folder.
> This repo works on its own. The router is optional. See [About](#16-about).

## 2. What it does, what it won't do

### What it does

Drafts wedding and meeting proposals from the first email. It checks which of your spaces are free on the date, fits the guest count to each room's layout, prices venue hire, menus and extras from your price list, and writes a proposal your events team can send. If the date is taken, it says so first and offers the nearest free dates.

### What it won't do

Never confirms a date, holds a space or agrees a discount. Never sends without your team's OK. Large or unusual events, and any price talk, go to your events team with the proposal already drafted.

### Why it matters

Couples and planners ask several venues at once. A clear proposal on the same day, with the real date situation, is often what gets the site visit.

### What to expect

A complete first proposal (spaces, layout, menus, total) ready for approval within the hour, and a quote record the follow-up agent can chase.

In practice: an enquiry arrives, and a few minutes later your events team finds two things in the
review queue. One is a short cover email. The other is a proposal document with a date check, a room
and layout that fit, a price table where every line says how it was worked out, the terms, and three
site-visit times. The numbers come from your files, not from a model.

## 3. Who it's for

- Hotels and venues that take weddings, meetings, conferences and private events by email.
- An events or sales team that answers the first email by hand today and wants a finished draft to
  check instead of a blank page.
- Any size. A hotel with three spaces and one events manager gets the same agent as a resort with ten.
- Restaurants with a private room: list the room in `knowledge/spaces.csv`. The logic is the same.

It does not replace the events manager. Dates, holds, discounts and unusual events stay with a person.
If your team also wants checklists, banquet event orders or deposit chasing after the event is won,
that is the job of the separate `event-wedding-ai` template.

## 4. How it works

```mermaid
flowchart TD
    A[make run, every 5 minutes] --> B{intake mode}
    B -->|handoff| C[claim files from the router's queue]
    B -->|imap| D[read unread mail, read only]
    D --> E[prefilter: auto mail, own mail, newsletters]
    E --> F[gate: is this an event enquiry?]
    F -->|no| S[skipped, reason logged]
    F -->|yes| G[claim the email]
    C --> H[extract: type, date, guests, layout, menus, extras]
    G --> H
    H --> I[space fit]
    I --> J[date check and nearest free dates]
    J --> K[season band]
    K --> L[price lines, total check, minimum spend]
    L --> M[site visit slots]
    M --> N[proposal document]
    N --> O[cover email draft]
    O --> P{rules: does a person need to look?}
    P -->|yes| Q[needs_human, draft kept]
    P -->|no| R[pending_review]
    Q --> T[proposed hold and quote record]
    R --> T
```

**Rules decide, the model writes.** The model does three jobs: it says whether an email is an event
enquiry (the gate), it reads the facts out of the email (extract), and it writes the cover email. Space
fit, dates, season, prices, totals, minimum spend and every reason a person must look are plain code you
can read in `tools/proposal_engine.py` and `tools/pipeline.py`. Every decision leaves a log line.

**Two ways in.** In `imap` mode the agent reads its own mailboxes. In `handoff` mode it reads files the
router wrote to a shared folder. With the default `auto` it uses the folder while the router is alive and
reads its own mail otherwise. Both produce the same item for the same email.

**Modes.**

| Mode | What happens |
|---|---|
| `shadow` (default) | Drafts and queues. Approve, edit and reject are recorded. Nothing is sent. |
| `live` | Approved drafts are sent by `python3 tools/review.py send`. Everything else still waits. |

**The review loop.**

```
email -> draft -> pending_review / needs_human -> a person approves, edits or rejects -> (live) send
```

**What runs when.**

| Workflow | Command | Cadence | Provider |
|---|---|---|---|
| Main loop (intake, proposal, queue) | `tools/run.py --once` | every 5 minutes (`schedule.main` in `config/agent.yaml`) | any |

There are no sub-agents and no coach layer in this repo.

## 5. What you need

- [ ] Python 3.11 or newer and `make`.
- [ ] A mailbox for event enquiries with IMAP and SMTP access, and an **app password** for it
      (not the login password). Not needed for the demo.
- [ ] Your spaces with capacities for each layout, your hire rates, menus with prices and allergy notes,
      extras, minimum spend, deposit and hold terms. The events manager has these.
- [ ] An export of your space calendar as a CSV file (columns in `knowledge/README.md`).
- [ ] Claude Code (to set up and, with the `interactive` provider, to answer the agent's questions), or
      your own Anthropic API key for the `anthropic` provider.
- [ ] About 30 minutes for the demo and the price list. About 2 hours with the mailbox and the calendar.
- [ ] Optional: `inbox-router-ai` and the other Inbox Engine repos, if you want one router in front of all of them.

## 6. Quick start (5 minutes, no credentials)

```bash
git clone <this repo> inbox-events-ai
cd inbox-events-ai
make setup
make demo
```

`make demo` forces the mock model, shadow mode and sample mail, so a blank `.env` is fine. It pretends
today is 11 January 2027 so the sample dates stay in the future. It runs the real loop twice: once
reading six sample emails itself, once fed by a throwaway router folder. This is what you should see:

```text
Inbox Events AI demo: six sample emails from fixtures/inbound/, sample price list and calendar.
[info ] intake: imap (intake.mode is imap)
[info ] date taken: Marlow Ballroom booked on 2027-06-12
[info ] offered alternates: 2027-05-29, 2027-06-05 (same weekday, all spaces free)
[info ] needs_human: Q-EVT-20270111-0001: Marlow Ballroom, 120 banquet, Saturday 12 June 2027 (blocked), total $30,920.00 reasons=date taken: check before sending
[info ] pending_review: Q-EVT-20270111-0002: The Library Room, The Terrace Room, 18 classroom, Tuesday 16 March 2027 (free), total $6,332.00
[info ] needs_human: Q-EVT-20270111-0003: no space fits, 300 banquet, Saturday 16 October 2027 (no_space), total $0.00 reasons=300 guests is over the limit of 250 | 300 banquet guests: no space holds that | extras not on the price list: stage | drafting: no single space holds this group
[info ] pending_review: answer in the Q-EVT-20270111-0001 thread
[info ] skipped: prefilter: auto mail (auto-reply, bounce or bulk) dedup_key=11c4ced3d2324ef4 origin=imap
[info ] skipped: gate: not an events enquiry (other, confidence 0.96): a room booking for a stay, not an event dedup_key=ac9dd05f4480bd17 origin=imap

1. Standalone (intake: imap)
  needs_human     Q-EVT-20270111-0001   Wedding enquiry for Saturday 12 June 2027
                                          flag: date taken: check before sending
  pending_review  Q-EVT-20270111-0002   Two meeting rooms, 16-17 March
  needs_human     Q-EVT-20270111-0003   Foundation gala, 300 guests, 16 October
                                          flag: 300 guests is over the limit of 250
                                          flag: 300 banquet guests: no space holds that
                                          flag: extras not on the price list: stage
                                          flag: drafting: no single space holds this group
  pending_review  Q-EVT-20270111-0001   Re: Wedding enquiry for Saturday 12 June 2027
  skipped         -                     Out of office: Re: Two meeting rooms, 16-17 Ma
                                          why skipped: prefilter: auto mail (auto-reply, bounce or bulk)
  skipped         -                     Two nights in April, double room
                                          why skipped: gate: not an events enquiry (other, confidence 0.96): a room booking for a stay,
[info ] intake: handoff (router seen 0 min ago)
[info ] date taken: Marlow Ballroom booked on 2027-06-12
[info ] offered alternates: 2027-05-29, 2027-06-05 (same weekday, all spaces free)
[info ] needs_human: Q-EVT-20270111-0001: Marlow Ballroom, 120 banquet, Saturday 12 June 2027 (blocked), total $30,920.00 reasons=date taken: check before sending
[info ] pending_review: Q-EVT-20270111-0002: The Library Room, The Terrace Room, 18 classroom, Tuesday 16 March 2027 (free), total $6,332.00
[info ] needs_human: Q-EVT-20270111-0003: no space fits, 300 banquet, Saturday 16 October 2027 (no_space), total $0.00 reasons=300 guests is over the limit of 250 | 300 banquet guests: no space holds that | extras not on the price list: stage | drafting: no single space holds this group
[info ] pending_review: answer in the Q-EVT-20270111-0001 thread

2. Fed by the router (intake: handoff)
  needs_human     Q-EVT-20270111-0001   Wedding enquiry for Saturday 12 June 2027
                                          flag: date taken: check before sending
  pending_review  Q-EVT-20270111-0002   Two meeting rooms, 16-17 March
  needs_human     Q-EVT-20270111-0003   Foundation gala, 300 guests, 16 October
                                          flag: 300 guests is over the limit of 250
                                          flag: 300 banquet guests: no space holds that
                                          flag: extras not on the price list: stage
                                          flag: drafting: no single space holds this group
  pending_review  Q-EVT-20270111-0001   Re: Wedding enquiry for Saturday 12 June 2027

Same emails, same proposals both ways (3 proposals, 4 done files written for the router).
Proposal documents: data/exports/proposals/ (3 files). Proposed holds: data/exports/space_holds.csv (a person applies them).
2 of 4 drafts need a person first (taken date, 300 guests, no space that fits). See docs/safety.md.
Nothing was sent: mode is shadow, and the demo never calls send().
Next: `make review` shows the queue, or read workflows/10-proposal.md.

DEMO OK — 6 items processed, 4 drafted, 0 sent (shadow)
```

What the six emails show:

| Email | What happens |
|---|---|
| Wedding for 120 on Saturday 12 June 2027 | The ballroom is booked. The draft opens with that, offers 29 May and 5 June, and is flagged `needs_human`. |
| Two meeting rooms, classroom for 18 | A clean proposal: both rooms free, low-season prices, three site-visit times. `pending_review`. |
| Foundation gala, 300 guests | No space holds 300 and it is over the 250 limit. A person decides. `needs_human`. |
| "Is the plated dinner gluten free?" | Matched to the wedding proposal, answered from the menu notes only. `pending_review`. |
| An out-of-office auto-reply | Dropped by the prefilter. No model call. |
| A room booking for a stay | The gate says it is not an events enquiry. Skipped. |

Look around:

```bash
make review                                    # the queue
python3 tools/review.py show <id>              # a draft, its price lines and its reasons
make report                                    # what the agent did
```

The proposal documents are in `data/exports/proposals/`. Proposed holds are in
`data/exports/space_holds.csv`. If `make demo` does not end with `DEMO OK`, read
`workflows/99-troubleshooting.md`.

## 7. Set up with Claude Code

Open Claude Code in this folder (`claude`) and paste one prompt per phase. Claude reads `CLAUDE.md`
and the workflow named in the prompt, and tells you what it is doing in plain words. Do the phases in order.

**Phase 1: install, check, demo.** Follows `workflows/00-setup.md`, steps 1 and 2.

```text
Read README.md and CLAUDE.md. Then follow workflows/00-setup.md steps 1 and 2: run make setup,
make doctor and make demo. Tell me what each result means in plain words, and what the FAIL and
WARN lines in doctor are still waiting for. Do not change any config yet.
```

**Phase 2: your hotel and your price list.** Follows `workflows/00-setup.md`, steps 3 and 4.

```text
Follow workflows/00-setup.md steps 3 and 4. My hotel is <name>, time zone <zone>, currency <code>,
languages <list>. Copy the example knowledge files to real ones and ask me, one file at a time, for
the real values: spaces and capacities, hire rates by season, menus with prices and allergy notes,
extras, minimum spend, deposit and hold terms, site-visit times. Never invent a number. Show me the
files when you are done and run make doctor.
```

**Phase 3: the space calendar.** Follows `workflows/00-setup.md`, step 5.

```text
Follow workflows/00-setup.md step 5. Help me export my space calendar to
data/imports/space_calendar.csv in the columns date,space_id,status,label,hold_until. The space_id
values must match knowledge/spaces.csv. Run make doctor and tell me how many rows it read.
```

**Phase 4: let the agent think with you.** Follows `workflows/10-proposal.md`.

```text
Follow workflows/10-proposal.md. The provider is interactive, so run make run, and when it stops
with exit code 3 read each prompt in data/pending/, answer it as the schema says, and run the same
command again. After each pass show me the queue in plain language: who wrote, what they want,
what the proposal comes to, and why anything was flagged.
```

**Phase 5: connect the mailbox.** Follows `workflows/00-setup.md`, steps 7 and 8.

```text
Follow workflows/00-setup.md step 7. Set systems.email.adapter to imap, list my mailbox under
mailboxes in config/agent.yaml, and tell me exactly which variables to put in .env. Do not ask me
to paste the password into this chat: I will edit .env myself. Then run make doctor and make run
with --dry-run, and explain what it would have done.
```

**Phase 6: work the queue.** Follows `workflows/80-review.md`.

```text
Follow workflows/80-review.md. Show me every item waiting, one at a time, with the proposal
document and the reasons it was flagged. Wait for my decision on each. Use review.py approve, edit
or reject exactly as I say. After the batch, tell me which edits repeat and which line in
knowledge/ or prompts/reply.md would stop them.
```

**Phase 7: go live, when you are ready.** Follows `workflows/90-go-live.md`.

```text
Walk me through workflows/90-go-live.md. Check every box with evidence from make doctor,
make report and the queue. Do not change mode to live unless I say so in this chat.
```

## 8. Connect your systems

Each connector has a badge: **built** (written against the real API), **universal** (any system, through
a protocol, a file or a folder) or **stub** (an interface that says honestly it does nothing yet).
`make doctor` shows what works on your machine. Details and recipes are in `docs/integrations.md`.

| System | Adapter | Badge | Env vars |
|---|---|---|---|
| Email | `imap` (IMAP read, SMTP send) | **universal** | `EMAIL_ADDRESS`, `EMAIL_PASSWORD`, `IMAP_HOST`, `SMTP_HOST` |
| Email, several mailboxes | `imap` with `env_prefix` | **universal** | `<PREFIX>EMAIL_PASSWORD` and so on |
| Space calendar | CSV export | **universal** | none |
| PMS | not used by this agent | | |
| Real calendar holds | `core.adapters.get_stub("calendar")` | **stub** | |

IMAP and SMTP work with any provider. The CSV calendar works with any system that can export a file.
Everything else named here is a stub. The agent proposes holds in a file. A person applies them.

### Email

```bash
# .env, one block per mailbox. An empty env_prefix in config/agent.yaml uses these plain names.
EMAIL_ADDRESS=events@example.com
EMAIL_PASSWORD=an-app-password
IMAP_HOST=imap.example.com
SMTP_HOST=smtp.example.com
```

Several mailboxes: give each one an `env_prefix` under `mailboxes:` in `config/agent.yaml`
(for example `WEDDINGS_`), then set `WEDDINGS_EMAIL_ADDRESS`, `WEDDINGS_EMAIL_PASSWORD` and the rest in `.env`.
The agent reads mail without marking, moving or deleting anything. A reply goes out from the mailbox the
enquiry arrived on, threaded with the guest's message.

### Space calendar

Export your calendar to `data/imports/space_calendar.csv`:

```text
date,space_id,status,label,hold_until
2027-06-12,ballroom,booked,Private wedding,
2027-06-19,ballroom,held,Anniversary dinner,2027-06-01
```

A date with no row is free. A hold past its `hold_until` date is free. Without the file the agent never
calls a date free: it drafts the proposal and flags it.

### The router's folder (optional)

```yaml
# config/agent.yaml
intake:
  mode: auto          # auto | handoff | imap
handoff:
  dir: ../inbox-handoff
```

`python3 tools/handoff.py status` shows which mode the next pass uses, and why.

## 9. Run it

```bash
make run                         # one real pass
make run ARGS="--dry-run"        # compute and print, write nothing
make run ARGS="--limit 5"        # at most 5 emails per mailbox
make watch                       # keep running every 5 minutes until you stop it
make review                      # what is waiting for a person
make report                      # volumes, flags, edits, proposal value, model spend
```

### The review queue

```bash
python3 tools/review.py list
python3 tools/review.py show <id>
python3 tools/review.py approve <id>
python3 tools/review.py edit <id> --body-file better.txt
python3 tools/review.py reject <id> --reason "wrong room"
python3 tools/review.py send            # live mode only
```

In shadow mode `approve` is recorded and `send` prints `blocked`. See `workflows/80-review.md`.

### Schedule it

`make schedule ARGS="--all"` prints one snippet per job in the `schedule:` block of `config/agent.yaml`.
There is one job: the main loop, every 5 minutes.

```bash
make schedule ARGS="--all"                       # cron, ready to paste into crontab -e
make schedule ARGS="--all --target launchd"      # a Mac that sleeps
make schedule ARGS="--all --target systemd"      # a Linux server
```

```text
# job: main  cadence: */5 * * * *  (from config/agent.yaml schedule.main)
*/5 * * * * cd /path/to/inbox-events-ai && /path/to/inbox-events-ai/.venv/bin/python tools/run.py --once >> /path/to/inbox-events-ai/data/logs/cron.log 2>&1
```

Start the schedule only after you have worked a few real passes by hand.

### Which model, and what it costs

| `llm.provider` | How it works | Cost |
|---|---|---|
| `mock` | canned answers from `fixtures/expected/`. Demo and tests. | none |
| `interactive` | parks each prompt in `data/pending/` for your Claude Code session to answer | no extra model call |
| `claude-code` | runs the `claude` command on your own Claude Code login | your Claude subscription |
| `anthropic` | the Anthropic API with your own key (`ANTHROPIC_API_KEY`) | your API bill |

An honest note on `claude-code`: using a personal Pro or Max subscription for automated, scheduled work is
subject to Anthropic's usage policy and rate limits. It suits a trial and a low volume. For production
volume, use the `anthropic` provider with an API key. The default model is `claude-opus-5`, set in
`config/hotel.yaml`. A pass makes at most three model calls per event enquiry.

## 10. Go live

Do this only when the hotel decides. `workflows/90-go-live.md` is the full checklist. The short version:

- [ ] `make doctor` has no FAIL, and shows your own files instead of the shipped example numbers.
- [ ] The calendar export is real and current.
- [ ] At least 20 real enquiries went through the queue, and the events manager read the proposal documents.
- [ ] `knowledge/signature.md` has your sign-off and the AI disclosure line.
- [ ] A real mailbox is connected.

Then:

```bash
python3 tools/review.py stale       # clear the shadow-era queue and close its shadow quote files
```

and set `mode: live` in `config/hotel.yaml`. Run one pass, approve one draft, run
`python3 tools/review.py send`, and watch it go. Nothing else changes: the agent still never sends
without an approval, and still never confirms a date, holds a space or agrees a discount.

**Kill switch.** `mode: shadow` in `config/hotel.yaml`, or `AGENT_MODE=shadow` in `.env`, stops every
outbound action on the next pass.

**What the pack locks, even live.** Email to a guest stays at `draft`. `autonomy.reply_to_guest: send`
and a missing `send_email` in `review.require_approval_for` are refused at start-up with one readable line.

## 11. Guardrails & safety

Full detail is in `docs/safety.md`. The short list:

**It never:**

- confirms a date, holds a space or agrees a discount
- says a date is free unless every requested space is free on every day of the event
- sends an email without a person's approval, and sends nothing at all in shadow mode
- edits your calendar: it proposes a hold in a file and a person applies it
- invents a price: every number comes from `knowledge/`, and every amount in the cover email must also be in the proposal
- marks, moves or deletes mail in your mailbox
- opens or runs an attachment

**It always hands to a person, with the proposal already drafted, when:**

- there are more guests than `events.max_auto_guests` (250), or no space holds them
- the date is taken, there is no calendar, or there is no date in the email
- the guest asks for a discount, or says they want to go ahead
- the stated budget is more than 20 percent under the total
- the model is under 80 percent sure of what it read
- the enquiry asks for an extra that is not on your price list
- the guest wrote in a language that is not in `hotel.languages`

**Data handling.** Everything stays in this folder (`data/agent.db`, `data/logs/`, `data/exports/`,
`data/attachments/`). Card numbers and IBANs are masked before an email is stored, logged or shown to a
model. With `llm.provider: anthropic` or `claude-code`, the prompt (the email and your price list facts)
goes to Anthropic. With `mock` or `interactive`, nothing leaves the machine through this agent. There is no
telemetry and no cloud service behind this repo.

**The AI disclosure line (EU AI Act, Article 50).** Guests must be told when they are reading AI-assisted text.
`knowledge/signature.md` is appended to every email the agent sends. Keep a line like this in it:

```text
This message was drafted with AI assistance and checked by our events team before it was sent.
```

`workflows/90-go-live.md` checks the file exists and was edited.

## 12. Sub-agents in this repo

None. This repo has one job: the proposal. There is no coach layer.

It does work with its siblings through the handoff folder (see section 16):

- the router sends event enquiries here
- this agent writes `quotes/<quote_id>.json` on approval so the follow-up agent can chase the proposal
- a reply inside one of this agent's proposal threads is sent back here by the router

## 13. Customising

| To change | Edit |
|---|---|
| Spaces, capacities, hire rates, Saturday wedding uplift | `knowledge/spaces.csv` |
| Which months are low or high season | `knowledge/event-seasons.yaml` |
| Menus, prices, minimum guests, allergy notes, defaults per event type | `knowledge/event-menus.yaml` |
| Extras and the words that mean them | `knowledge/event-extras.yaml` |
| Minimum spend, deposit, hold length, the terms text | `knowledge/event-terms.md` |
| Site visit weekdays and times | `knowledge/site-visit-slots.yaml` |
| The sign-off and the AI line | `knowledge/signature.md` |
| Facts and wording the cover email may use | `knowledge/property.md`, `knowledge/faq.md` |
| The limits (250 guests, 80 percent confidence, budget gap, hold days, tax rate) | `events:` in `config/agent.yaml` |
| Words that count as a discount ask | `events.discount_keywords` in `config/agent.yaml` |
| Files attached to every proposal (brochure, menus PDF) | `events.attachments` in `config/agent.yaml` |
| How often it runs | `schedule:` in `config/agent.yaml`, then `make schedule ARGS="--all"` |
| How the gate, the extraction and the cover email think | `prompts/gate.md`, `prompts/extract.md`, `prompts/reply.md` |

Run `make run ARGS="--dry-run"` after you change a prompt, to see the effect with nothing written.

**Add a language.** Add its two-letter code to `hotel.languages` in `config/hotel.yaml`. The agent replies
in the guest's language when it is in that list. Otherwise it drafts in your first language and flags the
item, so your team can read what they approve.

**Money.** Every amount is written in `hotel.currency`. Set it once in `config/hotel.yaml`.

**Do not edit `core/`.** It is shared code, identical in every repo of this family, and template updates
overwrite it. Put your own code in `tools/`.

## 14. Troubleshooting & FAQ

`workflows/99-troubleshooting.md` has the full table. The common ones:

**`make demo` does not end with `DEMO OK`.** Run `make setup` again and check `python3 -V` is 3.11 or newer.

**Every date says "availability not checked".** The agent has no calendar. Export it to
`data/imports/space_calendar.csv` and run `make doctor`.

**The run stops with exit code 3.** That is not an error. The provider is `interactive`, and the agent is
waiting for your Claude Code session to answer a prompt in `data/pending/`.

**`config error: autonomy.reply_to_guest is 'send'`.** In this pack email to a guest is locked to draft.
Set it back to `draft`.

**`handoff folder ../inbox-handoff not found`.** `intake.mode` is `handoff` and there is no router folder.
Run the router setup, or set `intake.mode: imap` (or `auto`).

**Why was a good enquiry skipped?** Read `data/logs/<date>.jsonl` or the line printed by `make run`.
It says which rule or which gate answer skipped it, with the confidence.

**Can it reply in Spanish?** Yes, when `es` is in `hotel.languages` and the guest wrote in Spanish.
Check the price list wording and the menu notes in that language.

**Does it read the PMS?** No. It reads your event price list and your space calendar export.

**What if the guest wants to book?** That draft is flagged. A person confirms the date in writing.

## 15. Measuring the benefit

The point is a same-day proposal that gets the site visit. Measure that, not a promise.

```bash
make report
```

| Measure | Where |
|---|---|
| Emails seen, proposal drafts, flagged for a person | `make report` |
| Drafted within one hour of the email | `make report` (needs a real mailbox: sample mail has no real arrival time) |
| Approved as written, edited, rejected | `make report`, and `python3 tools/review.py list` |
| Proposal value by status | `make report` |
| Model calls, tokens and cost | `make report` |
| Site visits booked and events won | your own events log |

Write down how long your team takes today from enquiry to proposal, and how many enquiries wait until the
next day. Compare after four weeks. `docs/benefits.md` lists the caveats.

## 16. About

Built by [TH1](https://th1.ai). MIT licence (see `LICENSE`). Want it set up and run for you? Visit [th1.ai](https://th1.ai).

### Other agents in the pack

This repo is part of the Inbox Engine pack: 1 router and 8 agents that share one handoff folder
(contract inbox-handoff/1, implemented in `tools/handoff.py`). Each repo also works on its own.

| Repo | Job |
|---|---|
| [inbox-router-ai](https://github.com/th1-ai/inbox-router-ai) | reads every mailbox and hands each email to the right agent |
| [inbox-enquiry-ai](https://github.com/th1-ai/inbox-enquiry-ai) | answers rate and availability emails with a priced quote draft |
| [inbox-groups-ai](https://github.com/th1-ai/inbox-groups-ai) | turns group and corporate requests into priced group quotes |
| [inbox-changes-ai](https://github.com/th1-ai/inbox-changes-ai) | date changes, cancellations and small booking edits, policy checked first |
| [inbox-ota-ai](https://github.com/th1-ai/inbox-ota-ai) | matches Booking.com and Expedia notification emails to the PMS |
| [inbox-concierge-ai](https://github.com/th1-ai/inbox-concierge-ai) | pre-arrival requests: transfers, tables, special occasions |
| [inbox-follow-up-ai](https://github.com/th1-ai/inbox-follow-up-ai) | follows up quotes nobody answered, on day 2 and day 5 |
| [inbox-invoices-ai](https://github.com/th1-ai/inbox-invoices-ai) | routes supplier bills to accounts |

**How they connect.** Clone the repos side by side in one parent folder, so that
inbox-router-ai, inbox-enquiry-ai and the others sit next to each other. They all default to the
same shared folder, inbox-handoff next to them (`handoff.dir` in `config/agent.yaml`), which the
router creates with its own handoff-init step. The router writes work there and each agent takes its
own share. When the router is not running, an agent falls back to its own intake (`intake.mode: auto`).

**Changelog.** `0.1.0`: first release. Shadow mode only by default, guest email locked to draft.
