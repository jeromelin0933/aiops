# SPEC-020 M1 local setup

M1 uses no credentials and does not start a Discord SDK client by itself. The
host injects its one approved Discord client adapter, a `DiscordThreadScope`,
Product reads, and a `ChatOpsHandler` into `DiscordChatOpsClient`.

The event adapter supplies the authenticated Bot user ID and the configured
server ID. Use a small worker limit; the queue capacity is explicit and full
capacity causes a safe drop. Failures before an external send release the
message ID so a gateway redelivery can retry. If sending raises after the send
starts, the outcome is unknown and this client suppresses that ID for its
remaining lifetime; M1 cannot reconcile it across restarts. Do not wire a Fake
Handler as a live runtime default.

The M1 local harness uses only synthetic IDs and `DEVELOPMENT_TEST` fixtures.
Live transport remains `NOT_EXECUTED` until the Owner authorizes a dedicated
test Server/Thread and the Bot owner configures the local token outside Git.
