# SPEC-020 M1 isolated harness

From the repository root, run the SPEC-020 isolated suite:

```powershell
python -m pytest -p no:cacheprovider tests/operational_integration -q
```

These tests use synthetic Product Reads, Thread Scope, Handler, HTTP
transports, and action adapters. Their evidence classification is
`DEVELOPMENT_TEST`; they cover the dispatch boundary, SQLite uniqueness and
restart recovery, Jira/Discord REST request semantics, unknown outcomes,
retry caps, projection facts, and data mode gates. The concrete REST adapters
are exercised only through fakes: real accounts, live service calls, Product
018-B, and Final Host E2E are `NOT_EXECUTED` by this harness.

The Host composition owns the one Discord client and adapts its event callback
to `InboundMessage`. It calls `await client.on_message(message)` and maps
`send_thread_message` to the existing thread. During startup, inject the
approved `ChatOpsHandler`, Product Reads, and `DiscordThreadScope`; during
shutdown call `client.close()`. Do not run a second Bot or Delivery Worker.

The dispatch uses only frozen contracts in `src/product_contracts.py`; no
shared DTO or SDK dependency is added. The client worker bound defaults to 4
workers plus 8 pending jobs. Tune only after the PM confirms Host capacity.

Use an isolated working-tree temp path in restricted environments if pytest's
system temp directory is inaccessible, for example:

```powershell
python -m pytest --basetemp=.pytest-m2-local -p no:cacheprovider tests/operational_integration -q
```
