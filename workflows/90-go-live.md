# Workflow: shadow to live

Objective: decide with the hotel whether approved proposal emails may really be sent, and make
the change safely. This is the hotel's decision, never yours. Raise it only when every box is true.

## Checklist

- [ ] `make doctor` has no `FAIL`. `WARN` on `mode` is expected until the flip.
- [ ] `config/hotel.yaml` has the real hotel, and `knowledge/spaces.csv`, `event-menus.yaml`,
      `event-extras.yaml`, `event-terms.md` and `event-seasons.yaml` are the hotel's own files
      (doctor shows `your file`, not `using the shipped example numbers`).
- [ ] `data/imports/space_calendar.csv` is a real, current export. A stale calendar means a wrong
      "date is free".
- [ ] At least 20 real enquiries went through the review queue, and the events manager has
      read the proposal documents, not only the cover emails.
- [ ] The share of drafts edited before approval is low enough for the team (`make report`).
- [ ] `knowledge/signature.md` exists, has the hotel's sign-off and the AI disclosure line
      (EU AI Act Article 50) for email.
- [ ] A real mailbox is connected (`systems.email.adapter: imap`) and `make doctor` shows it healthy.
- [ ] The team knows the agent only drafts. Dates are confirmed, holds are applied and discounts
      are agreed by a person.
- [ ] `autonomy.reply_to_guest` is `draft` and `send_email` is still in `review.require_approval_for`.
      The pack refuses to start otherwise. There is no config that sends an email without a person's OK.

## Making the change

1. Clear the shadow-era queue, so nothing old goes out:
   ```bash
   python3 tools/review.py stale
   ```
   This also closes the shadow quote files (`"shadow": true`) so the follow-up agent does not
   chase drafts that never left.
2. Edit `config/hotel.yaml`:
   ```yaml
   mode: live
   ```
3. `make doctor`, then one real pass and one watched send:
   ```bash
   make run ARGS="--limit 1"
   python3 tools/review.py list
   python3 tools/review.py approve <id>
   python3 tools/review.py send
   ```
4. Tell the hotel what changed: an approved draft now really leaves the mailbox when someone runs
   `python3 tools/review.py send`. Nothing else is sent. Everything that is not approved still waits.

## Going back

Set `mode: shadow` in `config/hotel.yaml`, or `AGENT_MODE=shadow` in `.env`. Every outbound action
stops on the next pass, with no other change.
