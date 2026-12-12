# SPEC-020 M1 isolated harness

From the repository root, run:

```powershell
python -m pytest tests/operational_integration/test_discord_chatops.py -q
```

These tests use synthetic Product Reads, Thread Scope, Handler, and transport
objects. Their evidence classification is `DEVELOPMENT_TEST`; they establish
the dispatch boundary and guard behavior only. Discord SDK transport, a real
Bot, Product 018-B, and Final Host E2E are `NOT_EXECUTED` by this harness.

The Host composition owns the one Discord client and adapts its event callback
to `InboundMessage`. It calls `await client.on_message(message)` and maps
`send_thread_message` to the existing thread. During startup, inject the
approved `ChatOpsHandler`, Product Reads, and `DiscordThreadScope`; during
shutdown call `client.close()`. Do not run a second Bot or Delivery Worker.

The M1 dispatch requires only the existing frozen contracts in
`src/product_contracts.py`; no shared DTO or SDK dependency is added. The
client worker bound defaults to 4 workers plus 8 pending jobs. Tune only after
the PM confirms Host capacity.
