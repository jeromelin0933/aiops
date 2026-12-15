# SPEC-020 Implementation Delivery Report

**Status:** M2 implementation delivered; offline verification PASS. Live
provider validation and Final Host E2E remain pending for PM integration.

## Repository and delivery state

- Development clone: `C:\VSC\aiops-m1-delivery`
- Branch: `feature/spec-020-jira-discord-integration`
- Base for M2 work: M1 delivery commit
  `e773adcc19a4b1c60b76d6466469cd73167289ae`
- M2 was based on the M1 commit above and delivered on this feature branch.

## Implemented

- Durable adapter-owned SQLite mappings and delivery obligations, including
  unique Jira/Discord mappings, stable delivery identity, persisted attempt
  limits, status monotonicity checkpoints, and startup conversion of in-flight
  work to `OUTCOME_UNKNOWN`.
- Delivery coordination that reconciles unknown outcomes before replay,
  distinguishes confirmed absence from ambiguous or unavailable results, and
  keeps `read_delivery` side-effect free.
- Jira REST v3 projection operations for issue creation, field/status updates,
  assignee mapping, and reconciliation. Jira actions do not mutate Product
  lifecycle state.
- Discord REST v10 operations for Created notification, Thread creation and
  updates, RCA progress/failure projection, closing summary, lock/archive, and
  reconciliation. Mapped Thread actions share the ChatOps send sequencer.
- ProductService polling and projection planning for active and historical
  Incidents, with authoritative status/RCA reads, stale/regressive observation
  rejection, mode gates, dependencies between notification/Thread/closing
  actions, and a three-attempt automatic delivery cap.
- SQLite-backed `ExternalDelivery` and Discord Thread scope adapters.
- Durable ChatOps reply dispatch keyed by Discord message ID and guarded again
  against current Thread identity/state and Product lifecycle immediately
  before delivery.
- `compose_operational_host(...)` as the Host wiring entry point. It composes
  the local config, adapter store, provider operations, adapters, Worker,
  `ExternalDelivery`, shared sequencer, ChatOps client, and durable reply
  dispatcher around an already-owned ProductService, approved Handler, and
  single Gateway transport. It does not create a second Bot or send a provider
  request during construction.
- Discord Thread creation validates and persists the returned Thread ID, which
  is distinct from the starter message ID. Restart reconciliation reads the
  starter message and confirms its attached Thread without conflating IDs.
- Host config validation requires a durable local adapter DB path, confirmed
  data mode, complete non-secret settings, local secret environment variables,
  and matching single-mode dispatch opt-in. Dispatch remains disabled by
  default; a Product health mode mismatch stops before Incident discovery.
- Local config templates contain placeholders only. The read-only inspection
  command does not trigger reconciliation or retries.

The concrete ProductService and formal ChatOpsHandler are injected by the
existing Product/021 Host owners; this repository contains their protocols but
no concrete runtime factory for either. The composition seam and exact
injection requirements are documented in
[`configs/operational_integration/README.md`](../../../configs/operational_integration/README.md).

## Offline PASS

Environment: Python 3.14.4; fake Product/provider operations; no Jira or Discord
network requests. Command:

```powershell
python -B -m pytest -p no:cacheprovider --basetemp="$env:TEMP\aiops-spec020-postcommit-cdeb7de" tests/operational_integration tests/test_product_contracts.py -q
```

Post-commit result: **68 passed, 24 subtests passed in 1.89s**.

The suite covers SQLite uniqueness and restart recovery, retry/reconciliation
boundaries, Jira/Discord REST request semantics via fake transports, projection
ordering and mode gates, Thread lifecycle guards, durable Reply deduplication,
placeholder/secret handling, and Host composition without external calls.
`git diff --check`, AST parsing of 24 operational integration source/test
files, and credential-pattern checks on the Host example configs also passed.

| SPEC-020 area | Offline result | Live / host evidence |
|---|---|---|
| 020-A · mapping, duplicate, timeout, restart | PASS in isolated SQLite/fake-adapter tests | Real Jira/Thread mapping and restart reconciliation pending |
| 020-B · Jira/Discord projection, RCA freshness and failure updates | PASS for fixture projections and fake operations | Jira workflow IDs, assignee/status, RCA references, Discord messages, and Host deep link pending |
| 020-C · close summary, lock/archive order | PASS for fake provider operations and recovery cases | Real CLOSED Incident and Discord Thread close pending |
| 020-D · incident-scoped ChatOps reply and duplicate request | PASS for test doubles, lifecycle guards, and durable deduplication | Human mention/reply and formal Handler integration pending |
| 020-E · operational Host assembly | PASS for composition with fake Product/Handler/transport; startup makes no provider request | Owner's concrete ProductService/Handler startup and full product workflow pending |

## Live Validation Pending

- Jira owner must confirm the authorized Project, account ID mapping, issue type,
  status and transition IDs, permissions, and permitted authentication method.
- Host owner must provide local `JIRA_SERVICE_ID`, `JIRA_API_TOKEN`, and
  `DISCORD_BOT_TOKEN` through approved secret handling; no credentials were
  loaded or printed in this implementation session.
- Discord owner must confirm Bot application intents and permissions for the
  selected Server/channel, including message history, send, Thread creation,
  and lock/archive.
- Perform controlled provider checks only after the Host owner authorizes the
  configured `DEVELOPMENT_TEST` destination or PM authorizes `LIVE_PRODUCT`
  dispatch. Neither mode was enabled or exercised here.
- Complete the M1 human mention/same-Thread reply check and then inject the
  approved formal ChatOpsHandler through the composition boundary. The M1
  Gateway-ready log is operator-provided evidence; it is not a completed
  message round trip.

## Final Host E2E Pending

The repository has no concrete runtime constructor for `ProductService` or
approved formal `ChatOpsHandler` factory. PM supplies those existing Product
and ChatOps instances and the configured Host values. The Dashboard route is
settled as `/incidents/{encoded_incident_id}`; PM supplies its Base URL. Final
acceptance still requires one controlled flow through Product, Jira, Discord,
and persistent adapter records, including close and restart/reconciliation
evidence. No real external operation or Final Host E2E was performed here.

## Formal Gateway and Host wiring

`compose_operational_host(...)` does not create, start, or own a Discord Bot.
The formal Host creates exactly one Gateway client using the Host's selected
SDK, creates its `DiscordTransport` adapter, and supplies that transport with
the existing ProductService and approved ChatOpsHandler to the composition
function from the running asyncio event loop. The SDK event callback converts
each inbound event into `InboundMessage` (message/server/thread/author IDs,
content, mention IDs, bot flag, locked and archived state) and calls
`await host.chatops.on_message(inbound_message)`. The transport implements
`read_thread_context(server_id, thread_id)` and
`send_thread_message(server_id, thread_id, content)`.

The `scripts/discord_chatops_test_bot.py` M1 harness is not the formal Host
Gateway: it is intentionally restricted to one configured test Thread and
synthetic/test composition. Reuse its SDK event translation as a reference,
not its fixed Thread filter or test runtime. The M2 package has no production
Gateway SDK dependency. `discord.py==2.7.1` appears only in
`requirements-discord-test.txt` for the optional harness. PM's formal Host
owner chooses and installs the existing Gateway SDK adapter and its SDK
dependency; no second Gateway or Bot should be introduced.

Thread delivery is dynamic. For each discovered Incident, the Worker creates
and durably records a Created notification, creates a Thread from that
notification, and stores the returned Thread ID in the adapter mapping. The
Gateway forwards events from any Thread; `host.scope` resolves the
`(server_id, thread_id)` pair to an Incident. The harness's fixed test Thread
restriction does not apply to this formal adapter path.

Startup order: start the single Host-owned Gateway; in its running event loop
compose the operational Host and open the adapter Store; start one Worker with
`serve_worker(stop_event)`. Shutdown order: stop accepting new Gateway events
and drain in-flight callbacks; signal and await the Worker; close the Gateway;
then call `await host.aclose()` to close the ChatOps executor and SQLite Store.
The outer Host owns Gateway lifecycle; `OperationalHost.aclose()` owns ChatOps
and Store cleanup.

## Reviewer result

An independent read-only review found and blocked one AC issue: Thread creation
and reconciliation compared the starter message ID with the distinct Discord
Thread ID. The implementation and regression fixtures were corrected to use
separate IDs. The focused offline Discord REST suite passed (6 passed). The
Reviewer rechecked the correction and confirmed no other blocker in the
requested delivery, scope, lifecycle, Host, credential, or file-scope checks.
