# Connecting your systems

Every connector in this repo is one of three things. We will not tell you an integration exists
when it does not.

| Badge | Means |
|---|---|
| **built** | Written against the real API. |
| **universal** | Works with any system through a common protocol: IMAP and SMTP, a CSV file, a folder. |
| **stub** | Interface only. Calling it raises a clear error with a recipe for adding it. |

Check what works on your machine at any time:

```bash
make doctor
```

## What this agent uses

| System | Adapter | Status | Env vars | Test |
|---|---|---|---|---|
| Email | `mock` | universal | none | `make demo` |
| Email | `imap` (IMAP read, SMTP send) | **universal**: works with any provider | `EMAIL_ADDRESS`, `EMAIL_PASSWORD`, `IMAP_HOST`, `SMTP_HOST` (and `<PREFIX>` copies per mailbox) | `make doctor` |
| Email | `gmail` | built in `core/`, optional, not exercised by this repo's tests | `GOOGLE_CREDENTIALS_FILE`, `GOOGLE_TOKEN_FILE` | `make doctor` |
| Space calendar | CSV `data/imports/space_calendar.csv` | **universal** (read only) | none | `make doctor` |
| PMS | not used (`systems_used: [email]`) | | | |
| Messaging | not used | | | |
| Calendar (real holds) | `core.adapters.get_stub("calendar")` | **stub** | | `make doctor` |
| Handoff folder | filesystem, `tools/handoff.py` | universal | none | `python3 tools/handoff.py status` |

## Email

### Several mailboxes

List each mailbox in `config/agent.yaml`:

```yaml
mailboxes:
  - {name: events, address: events@example.com, env_prefix: ""}
  - {name: weddings, address: weddings@example.com, env_prefix: WEDDINGS_}
```

An empty `env_prefix` reads `EMAIL_ADDRESS`, `EMAIL_PASSWORD`, `IMAP_HOST`, `IMAP_PORT`, `SMTP_HOST`,
`SMTP_PORT` from `.env`. `WEDDINGS_` reads `WEDDINGS_EMAIL_ADDRESS`, `WEDDINGS_EMAIL_PASSWORD` and so
on, and never falls back to the plain variables. Use an **app password**, never the account password.

### What the agent does to your mailbox

- It reads with `BODY.PEEK` on a read-only selection. It never marks mail as read, never moves it,
  never deletes it. The mailbox stays the team's.
- Attachments up to 15 MB are saved under `data/attachments/<dedup_key>/` with a `sha256`. The agent
  never opens or runs them. Larger files are listed without a path.
- A reply goes out from the mailbox the enquiry arrived on, threaded with `In-Reply-To`, with the
  proposal document attached and `knowledge/signature.md` appended.

## Space calendar

`data/imports/space_calendar.csv` (read only):

```
date,space_id,status,label,hold_until
2027-06-12,ballroom,booked,Private wedding,
2027-06-19,ballroom,held,Anniversary dinner,2027-06-01
```

A date with no row is free. A hold whose `hold_until` has passed is free. Without the file the agent
never calls a date free (`availability not checked`). The agent writes no calendar: proposed holds go to
`data/exports/space_holds.csv` for a person to apply.

## The handoff folder (optional)

Set `handoff.dir` to the folder the router and the other Inbox Engine agents share. `intake.mode: auto`
uses it while `router.heartbeat.json` is fresh. The contract is `inbox-handoff/1`: see
`docs/how-it-works.md` and the header of `tools/handoff.py`. The agent writes a heartbeat in
`agents/events.heartbeat.json`, done files in `done/events/`, quote files in `quotes/` and thread records
in `threads/`.

## Implement your own

Two systems are worth connecting next. Open Claude Code in this folder and ask:

- **Real calendar holds.** "Read `docs/integrations.md#implement-your-own` and write the Calendar
  adapter for <our system>. Copy `core/adapters/pms_csv.py` as the shape, read the calendar into
  `data/imports/space_calendar.csv` nightly first, and only then add a hold call that needs a person's
  approval." Keep the guard: every write goes through `guarded_write`.
- **Your event system.** "Write a nightly export from <our event system> to
  `data/imports/space_calendar.csv` in the columns above."

`core/` is shared code and is overwritten when the template updates. Keep your own adapter next to
`tools/` and call it from a tool.
