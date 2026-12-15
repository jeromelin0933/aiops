# SPEC-020 M2 Host configuration


## PRD-005 single Runtime on the Knowledge Host

Use the PM-approved candidate checkout and the existing Knowledge Host Python
and continuous Runtime YAML. Keep the approved Native SQLite stores and
Active ChromaDB in place. If needed, install only the approved Gateway pin in
the existing environment after PM approves installation:

```powershell
& $RuntimePython -m pip install 'discord.py==2.7.1'
& $RuntimePython -m pip show discord.py google-genai chromadb
```

Copy the example TOML to an untracked local path. Use an absolute, dedicated,
persistent adapter SQLite path outside the Knowledge index and separate from
all Native and Candidate stores. Retain the same adapter database across
restarts. Point Jira settings at the approved Cloud site, Project key and
Issue Type ID, then enter the verified status and transition IDs for To Do,
In Progress, Waiting for Review and Done. Map each of the four profile IDs
to its Jira accountId. Set JIRA_SERVICE_ID and JIRA_API_TOKEN only in the local
process environment.

Configure the approved Discord Server, regular guild text channel and Bot
ID. The bot needs guild and guild-message events, Message Content Intent,
channel/history access, send, create public threads, thread send and manage
threads. The channel receives the durable Created notification, which starts
each Incident's thread. Set DISCORD_BOT_TOKEN locally. Use one Bot process
with exclusive ownership of the configured adapter database.

The formal CLI configures Product as LIVE_PRODUCT. Leave both dispatch flags
false for local inspection. Set allow_live_dispatch=true only after PM
authorizes the identified destinations and real side effects. Development
validation uses DEVELOPMENT_TEST on the Native builder with an isolated
destination and its separate authorization. Recorded data uses the existing
read-only presentation path. The Operational composer requires Jira/Discord
local settings before opening its ledger. A failure leaves Product and RCA
running and mapping reads unavailable.

ChatOps uses its own Project, local CHATOPS_GEMINI_API_KEY and
CHATOPS_GEMINI_MODEL=gemini-3.5-flash-lite. Keep remaining_generation_attempts
at 0 until PM approves the amount. Then enter the approved Project and
remaining authorized generation attempts in [chatops]. Each reserved
SDK invocation attempt counts even if its result times out, so carry
forward only the remaining authorization using the logged attempt count.
Local readiness does not verify remote access, billing or remaining quota.
With no ready Provider, the Runtime suppresses questions and preserves
authorized Jira/Discord operational sync.

Run only after the corresponding Host authorization. Use the approved Runtime
YAML and Operational TOML absolute paths:

```powershell
& $RuntimePython scripts/run_correlation_runtime.py --config $RuntimeYaml --product-port 8765 --operational-config $OperationalToml
```

The Product listener is loopback. Confirm the port, configured Dashboard base
URL and /incidents/{incident_id} route. The projector percent-encodes the ID.
Check Product readiness and the Operational/Gateway status separately.
Operational startup failure or lost Gateway readiness leaves the Product
available and suppresses new external work. Gateway reconnect is disabled
for the demo. If disconnected, stop the Runtime cleanly, verify destination
and network, then restart only with the existing authorization and remaining
budget. Stop using Ctrl+C in the owning terminal and wait for the process to
exit. Keep the ledger and reconcile unknown deliveries before replay.

If live service is unavailable, use the existing recorded presentation or
approved recording with its data mode and capture date visible. Preserve
closed Incidents and the existing knowledge index.


`final_host.example.toml` is a placeholder template, not a ready-to-run Host
configuration. Keep the real local copy, credentials, and adapter database out
of Git. Provider code accepts explicit in-memory transports; it does not read
environment variables or credentials during import or construction.
`final_host.env.example` lists the SPEC D6 field names with placeholders only.
It must never be populated with credentials in the repository.

The concrete Jira v3 operations are `JiraRestOperations` and the concrete
Discord v10 operations are `DiscordRestOperations`. They use the standard
library `UrllibJsonTransport`; no SDK or package install is required. The
Host composition builds transports from its local environment, for example
by passing `JIRA_SERVICE_ID` / `JIRA_API_TOKEN` to
`UrllibJsonTransport.jira_cloud(...)` and `DISCORD_BOT_TOKEN` to
`UrllibJsonTransport.discord_bot(...)`. Do not print those values. Construction
does not call either service. The Discord REST transport does not start a
Gateway client; use it with the single Host-owned Bot identity and M1 Gateway
client, not another Bot process.

The Host composition connects provider operations to the existing
ProductService, approved ChatOpsHandler, and the Host's single Gateway-owned
transport. It builds the service operation objects, adapter-owned SQLite
store, durable Reply dispatcher, and offline-safe projection worker; it does
not create a second Bot or make an HTTP request during composition:

```python
import asyncio
from operational_integration.host import compose_operational_host

host = compose_operational_host(
    config_path="configs/operational_integration/final_host.local.toml",
    product=existing_product_service,
    handler=approved_chatops_handler,
    gateway_transport=existing_gateway_transport,
)
stop = asyncio.Event()
worker_task = asyncio.create_task(host.serve_worker(stop))

# In the existing Gateway event callback, forward the translated message:
await host.chatops.on_message(inbound_message)

# On Host shutdown: stop polling first, then close adapter resources.
stop.set()
await worker_task
await host.aclose()
```

The Gateway owner remains responsible for creating and starting its one Bot,
translating SDK events to `InboundMessage`, and supplying a `DiscordTransport`
that reads the configured Thread context. The Host supplies the already
authoritative ProductService and approved Handler; this package does not
construct substitutes for either. `host.scope` resolves mapped Thread
identity from the adapter store, and `host.external_delivery` implements the
SPEC-018 read/reconcile port without Product Detail recursion.

The local TOML mode must match `ProductService.health().data_mode`; a mismatch
stops polling before Incident discovery. External dispatch is disabled by
default. Enable at most one explicit mode flag, and only for its matching mode:
`allow_development_dispatch` for an isolated `DEVELOPMENT_TEST` destination,
or `allow_live_dispatch` for a separately authorized `LIVE_PRODUCT` Host.
`RECORDED_OFFLINE` never polls or dispatches. Use the placeholder template only
as a starting point; validate Project workflow IDs, Jira account IDs, local
secret environment variables, and Bot permissions before operational use. The
Dashboard deep link contract is
`{DASHBOARD_BASE_URL}/incidents/{encoded_incident_id}`; PM configures the Host
Base URL.

Construct exactly one `OperationalSyncWorker` for the Adapter DB per Host
process. Construction performs the one-time restart sweep that changes
persisted `IN_FLIGHT` rows to `OUTCOME_UNKNOWN`; the next authorized worker
pass reconciles before any replay. Do not run parallel workers against the
same Adapter DB.

For Atlassian Jira Cloud REST v3 Basic auth, `service_id` is the service
account's Atlassian account email and `JIRA_API_TOKEN` is its API token. This
assumption applies only to Jira Cloud ad-hoc REST access; confirm the account
type and permitted auth method with the Jira owner before live setup. The Jira
REST docs require project browse/create/edit/assign/transition permissions as
applicable. Verify the actual project issue type, status IDs, and transition
IDs; placeholders here are deliberately not guessed.

The Dashboard detail path is `/incidents/{encoded_incident_id}`. The four
profile entries use Jira `accountId` values; do not
substitute display names or email addresses unless the configured Jira API
specifically verifies those values. A missing Domain assignee remains
unassigned; do not invent an account mapping. If one service account cannot
represent all four assignees, stop that acceptance claim for PM's P5-F06
decision.

Discord permissions must be confirmed on the selected Server/channel. The Bot
needs access to the channel and message history, permission to send messages
and messages in threads, create public threads, and manage/archive threads.
The Bot owner must also confirm the currently required Gateway intents/data
access for human mention content. This code and template do not prove those
permissions are enabled.

The first Discord side effect is a durable Created notification in the
configured text channel; a separate obligation starts its public Thread from
that message. Later thread messages use a stable nonce with Discord's recent
duplicate enforcement. A bounded history miss remains `OUTCOME_UNKNOWN`; it
never authorizes a blind resend. A Jira create marker search that returns no
issue also remains unknown during reconciliation because Jira search may lag;
repair requires a positive unique match or human evidence.

Run provider operation tests without network access:

```powershell
python -m pytest -p no:cacheprovider tests/operational_integration/test_jira_rest.py tests/operational_integration/test_discord_rest.py tests/operational_integration/test_http_transport.py -q
```

Use an isolated `DEVELOPMENT_TEST` destination for test adapters. The worker
also requires an explicit `allow_development_dispatch=True` composition for
that mode; it defaults to creating durable obligations without calling the
provider. `LIVE_PRODUCT` has an independent opt-in and remains disabled by
default. `RECORDED_OFFLINE` and unknown modes never dispatch. A production Host
copy must provide a durable local `adapter_db_path`; never point it at
Domain/Product databases.

References checked for this template:

- [Atlassian Jira Cloud REST API v3](https://developer.atlassian.com/cloud/jira/platform/rest/v3/)
- [Atlassian Basic auth for REST APIs](https://developer.atlassian.com/cloud/jira/platform/basic-auth-for-rest-apis/)
- [Discord Thread permissions](https://support.discord.com/hc/en-us/articles/4404809613847-Threads-Moderation-FAQ)
- [Discord rate limit retry guidance](https://support-dev.discord.com/hc/en-us/articles/6223003921559-My-Bot-is-Being-Rate-Limited)

## M1 Discord client handoff

The M1 client itself uses no credentials and does not start a Discord SDK
client. The Host injects its single approved Discord gateway adapter, the
`DiscordThreadScope`, Product reads, and `ChatOpsHandler` into
`DiscordChatOpsClient`. Its event callback supplies the authenticated Bot user
ID and configured Server ID; shutdown calls `client.close()`.

Use the Host's same `ThreadSendSequencer` for ChatOps replies, RCA updates,
closing summaries, thread lock, and archive. A Fake Handler is only for
`DEVELOPMENT_TEST`; never make it the live runtime default. M1's isolated
harness uses synthetic IDs. Discord live transport remains `NOT_EXECUTED`
for the existing M1 harness; the separately scoped test harness below uses the
test destination supplied by the Owner. No live request has been made.

The read-only Adapter Store check is available from the repository root:

```powershell
python -m operational_integration.inspect_store --db <adapter-db-path> --incident-id <incident-id> --target JIRA --delivery-id <delivery-id>
```

Omit `--delivery-id` to show the latest committed delivery state. This command
opens SQLite in read-only mode, omits delivery payloads, and never invokes
reconciliation or retry.

## Dedicated Discord transport test Bot

`discord_test_bot.toml` contains the test Server, channel, Thread, and Bot user
IDs supplied for this test. The harness only accepts a human mention in that
exact Thread. It uses the shared SPEC-020 dispatch guard with a synthetic
Incident and Fake Handler; its reply confirms transport and basic scope/lifecycle
guarding only. It does not connect the real Product Service or SPEC-021 Handler.

The harness and the formal Gateway use the same `discord.py==2.7.1` pin.
The harness runs separately only in an isolated test destination. Enable the Bot
application's Message Content Intent, and configure
`DISCORD_BOT_TOKEN` in the local process environment through the Host's approved
secret handling. Never put the token in TOML, a command line, or Git.

Stop any other process using this Bot before starting the test harness. From
the repository root, run:

```powershell
python scripts/discord_chatops_test_bot.py
```

Then, from a human account, mention the configured Bot in the configured test
Thread. The harness ignores all other destinations and does not issue replies
for closed, locked, archived, unmapped, or otherwise unconfirmed Threads. Stop
with Ctrl+C. Running this command connects to Discord and sends a test reply;
the implementation work itself does not start the Bot or call Discord.
