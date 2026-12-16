"""One Runtime-owned Discord client and the SDK transport for mapped threads."""

from __future__ import annotations

import asyncio
import logging
from threading import Event

from product_contracts import Failure, FailureStatus, Found

from .discord_chatops import InboundMessage

_LOGGER = logging.getLogger(__name__)


class DiscordGateway:
    def __init__(self, settings, authorized):
        self._server = int(settings["server_id"])
        self._channel = int(settings["channel_id"])
        self._bot = int(settings["bot_user_id"])
        self._authorized = authorized
        self._ready = Event()
        self._accepting = True
        self._callbacks = set()
        self._client = None

    def ready(self):
        return self._ready.is_set()

    def _can_use_transport(self):
        return self.ready() and self._authorized()

    async def run(self, token, dispatch_message):
        if not self._authorized() or not self._accepting:
            return
        import discord

        if discord.__version__ != "2.7.1":
            raise RuntimeError("Discord Gateway requires discord.py 2.7.1")
        self._sdk = discord
        intents = discord.Intents.none()
        intents.guilds = intents.guild_messages = intents.message_content = True
        client = self._client = discord.Client(
            intents=intents, allowed_mentions=discord.AllowedMentions.none(),
        )

        @client.event
        async def on_disconnect():
            self._ready.clear()
            if self._accepting:
                _LOGGER.warning("Discord Gateway disconnected; external dispatch paused")

        @client.event
        async def on_ready():
            self._ready.clear()
            if not self._accepting or not self._authorized():
                await client.close()
                return
            guild = client.get_guild(self._server)
            channel = guild.get_channel(self._channel) if guild else None
            if (client.user is None or client.user.id != self._bot
                    or not isinstance(channel, discord.TextChannel) or guild.me is None):
                _LOGGER.error("Discord Gateway destination or Bot identity could not be confirmed")
                await client.close()
                return
            permissions = channel.permissions_for(guild.me)
            required = ("view_channel", "read_message_history", "send_messages",
                        "send_messages_in_threads", "create_public_threads", "manage_threads")
            if not all(getattr(permissions, name, False) for name in required):
                _LOGGER.error("Discord Gateway destination permissions are incomplete")
                await client.close()
                return
            if self._accepting and self._authorized():
                self._ready.set()
                _LOGGER.info("Discord Gateway verified and ready")

        @client.event
        async def on_message(message):
            if (not self._accepting or not self._can_use_transport()
                    or not self._is_destination_thread(message.channel)):
                if not message.author.bot and any(user.id == self._bot for user in message.mentions):
                    _LOGGER.info("Discord ChatOps mention rejected at gateway message_id=%s channel_id=%s",
                                 message.id, message.channel.id)
                return
            if not message.author.bot and any(user.id == self._bot for user in message.mentions):
                _LOGGER.info("Discord ChatOps mention admitted message_id=%s thread_id=%s",
                             message.id, message.channel.id)
            task = asyncio.current_task()
            self._callbacks.add(task)
            try:
                await dispatch_message(InboundMessage(
                    message_id=str(message.id), server_id=str(message.guild.id),
                    thread_id=str(message.channel.id), author_id=str(message.author.id),
                    author_is_bot=message.author.bot, content=message.content,
                    mentions=tuple(str(user.id) for user in message.mentions),
                    thread_locked=message.channel.locked, thread_archived=message.channel.archived,
                ))
            finally:
                self._callbacks.discard(task)

        try:
            if self._authorized() and self._accepting:
                await client.start(token, reconnect=False)
        finally:
            self._ready.clear()
            await client.close()

    def stop_accepting(self):
        self._accepting = False

    async def drain(self):
        if self._callbacks:
            await asyncio.gather(*tuple(self._callbacks), return_exceptions=True)

    async def close(self):
        self.stop_accepting()
        self._ready.clear()
        if self._client is not None:
            await self._client.close()

    def _is_destination_thread(self, channel):
        return (isinstance(channel, self._sdk.Thread) and channel.guild.id == self._server
                and channel.parent_id == self._channel)

    async def _thread(self, server_id, thread_id):
        if not self._can_use_transport() or server_id != str(self._server):
            return None
        # Fetch current lock/archive state; cache is insufficient for a final send.
        channel = await asyncio.wait_for(self._client.fetch_channel(int(thread_id)), timeout=8)
        return channel if self._is_destination_thread(channel) else None

    async def read_thread_context(self, server_id, thread_id):
        thread = await self._thread(server_id, thread_id)
        if thread is None:
            return Failure(FailureStatus.UNAVAILABLE, {
                "source": "DISCORD_GATEWAY", "code": "THREAD_CONTEXT_UNAVAILABLE",
                "retry_disposition": "REPAIR_REQUIRED", "message": "Thread could not be confirmed.",
                "field_path": None,
            })
        return Found(dict(server_id=server_id, thread_id=str(thread.id),
                          locked=thread.locked, archived=thread.archived))

    async def send_thread_message(self, server_id, thread_id, content):
        thread = await self._thread(server_id, thread_id)
        if thread is None or thread.locked or thread.archived or not self._can_use_transport():
            raise RuntimeError("Discord Thread sending is unavailable")
        await asyncio.wait_for(
            thread.send(content, allowed_mentions=self._sdk.AllowedMentions.none()), timeout=8,
        )
