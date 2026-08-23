# Event Registration & Ticketing System

A serverless REST API that replaces a Microsoft Forms + Excel workflow for
event registration. Built with AWS Lambda, API Gateway, DynamoDB, SNS,
CloudWatch and AWS SAM, deployed automatically by GitHub Actions.

## Architecture

```
GitHub -> GitHub Actions -> CloudFormation / SAM
                                    |
Browser -> API Gateway -> Lambda -> DynamoDB (Events, Registrations)
                            |
                            +-----> SNS (confirmation emails)
                            +-----> CloudWatch (logs, metrics, alarms)

                            AWS Budgets (cost guardrail)
```

Registration traffic is spiky — near zero for weeks, then a burst when a
link is shared. Every service here was chosen to match that shape and cost
nothing while idle: Lambda runs only on request, DynamoDB is on-demand
billed, and API Gateway throttles abuse before it becomes a bill.

## API reference

| Method | Path                               | Purpose                           |
|--------|-------------------------------------|------------------------------------|
| POST   | `/events`                           | Create an event                    |
| GET    | `/events`                           | List events with availability      |
| GET    | `/events/{eventId}`                 | One event                          |
| POST   | `/events/{eventId}/registrations`   | Register and receive a ticket      |
| GET    | `/events/{eventId}/registrations`   | List an event's registrations      |
| GET    | `/tickets/{ticketId}`               | Validate a ticket at the gate      |

Status codes: `200` read ok, `201` created, `400` malformed request,
`404` unknown event/ticket, `409` full / closed / duplicate email,
`500` our bug.

## Data model

**Events** — partition key `eventId`
`name`, `date`, `venue`, `capacity`, `registeredCount`, `status`, `createdAt`

**Registrations** — partition key `eventId`, sort key `email`
`fullName`, `ticketId`, `phone`, `checkedIn`, `registeredAt`

GSI `ticketId-index` (partition key `ticketId`) for gate check-in.

Using `email` as the sort key means DynamoDB itself enforces "one
registration per person per event" — no application-level duplicate
checking needed. `registeredCount` is stored on the event row rather than
counted from registration rows, because counting-then-writing is not
atomic and would allow two simultaneous registrations to both see 59 and
both write 60.

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate   # .venv\Scripts\activate on Windows
pip install -r requirements-dev.txt
pytest                        # run tests offline, no AWS needed

sam build
sam deploy --guided           # first deploy only
./scripts/seed.sh <ApiUrl>    # create sample events
./scripts/smoke-test.sh <ApiUrl>   # exercise every endpoint + the race test
```

Then paste the `ApiUrl` output into `frontend/index.html` (the `API_URL`
constant near the top of the script) and open the file in a browser.

## Key design decisions

**Why serverless instead of a server?** Registration traffic is spiky —
near zero most of the time, then a rush when a form link is shared. Lambda
scales to that shape and costs nothing while idle.

**Why DynamoDB and not RDS?** The access patterns are known and simple
(get event, list events, list registrations for an event, look up a
ticket). DynamoDB serves all of them with a key or an index, has no idle
cost, and stays inside the always-free tier at this scale.

**Why one Lambda per endpoint?** Each function gets exactly the IAM
permissions it needs. `list_events` can only read; it physically cannot
write. A single monolithic function would need every permission at once.

**How is overselling prevented?** A conditional `UpdateItem` increments
`registeredCount` only if `registeredCount < capacity`. DynamoDB evaluates
the condition and the increment as one atomic operation, so two
simultaneous requests cannot both claim the last seat. `scripts/smoke-test.sh`
fires ten concurrent registrations at a two-seat event to prove this.

**Reserve-then-compensate instead of a transaction.** Registration writes
to two tables: reserve the seat on Events, then write the row on
Registrations. If the second write fails (duplicate email), the seat is
given back. `TransactWriteItems` would remove even the small "phantom
seat" window this leaves, at roughly double the write cost and a more
verbose API — a trade-off, not an oversight.

**Why OIDC in CI/CD?** The GitHub Actions workflow assumes an IAM role
using a short-lived token. No long-lived AWS access keys are ever stored
in GitHub Secrets.

## Known limitations

- **No authentication.** `POST /events` is open to the world. A Cognito
  User Pool authorizer on the organiser endpoints is the fix.
- **SNS emails the organiser, not the participant.** SNS publish/subscribe
  fans out to every topic subscriber, which in this build is just the
  organiser's address. Amazon SES is the correct tool for per-recipient,
  templated email.
- **No per-client rate limiting.** API Gateway throttles globally
  (20 req/s sustained); usage plans + API keys would scope that per client.
- **CI deploy role permissions are broad** (wildcards on core services) —
  acceptable for a learning project, but a production role would scope to
  specific resource ARNs.
- **The phantom-seat window.** A crash between reserving a seat and
  writing the registration row holds a seat nobody owns. Recoverable and
  harmless — the alternative (`TransactWriteItems`) removes it at extra
  cost and complexity.

## Cost

Everything used here fits inside the AWS Free Tier at workshop scale
(low thousands of requests/month). An AWS Budget alerts at 50%, 80% and
100% of a $5 monthly threshold, plus a zero-spend budget that fires on the
first dollar charged outside the free tier.

## Teardown

```bash
sam delete --stack-name event-ticketing-dev
```
