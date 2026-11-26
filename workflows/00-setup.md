# Workflow: first-run setup

Objective: get Inbox Events AI from a fresh clone to a working demo, then to your own spaces,
prices and mailbox, in one sitting. You are the hotel's Claude Code session.

## Steps

1. **Install and check.**
   ```bash
   make setup
   make doctor
   ```
   `make setup` creates the virtualenv, installs `requirements.txt`, and copies `.env.example`
   to `.env` and every `config/*.example.yaml` to `config/*.yaml` (never over your own copies).
   Right after setup `make doctor` shows FAIL or WARN lines for the hotel identity, the shipped
   example price list and the sample calendar. That is expected.

2. **Run the demo.** No credentials.
   ```bash
   make demo
   ```
   Expect six sample emails, two passes (standalone, then fed by a router folder), and the last
   line `DEMO OK`. If you do not see it, stop and read `workflows/99-troubleshooting.md`.

3. **Fill in the property.** Edit `config/hotel.yaml`: name, time zone, currency, languages,
   address, `contacts`. The agent writes money in `hotel.currency` and replies only in the
   languages in `hotel.languages`.

4. **Load the price list.** Copy each example and replace every number with the hotel's own:
   ```bash
   cp knowledge/spaces.example.csv         knowledge/spaces.csv
   cp knowledge/event-seasons.example.yaml knowledge/event-seasons.yaml
   cp knowledge/event-menus.example.yaml   knowledge/event-menus.yaml
   cp knowledge/event-extras.example.yaml  knowledge/event-extras.yaml
   cp knowledge/event-terms.example.md     knowledge/event-terms.md
   cp knowledge/site-visit-slots.example.yaml knowledge/site-visit-slots.yaml
   cp knowledge/property.example.md        knowledge/property.md
   cp knowledge/faq.example.md             knowledge/faq.md
   cp knowledge/signature.example.md       knowledge/signature.md
   ```
   Ask the events manager for the real capacities, hire rates, menu prices and notes. Do not
   invent a number. Put allergy facts in the menu `notes`: they are the only source for dietary
   answers. `knowledge/README.md` lists every column.

5. **Export the space calendar.** Put it at `data/imports/space_calendar.csv` with the columns
   `date,space_id,status,label,hold_until`. Without it the agent never calls a date free.
   Check with `make doctor`.

6. **Choose how the agent thinks.** `llm.provider` starts as `interactive`: the agent parks
   each prompt in `data/pending/` and you answer it in this session (exit code 3 is a pause, not
   an error). It costs nothing extra. See README section 9 for `claude-code` and `anthropic`.

7. **Connect the mailbox.** Set `systems.email.adapter: imap` in `config/hotel.yaml`, list the
   mailbox(es) under `mailboxes:` in `config/agent.yaml`, and put the app password in `.env`
   (`EMAIL_PASSWORD`, or `<PREFIX>EMAIL_PASSWORD` when `env_prefix` is set). Never print it.
   Run `make doctor`.

8. **Router (optional).** If the hotel also runs `inbox-router-ai`, point `handoff.dir` at the
   shared folder. With `intake.mode: auto` the agent uses the folder while the router is alive and
   reads its own mail otherwise. `python3 tools/handoff.py status` says which and why.

9. **Re-check.**
   ```bash
   make doctor
   make run ARGS="--dry-run"
   ```
   A clean doctor and a dry run that prints sensible lines mean you are ready for
   `workflows/10-proposal.md`. Stay in `mode: shadow`.
