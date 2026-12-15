"""Run a narrowly scoped Discord transport test for the SPEC-020 ChatOps client.

This is a test harness, not the production Host composition: it uses synthetic
Product reads and a Fake Handler, and only accepts messages in the configured
test Thread. It requires the optional discord.py package at runtime.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import logging
import os
import sys
import tomllib
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
LOGGER = logging.getLogger("discord_chatops_test_bot")
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

try:
    import discord
except ImportError as exc:  # pragma: no cover - depends on optional local SDK
    raise SystemExit(
        "Missing optional dependency 'discord.py'. Install it in the active "
        "Python environment with: python -m pip install discord.py"
    ) from exc

from product_contracts import ChatOpsReply, Found
from operational_integration.discord_chatops import (
    ClientSettings,
    DiscordChatOpsClient,
    InboundMessage,
    ThreadSendSequencer,
)


def _load_config(path: Path) -> dict[str, str]:
    with path.open("rb") as stream:
        config = tomllib.load(stream)
    required = (
        "server_id",
        "channel_id",
        "thread_id",
        "bot_user_id",
        "test_incident_id",
    )
    for key in required:
        value = config.get(key)
        if key == "test_incident_id":
            if isinstance(value, str) and value.strip():
                continue
            raise ValueError("test_incident_id must be a non-empty string")
        # TOML accepts bare integers as well as quoted strings. Normalize both
        # forms to strings because discord.py and the rest of this harness use
        # IDs as decimal text. bool is an int subclass, so reject it explicitly.
        if isinstance(value, int) and not isinstance(value, bool):
            value = str(value)
        if not isinstance(value, str) or not value.isdecimal():
            raise ValueError(f"{key} must contain a decimal Discord ID")
        config[key] = value
    return {key: config[key] for key in required}


def _load_composition(spec: str, config: dict[str, str]):
    """Load an optional Host composition factory without importing M2 wiring."""
    module_name, separator, attribute = spec.partition(":")
    if not separator or not module_name or not attribute:
        raise ValueError("--composition must use the form module:factory")
    factory = getattr(importlib.import_module(module_name), attribute)
    composition = factory(dict(config))
    if not isinstance(composition, dict) or not {
        "handler", "scope", "product_reads"
    }.issubset(composition):
        raise ValueError(
            "composition factory must return handler, scope, and product_reads"
        )
    return composition


class _TestScope:
    def __init__(self, *, server_id: str, thread_id: str, incident_id: str) -> None:
        self.server_id = server_id
        self.thread_id = thread_id
        self.incident_id = incident_id

    def resolve_thread_incident(self, server_id: str, thread_id: str):
        if server_id != self.server_id or thread_id != self.thread_id:
            from product_contracts import Failure, FailureStatus

            return Failure(
                FailureStatus.NOT_FOUND,
                {
                    "source": "DISCORD_TEST_HARNESS",
                    "code": "TEST_THREAD_NOT_CONFIGURED",
                    "retry_disposition": None,
                    "message": "Only the configured test Thread is accepted",
                    "field_path": None,
                },
            )
        return Found(self.incident_id)


class _TestProductReads:
    def __init__(self, incident_id: str) -> None:
        self.incident_id = incident_id

    def read_incident(self, incident_id: str):
        if incident_id != self.incident_id:
            from product_contracts import Failure, FailureStatus

            return Failure(
                FailureStatus.NOT_FOUND,
                {
                    "source": "DISCORD_TEST_HARNESS",
                    "code": "TEST_INCIDENT_NOT_CONFIGURED",
                    "retry_disposition": None,
                    "message": "Only the synthetic test Incident is available",
                    "field_path": None,
                },
            )
        # The transport client only needs identity and lifecycle for this
        # harness. This is not a real ProductService Incident projection.
        return Found({"incident_id": incident_id, "status": "IN_PROGRESS"})


class _TestHandler:
    def __init__(self, *, incident_id: str, thread_id: str) -> None:
        self.incident_id = incident_id
        self.thread_id = thread_id

    def answer(self, request: dict[str, Any]):
        reply: ChatOpsReply = {
            "request_id": request["request_id"],
            "incident_id": self.incident_id,
            "thread_id": self.thread_id,
            "answer": "Discord 測試 Bot 已收到合法 mention，並通過測試 Thread 的基本 guard。這是傳輸測試回覆，尚未接上正式 ChatOps Handler。",
            "citations": [],
        }
        return Found(reply)


class _DiscordTransport:
    def __init__(self, client: "_GatewayClient", *, server_id: str, thread_id: str) -> None:
        self.client = client
        self.server_id = server_id
        self.thread_id = thread_id

    async def _thread(self, server_id: str, thread_id: str):
        if server_id != self.server_id or thread_id != self.thread_id:
            raise ValueError("Discord operation is outside the configured test destination")
        channel = self.client.get_channel(int(thread_id))
        if channel is None:
            channel = await self.client.fetch_channel(int(thread_id))
        if not isinstance(channel, discord.Thread):
            raise ValueError("Configured destination is not a Discord Thread")
        if channel.guild.id != int(self.server_id):
            raise ValueError("Configured Thread does not belong to the configured Server")
        return channel

    async def read_thread_context(self, server_id: str, thread_id: str):
        from product_contracts import Failure, FailureStatus

        try:
            thread = await self._thread(server_id, thread_id)
        except Exception as exc:
            return Failure(
                FailureStatus.UNAVAILABLE,
                {
                    "source": "DISCORD_TEST_HARNESS",
                    "code": "TEST_THREAD_READ_FAILED",
                    "retry_disposition": None,
                    "message": type(exc).__name__,
                    "field_path": None,
                },
            )
        return Found(
            {
                "server_id": str(thread.guild.id),
                "thread_id": str(thread.id),
                "locked": bool(thread.locked),
                "archived": bool(thread.archived),
            }
        )

    async def send_thread_message(self, server_id: str, thread_id: str, content: str) -> None:
        thread = await self._thread(server_id, thread_id)
        await thread.send(content, allowed_mentions=discord.AllowedMentions.none())


class _GatewayClient(discord.Client):
    def __init__(self, config: dict[str, str], composition: dict[str, Any] | None) -> None:
        intents = discord.Intents.none()
        intents.guilds = True
        intents.guild_messages = True
        intents.message_content = True
        super().__init__(intents=intents)
        self.config = config
        self.composition = composition
        self.dispatcher: DiscordChatOpsClient | None = None

    async def setup_hook(self) -> None:
        transport = _DiscordTransport(
            self,
            server_id=self.config["server_id"],
            thread_id=self.config["thread_id"],
        )
        composition = self.composition or {
            "handler": _TestHandler(
                incident_id=self.config["test_incident_id"],
                thread_id=self.config["thread_id"],
            ),
            "scope": _TestScope(
                server_id=self.config["server_id"],
                thread_id=self.config["thread_id"],
                incident_id=self.config["test_incident_id"],
            ),
            "product_reads": _TestProductReads(self.config["test_incident_id"]),
        }
        self.dispatcher = DiscordChatOpsClient(
            settings=ClientSettings(
                server_id=self.config["server_id"],
                bot_user_id=self.config["bot_user_id"],
                max_workers=2,
                max_pending=2,
            ),
            scope=composition["scope"],
            product_reads=composition["product_reads"],
            handler=composition["handler"],
            transport=transport,
            sequencer=ThreadSendSequencer(),
        )

    async def on_ready(self) -> None:
        user = self.user
        if user is None:
            print("Discord login identity unavailable")
            await self.close()
            return
        actual_id = str(user.id)
        print(f"Discord login: username={user} user_id={actual_id}")
        print(
            "Gateway intents: "
            f"guilds={self.intents.guilds} "
            f"guild_messages={self.intents.guild_messages} "
            f"message_content={self.intents.message_content}"
        )
        expected_id = self.config["bot_user_id"]
        if actual_id != expected_id:
            print(f"CHECK FAILED: configured bot_user_id does not match {actual_id}")
            await self.close()
            return
        try:
            guild = self.get_guild(int(self.config["server_id"]))

            if guild is None:
                guild = await self.fetch_guild(int(self.config["server_id"]))
            thread = self.get_channel(int(self.config["thread_id"]))
            if thread is None:
                thread = await self.fetch_channel(int(self.config["thread_id"]))
            if not isinstance(thread, discord.Thread):
                raise ValueError("configured destination is not a Thread")

            print("\n========== THREAD ID DEBUG ==========")
            print(f"Config Server ID : {self.config['server_id']}")
            print(f"Actual Server ID : {guild.id}")
            print(f"Thread Server ID : {thread.guild.id}")

            print(f"Config Channel ID: {self.config['channel_id']}")
            print(f"Actual Parent ID : {thread.parent_id}")

            print(f"Config Thread ID : {self.config['thread_id']}")
            print(f"Actual Thread ID : {thread.id}")

            print(f"Server Match     : {thread.guild.id == guild.id}")
            print(f"Parent Match     : {thread.parent_id == int(self.config['channel_id'])}")
            print("=====================================\n")

            if thread.guild.id != guild.id:
                raise ValueError("Thread Server ID does not match config")

            if thread.parent_id != int(self.config["channel_id"]):
                raise ValueError("Thread Parent Channel ID does not match config")

            member = guild.me or await guild.fetch_member(int(self.user.id))
            permissions = thread.permissions_for(member)
            required = ("view_channel", "read_message_history", "send_messages_in_threads")
            print(
                "Configured Thread permissions: "
                + " ".join(f"{name}={getattr(permissions, name)}" for name in required)
            )
            if not all(getattr(permissions, name) for name in required):
                print("CHECK FAILED: Bot lacks one or more required Thread permissions")
                await self.close()
                return
            print(
                f"CHECK PASS: server_id={guild.id} channel_id={thread.parent_id} "
                f"thread_id={thread.id} locked={thread.locked} archived={thread.archived}"
            )
        except Exception as exc:
            import traceback

            print(f"CHECK FAILED: Thread verification error "f"({type(exc).__name__}): {exc}")
            traceback.print_exc()
            await self.close()

    async def on_message(self, message: discord.Message) -> None:
        if self.dispatcher is None or message.guild is None:
            return
        # The test harness rejects every channel except this exact Server and
        # Thread before invoking the shared SPEC-020 guarded client.
        if (
            str(message.guild.id) != self.config["server_id"]
            or str(message.channel.id) != self.config["thread_id"]
            or str(getattr(message.channel, "parent_id", "")) != self.config["channel_id"]
        ):
            return
        await self.dispatcher.on_message(
            InboundMessage(
                message_id=str(message.id),
                server_id=str(message.guild.id),
                thread_id=str(message.channel.id),
                author_id=str(message.author.id),
                author_is_bot=bool(message.author.bot),
                content=message.content,
                mentions=tuple(str(user.id) for user in message.mentions),
                thread_locked=bool(getattr(message.channel, "locked", False)),
                thread_archived=bool(getattr(message.channel, "archived", False)),
            )
        )

    async def close(self) -> None:
        try:
            if self.dispatcher is not None:
                self.dispatcher.close()
        finally:
            await super().close()


async def _run(config_path: Path, composition_spec: str | None) -> None:
    LOGGER.info("Startup stage=config: loading %s", config_path)
    try:
        config = _load_config(config_path)
    except Exception as exc:
        LOGGER.exception("Startup failed at stage=config path=%s", config_path)
        raise SystemExit(f"Startup failed at stage=config: {type(exc).__name__}: {exc}") from exc

    LOGGER.info("Startup stage=credentials: checking DISCORD_BOT_TOKEN")
    token = os.environ.get("DISCORD_BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("Set DISCORD_BOT_TOKEN in the local process environment first")
    if token.lower().startswith("bot "):
        raise SystemExit(
            "DISCORD_BOT_TOKEN must contain the raw Bot token only, without the 'Bot ' prefix"
        )
    LOGGER.info("Startup stage=composition: loading %s", composition_spec or "synthetic test composition")
    try:
        composition = _load_composition(composition_spec, config) if composition_spec else None
    except Exception as exc:
        LOGGER.exception("Startup failed at stage=composition spec=%s", composition_spec)
        raise SystemExit(
            f"Startup failed at stage=composition: {type(exc).__name__}: {exc}"
        ) from exc

    client = _GatewayClient(config, composition)
    print(
        "Starting Discord transport test for the configured test Thread. "
        "Only a human mention in that Thread receives the synthetic test reply."
    )
    try:
        LOGGER.info("Startup stage=gateway_login: connecting to Discord Gateway")
        await client.start(token)
    except discord.LoginFailure as exc:
        raise SystemExit(
            "Discord rejected DISCORD_BOT_TOKEN (401 Unauthorized). Check that it is "
            "the Bot token from the Discord Developer Portal (not the application "
            "client secret), then update the environment variable in this same "
            "terminal. If the token was exposed, reset it before trying again. "
            "The token value was not displayed."
        ) from exc
    except Exception as exc:
        LOGGER.exception("Discord Bot stopped with an error at stage=gateway_or_runtime")
        raise SystemExit(
            f"Discord Bot failed at stage=gateway_or_runtime: {type(exc).__name__}: {exc}"
        ) from exc
    finally:
        await client.close()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("configs/operational_integration/discord_test_bot.toml"),
    )
    parser.add_argument(
        "--composition",
        help=(
            "optional Python module:factory returning handler, scope, and "
            "product_reads; keeps the Gateway harness independent of M2"
        ),
    )
    args = parser.parse_args()
    try:
        asyncio.run(_run(args.config, args.composition))
    except KeyboardInterrupt:
        print("Discord transport test stopped.")


if __name__ == "__main__":
    main()
