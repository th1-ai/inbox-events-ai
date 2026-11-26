# fixtures/expected index

The mock model provider finds an answer by the email's `dedup_key`:
`fixtures/expected/<task>/<dedup_key>.json`.

| dedup_key | email in fixtures/inbound | what it shows |
|---|---|---|
| `bec1594de87414ac` | `evt-01-wedding-taken-date.json` | wedding for 120 on a booked Saturday: bad news first, two free dates, flagged |
| `ce435e70d8983cfc` | `evt-02-meeting-two-rooms.json` | two meeting rooms, classroom for 18, day delegate package: clean proposal |
| `d701ae7fa8c47fac` | `evt-03-gala-300.json` | 300-guest gala: no space holds it, over the 250 limit, a person decides |
| `dc5d755862bc5dad` | `evt-04-dinner-question.json` | gluten-free question in the wedding thread: answered from the menu notes |
| `11c4ced3d2324ef4` | `evt-05-out-of-office.json` | auto-reply: dropped by the prefilter before any model call |
| `ac9dd05f4480bd17` | `evt-06-room-booking.json` | a room booking: the gate says it is not an events enquiry |
| `45282c2ffa4b7b7f` | router queue file (e01-0602) | wedding for 120 on Saturday 19 September 2026: Ballroom free, clean proposal |
| `b181f142c7130d84` | router queue file (e02-0602) | two meeting rooms for 15 on 10-11 March 2027 with coffee breaks: clean proposal |
