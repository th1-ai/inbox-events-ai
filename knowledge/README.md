# knowledge/

This folder is what the agent knows about your spaces and your prices. It reads these files
before it writes a proposal. The numbers come from the files, never from the model.

| File | What it holds | Used for |
|---|---|---|
| `spaces.csv` | One row per space: capacity per layout, hire per day (low and high season), the Saturday wedding uplift | space fit, venue lines |
| `event-seasons.yaml` | Which months are low or high season | price band |
| `event-menus.yaml` | Menus, price per person, minimum guests, notes | menu lines, dietary answers |
| `event-extras.yaml` | AV, flowers, music and so on, with keywords | extra lines |
| `event-terms.md` | Minimum spend, deposit, hold policy (front matter) and the terms text | min spend line, terms in the document |
| `site-visit-slots.yaml` | Weekdays and times for site visits | site visit offer |
| `property.md`, `faq.md` | Facts and answers in plain words | wording of the cover email |
| `signature.md` | The sign-off and the AI disclosure line | every outgoing email |

Each file ships as `<name>.example.<ext>`. The agent uses your real file when it exists and the
example when it does not. Copy and edit:

```bash
cp knowledge/spaces.example.csv knowledge/spaces.csv
cp knowledge/event-menus.example.yaml knowledge/event-menus.yaml
cp knowledge/event-terms.example.md knowledge/event-terms.md
```

Your real files are gitignored. The examples are the invented Marlow House: change every number.

## The space calendar

The calendar is not in this folder. Export it from wherever you keep it to
`data/imports/space_calendar.csv`:

```
date,space_id,status,label,hold_until
2027-06-12,ballroom,booked,Private wedding,
2027-06-19,ballroom,held,Corporate dinner,2027-06-01
```

- `status` is `booked`, `held` or `free`. A date with no row is free.
- `hold_until` is optional. A hold whose `hold_until` date has passed counts as free.
- `space_id` must match `spaces.csv`.
- Without this file the agent never says a date is free. It drafts the proposal and a person checks the date.

## Writing tips

- Use numbers you would sign. A price in the file is a price in the proposal.
- Put allergy facts in the menu `notes`. They are the only source for dietary answers.
- Keep `event-terms.md` short. It is printed in every proposal.
