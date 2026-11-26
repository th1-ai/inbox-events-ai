# Workflow: work the review queue

Objective: the events team approves, edits or rejects every proposal draft. Nothing is sent
without that. In `mode: shadow` (the default) a decision is recorded and nothing is sent; sending
starts only after `workflows/90-go-live.md`.

## See what is waiting

```bash
make review                                 # every item waiting on a person
python3 tools/review.py list --status needs_human
python3 tools/review.py show <id>           # the first 10 characters of the id are enough
```

`needs_human` items carry reasons under `gates` in `show`. Read them first. `[SAMPLE]` marks items
built from the shipped fixtures, not from your mailbox.

## Decide

```bash
python3 tools/review.py approve <id> --note "checked the date in the calendar"
python3 tools/review.py edit <id> --body-file better.txt [--subject "..."]
python3 tools/review.py reject <id> --reason "wrong room"
```

- **Approve** and **edit** queue the draft. An edit stores before and after, which is how the
  drafts learn your voice. A draft with no text cannot be approved: edit it first.
- **Approve** also marks the proposal `approved`. In shadow mode it writes
  `quotes/<quote_id>.json` with `"shadow": true` in the handoff folder (if there is one), so the
  follow-up agent can rehearse.
- **Reject** drops the proposed holds and closes any quote file. The proposal stays `draft`.
- The agent never confirms a date or holds a space. A person applies a proposed hold from
  `data/exports/space_holds.csv` in the calendar, and agrees any discount in writing.

## Send (live mode only)

```bash
python3 tools/review.py send
```

In shadow mode this prints `blocked ... (approval kept)` and sends nothing. In live mode it sends
from the mailbox the enquiry arrived on, threaded with the guest's `In-Reply-To`, with the proposal
document attached and `knowledge/signature.md` appended. After a send it writes the quote file
(`sent_at`, `shadow: false`), the thread record and the done file.

## Other commands

```bash
python3 tools/review.py retry <id>                          # re-queue a failed send
python3 tools/review.py close-quote <quote_id> --reason "booked elsewhere"
python3 tools/review.py stale                               # go-live: clear the shadow queue
```

## What to tell the hotel

After each batch, say how many were approved as written, how many were edited, and the reason
for each edit. Repeated edits belong in `knowledge/` or `prompts/reply.md`: propose the line to change.
