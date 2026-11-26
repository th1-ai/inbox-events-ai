# Workflow: when something breaks

Read the whole message first. Every tool in this repo prints one line with the fix.

| Symptom | Likely cause | Fix |
|---|---|---|
| `make demo` does not print `DEMO OK` | dependencies missing, or Python older than 3.11 | `make setup`, then `python3 -V` |
| `config error: autonomy.reply_to_guest is 'send'` | the pack locks guest emails to `draft` | set it to `draft` in `config/agent.yaml` |
| `config error: review.require_approval_for does not list send_email` | the approval gate was removed | add `send_email` back in `config/hotel.yaml` |
| `handoff folder ../inbox-handoff not found: ...` | `intake.mode: handoff` and no folder | run `inbox-router-ai` setup, or set `intake.mode: imap` |
| `error: knowledge/spaces.csv is missing` | a price list file is gone | copy the `.example` twin back |
| `error: ... is not valid YAML` | indentation | two spaces, no tabs; compare with the `.example` file |
| exit code 3 | `interactive` provider is waiting | answer the prompts in `data/pending/`, run the same command again |
| every date shows `availability not checked` | no `data/imports/space_calendar.csv` | export the calendar there |
| a date is called taken that is free | a `held` row with no `hold_until`, or a `booked` row | fix the calendar row; a hold needs a date to lapse |
| `skipped: claimed by inbox-...-ai` | another agent owns the email | nothing: this is the pack working |
| `skipped: prefilter: newsletter` | `List-Unsubscribe` header and no thread match | nothing |
| a good enquiry is skipped by the gate | confidence under `intake.gate_confidence` | read the reason in the log, lower the value a little, or edit `prompts/gate.md` |
| the same email shows up twice | it does not: the key is the `dedup_key` | `python3 tools/review.py list` shows one item |
| `blocked ... mode is shadow` on send | working as designed | `workflows/90-go-live.md` |
| `cannot do that: this draft has no text yet` | a `needs_human` item with no draft | `review.py edit <id> --body-file FILE` |
| mailbox login fails | not an app password, or wrong `env_prefix` variable | `docs/integrations.md#email` |

## Where to look

- `data/logs/<date>.jsonl`: every decision with its reason and run id.
- `python3 tools/handoff.py status`: which intake mode runs, and why.
- `make run ARGS="--dry-run"`: what the next pass would do, with nothing written.
- `python3 tools/review.py show <id>`: the draft, the price lines and the gate reasons.

If you fix something new, add a row here. Do not delete the others.
