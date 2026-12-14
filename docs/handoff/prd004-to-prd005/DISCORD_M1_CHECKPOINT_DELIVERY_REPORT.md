# Discord M1 Checkpoint Delivery Report

Status: **Gateway M1 handoff ready; Agent contract tests PASS; live human-message checkpoint remains operator-confirmation pending.** No commit, push, or merge was performed.

## Scope and evidence summary

This delivery isolates the Discord Gateway harness and the SPEC-020 M1 client already present at the base. The harness defaults to a synthetic Incident, Fake Handler, Fake scope, and synthetic Product reads. It does not start Jira, SQLite delivery, synchronization, or Recovery components.

| Check | Result | Evidence class |
|---|---|---|
| Correct Bot token accepted; incorrect token rejected | PASS, as reported by the operator from local terminal | Human manual evidence; token value not recorded |
| Bot User ID, Gateway Intents, configured Server / Forum Channel / Thread IDs, Thread permissions | PASS, as reported by the operator | Human manual evidence; values below; no token recorded |
| SPEC-020 Client guard and fake transport route | PASS, 11 tests | Agent test: `python -m pytest tests/operational_integration/test_discord_chatops.py -q -p no:cacheprovider --basetemp=.pytest-discord-m1-agent-20261214` -> `11 passed in 0.23s` |
| Python / discord.py | Python 3.14.4 / discord.py 2.7.1 | Agent observed in this environment |
| `--composition module:factory` load/injection seam | PASS | Agent CLI help plus in-memory factory probe returned required `handler`, `scope`, and `product_reads` keys |
| Real human mention in configured Thread, Fake Handler receipt, same-Thread live reply | NOT VERIFIED in this Agent session | Needs a live Gateway and human account; operator has not reported this result in the current request |
| Live non-mention and wrong-Thread suppression | NOT VERIFIED in this Agent session | The client and harness contain guards; the 11 tests cover non-mention and configured scope behavior with test doubles |
| Normal live Gateway shutdown | NOT VERIFIED in this Agent session | Ctrl+C shutdown is implemented; no live session was run here |
| Jira / SQLite Delivery / Recovery independence | PASS by composition boundary | Default harness wires only synthetic reads/scope/handler; no M2 worker or store is imported or started |

The operator's manually confirmed login and configuration checks are accepted as evidence and were not repeated. The current Agent shell has no `DISCORD_BOT_TOKEN`, so it could not start or keep a Gateway session running. No secret loading investigation was performed, and no credential value is present in source, Git changes, or this report.

## Runtime configuration

- Python: **3.14.4**
- discord.py: **2.7.1**, isolated test dependency pinned in `requirements-discord-test.txt`
- Gateway Intents configured by the harness: `guilds=True`, `guild_messages=True`, `message_content=True` (the operator reports the configured/accepted intents were manually confirmed)
- Bot User ID: `1580993167094845492`
- Server ID: `1580992001128669188`
- Forum Channel ID: `1581313581327065099`
- Test Thread ID: `1581313721517744152`
- Synthetic test Incident: `DISCORD-TRANSPORT-TEST`

IDs are the operator-provided configured values and the operator reports that they were manually confirmed. This report does not claim Agent-side live verification.

## Start and stop

Run these commands in the already configured local PowerShell session that has the Bot token available in its process environment. The harness reads `DISCORD_BOT_TOKEN` from that process without printing it:

```powershell
python -m pip install -r requirements-discord-test.txt
python scripts/discord_chatops_test_bot.py --config configs/operational_integration/discord_test_bot.toml
```

Stop normally with **Ctrl+C** in that same terminal. The harness prints `Discord transport test stopped.` on normal keyboard interruption. No token belongs in command arguments, tracked files, or reports.

## Handler injection contract

The test harness accepts `--composition package.module:factory`. It imports the factory and calls `factory(config)`, where `config` is a new mapping containing string values for `server_id`, `channel_id`, `thread_id`, `bot_user_id`, and `test_incident_id`. The factory returns a mapping with these required keys:

- `handler`: synchronous `ChatOpsHandler.answer(request) -> Result[ChatOpsReply]`
- `scope`: `DiscordThreadScope.resolve_thread_incident(server_id, thread_id) -> Result[str]`
- `product_reads`: `read_incident(incident_id) -> Result[IncidentDetail]`

`ChatOpsRequest` contains `request_id` (Discord message ID), `incident_id`, `thread` (`server_id`, `thread_id`, `locked`, `archived`), and the mention-stripped non-empty `question`. A successful `ChatOpsReply` must match the request ID, resolved Incident ID, and Thread ID, and contain a non-empty `answer` and `citations` list. The M1 client performs bounded synchronous Handler/Product calls in a worker pool and rechecks scope, Thread state, and lifecycle before sending. Use a contract-conforming test substitute when the formal Handler package/factory is unavailable; the default Fake Handler is transport-only and is not SPEC-021 implementation.

Example invocation after the approved factory is available:

```powershell
python scripts/discord_chatops_test_bot.py --config configs/operational_integration/discord_test_bot.toml --composition package.module:factory
```

Required for this seam: Python 3.14.4, the repository's `src` modules (including `product_contracts.py` and `operational_integration.discord_chatops`), and `discord.py==2.7.1` for the Gateway. Jira, SQLite Delivery, and Recovery are not required. No formal ChatOpsHandler package or factory is present in the current worktree, so formal-handler live injection remains unverified.

## Independent delivery boundary and Git state

- SPEC-020 approved baseline SHA: `75ec4175d306e4786172eac2397dd71ba9967bf9`
- Current HEAD / checkpoint base SHA: `998a35ab4a6e75c1c4163b3d03f69751160e4f0e`
- Current HEAD commit: `feat(spec-020): add Discord ChatOps M1 handoff`
- Independently deliverable without M2 changes: **Yes**, by selecting only the following checkpoint additions and the already committed M1 source at current HEAD:
  - `scripts/discord_chatops_test_bot.py`
  - `configs/operational_integration/discord_test_bot.toml`
  - `requirements-discord-test.txt`
  - `docs/handoff/prd004-to-prd005/DISCORD_M1_CHECKPOINT_DELIVERY_REPORT.md`
- `src/operational_integration/discord_chatops.py` and `tests/operational_integration/test_discord_chatops.py` are dirty in the shared worktree with M2 durable-dispatch changes. Do not include their current worktree diffs in this checkpoint. The M1 Client and its committed baseline tests are already present at HEAD; the separate test run above exercised the shared worktree, including one M2 dispatcher test, and all 11 passed.
- Numerous M2 files and other pre-existing local changes are outside this delivery list. No staging was done. Independent file selection is feasible; no clean split commit was created because Git delivery was not requested.

## Remaining limits and Nightfall handoff notes

1. Keep the Bot process in the operator's already working local launch session and have a human account mention it in the configured Thread. Record whether the Fake Handler received the question and whether its reply appeared in that same Thread; also verify a non-mention and a message in another Thread produce no reply, then stop with Ctrl+C.
2. For injection, Nightfall should provide the approved `ChatOpsHandler` factory and satisfy the exact `product_contracts.py` protocols above. The Gateway does not implement SPEC-021 behavior.
3. This checkpoint proves neither formal Handler semantics nor Jira mapping, durable SQLite delivery, timeout reconciliation, restart recovery, or Final Host E2E. Those remain later M2 / integration checkpoints.
4. The harness is narrowly configured to one Server, Forum Channel, and Thread. Keep the token only in the approved local process environment and do not place it in source, Git, or delivery artifacts.




## 2026-12-14 follow-up: operator Gateway log and isolated delivery validation

The operator supplied a live terminal excerpt showing successful Gateway connection and `on_ready` checks: Bot `AIOPS Bot#2442` / `1580993167094845492`; configured intents `guilds=True`, `guild_messages=True`, `message_content=True`; Server `1580992001128669188`; Forum Channel `1581313581327065099`; Thread `1581313721517744152`; and `view_channel`, `read_message_history`, `send_messages_in_threads` all `True`. The IDs matched and the Thread was unlocked/unarchived. This is operator-provided live evidence.

The supplied excerpt ends after `CHECK PASS`; it does not show a human mention, a Fake Handler reply, a non-mention comparison, or normal stop. Therefore mark these as **LIVE VALIDATION PENDING**. In particular, the supplied log does establish that the Gateway was running at the end of the excerpt, but contains no later shutdown record.

The earlier `11 passed` run was against the shared worktree, whose Client and test file include M2 durable-dispatch changes; it is not the isolated proposed delivery snapshot. A non-destructive isolated audit was then created at `.m1-independent-audit-20261214/`: HEAD's `src/product_contracts.py` and `src/operational_integration/discord_chatops.py` were materialized from SHA `998a35ab4a6e75c1c4163b3d03f69751160e4f0e`, and the four proposed M1 files were copied in. Against that exact snapshot, a focused in-memory probe passed: valid mention dispatched and returned the fake reply through the HEAD Client; unmentioned and wrong-Thread messages were suppressed; the `module:factory` composition seam loaded and returned all three required dependencies. The probe confirmed Python imported the Client from the isolated snapshot path. Harness `--help` also passed. This is a minimal Agent contract check, not live Discord verification and not a rerun of the 11-test suite.
