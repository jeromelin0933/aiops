from __future__ import annotations

import asyncio
import hashlib
from collections import deque

from operational_integration.discord_rest import DiscordRestConfig, DiscordRestOperations
from operational_integration.store import AdapterStore, DeliverySpec, ExternalMapping
from product_contracts import Failure, FailureStatus, Found


class Response:
    def __init__(self, status, value=None, headers=None):
        self.status_code = status
        self._value = value
        self.headers = headers or {}

    def json(self):
        return self._value


class FakeHttp:
    def __init__(self, *responses):
        self.responses = deque(responses)
        self.calls = []

    def request(self, method, url, *, json=None, params=None, timeout):
        self.calls.append((method, url, json, params, timeout))
        next_item = self.responses.popleft()
        if isinstance(next_item, Exception):
            raise next_item
        return next_item


def config():
    return DiscordRestConfig("server-1", "channel-1", "bot-1")


def create_record(store, action, payload, source=None):
    return store.ensure_obligation(DeliverySpec(
        incident_id="INC-1", target="DISCORD", action=action,
        source_identity=source or f"{action}:test", payload=payload,
    ))


def delivered_notification(store):
    item = create_record(store, "CREATED_NOTIFICATION", {
        "server_id": "server-1", "channel_id": "channel-1", "incident_id": "INC-1",
        "content": "Incident INC-1 created",
    }, "incident:INC-1")
    store.claim(item.delivery_id)
    store.complete(item.delivery_id, external_id="starter-message-1")
    return item


def test_notification_and_thread_are_separate_persistable_provider_effects(tmp_path):
    store = AdapterStore(tmp_path / "discord.sqlite3")
    try:
        notification = create_record(store, "CREATED_NOTIFICATION", {
            "server_id": "server-1", "channel_id": "channel-1", "incident_id": "INC-1",
            "content": "Incident INC-1 created",
        }, "incident:INC-1")
        http = FakeHttp(Response(200, {"id": "starter-message-1"}))
        operations = DiscordRestOperations(config=config(), transport=http, store=store)
        sent = asyncio.run(operations.deliver_discord_action(notification))
        assert sent.disposition == "DELIVERED"
        assert sent.external_id == "starter-message-1"
        assert sent.mapping is None
        body = http.calls[0][2]
        assert body["enforce_nonce"] is True
        assert body["allowed_mentions"] == {"parse": []}
        assert len(body["nonce"]) <= 25

        delivered_notification(store)
        create = create_record(store, "CREATE_THREAD", {
            "server_id": "server-1", "channel_id": "channel-1", "incident_id": "INC-1",
            "name": "Incident INC-1", "auto_archive_duration": 10080,
        }, "incident:INC-1")
        thread_http = FakeHttp(Response(200, {
            "id": "thread-1", "guild_id": "server-1", "parent_id": "channel-1", "type": 11,
        }))
        thread_result = asyncio.run(
            DiscordRestOperations(config=config(), transport=thread_http, store=store).deliver_discord_action(create)
        )
        assert thread_result.disposition == "DELIVERED"
        assert thread_result.mapping.thread_id == "thread-1"
        assert thread_http.calls[0][1].endswith("/channels/channel-1/messages/starter-message-1/threads")
    finally:
        store.close()


def test_thread_reconciliation_uses_parent_message_identity_and_never_infers_absence(tmp_path):
    store = AdapterStore(tmp_path / "discord-reconcile.sqlite3")
    try:
        delivered_notification(store)
        create = create_record(store, "CREATE_THREAD", {
            "server_id": "server-1", "channel_id": "channel-1", "incident_id": "INC-1",
            "name": "Incident INC-1",
        }, "incident:INC-1")
        absent_http = FakeHttp(Response(200, {"id": "starter-message-1"}))
        unknown = asyncio.run(
            DiscordRestOperations(config=config(), transport=absent_http, store=store).reconcile_discord_action(create)
        )
        assert unknown.disposition == "UNKNOWN"
        assert unknown.error["code"] == "DISCORD_THREAD_ABSENCE_UNPROVEN"

        present_http = FakeHttp(Response(200, {"id": "starter-message-1", "thread": {
            "id": "thread-1", "guild_id": "server-1", "parent_id": "channel-1", "type": 11,
        }}))
        matched = asyncio.run(
            DiscordRestOperations(config=config(), transport=present_http, store=store).reconcile_discord_action(create)
        )
        assert matched.disposition == "MATCHED"
        assert matched.mapping.reference["external_id"] == "thread-1"
    finally:
        store.close()


def test_thread_message_reconciliation_requires_unique_bot_nonce(tmp_path):
    store = AdapterStore(tmp_path / "discord-message.sqlite3")
    try:
        store.ensure_mapping(ExternalMapping({
            "incident_id": "INC-1", "target": "DISCORD", "external_id": "thread-1",
            "display_id": "Incident INC-1", "url": None,
        }, server_id="server-1", thread_id="thread-1"))
        record = create_record(store, "THREAD_UPDATE", {
            "server_id": "server-1", "incident_id": "INC-1", "content": "RCA Current published",
        }, "publication:one")
        nonce = hashlib.sha256(record.delivery_id.encode("ascii")).hexdigest()[:24]
        http = FakeHttp(Response(200, [{
            "id": "message-1", "nonce": nonce, "author": {"id": "bot-1"},
        }]))
        result = asyncio.run(
            DiscordRestOperations(config=config(), transport=http, store=store).reconcile_discord_action(record)
        )
        assert result.disposition == "MATCHED"
        assert result.external_id == "message-1"
        assert http.calls[0][3] == {"limit": 100}
    finally:
        store.close()


def test_thread_state_is_read_from_discord_without_unarchiving(tmp_path):
    store = AdapterStore(tmp_path / "discord-state.sqlite3")
    try:
        http = FakeHttp(Response(200, {
            "id": "thread-1", "guild_id": "server-1", "parent_id": "channel-1",
            "type": 11, "thread_metadata": {"locked": True, "archived": True},
        }))
        result = asyncio.run(
            DiscordRestOperations(config=config(), transport=http, store=store).read_thread_context("server-1", "thread-1")
        )
        assert isinstance(result, Found)
        assert result.value["locked"] is True
        assert result.value["archived"] is True
        assert http.calls[0][0] == "GET"
    finally:
        store.close()


def test_thread_state_without_confirmed_lifecycle_or_configured_parent_fails_closed(tmp_path):
    store = AdapterStore(tmp_path / "discord-invalid-state.sqlite3")
    try:
        missing_lifecycle = FakeHttp(Response(200, {
            "id": "thread-1", "guild_id": "server-1", "parent_id": "channel-1", "type": 11,
        }))
        result = asyncio.run(
            DiscordRestOperations(config=config(), transport=missing_lifecycle, store=store)
            .read_thread_context("server-1", "thread-1")
        )
        assert isinstance(result, Failure)
        assert result.status == FailureStatus.INTEGRITY_FAILURE
        assert result.error["code"] == "DISCORD_THREAD_LIFECYCLE_UNCONFIRMED"

        wrong_parent = FakeHttp(Response(200, {
            "id": "thread-1", "guild_id": "server-1", "parent_id": "other-channel", "type": 11,
            "thread_metadata": {"locked": False, "archived": False},
        }))
        result = asyncio.run(
            DiscordRestOperations(config=config(), transport=wrong_parent, store=store)
            .read_thread_context("server-1", "thread-1")
        )
        assert isinstance(result, Failure)
        assert result.status == FailureStatus.INTEGRITY_FAILURE
        assert result.error["code"] == "DISCORD_THREAD_IDENTITY_MISMATCH"
    finally:
        store.close()


def test_closing_summary_lock_and_archive_are_distinct_requests(tmp_path):
    store = AdapterStore(tmp_path / "discord-close.sqlite3")
    try:
        store.ensure_mapping(ExternalMapping({
            "incident_id": "INC-1", "target": "DISCORD", "external_id": "thread-1",
            "display_id": "Incident INC-1", "url": "https://discord.com/channels/server-1/thread-1",
        }, server_id="server-1", thread_id="thread-1"))
        summary = create_record(store, "CLOSING_SUMMARY", {
            "incident_id": "INC-1", "severity": "HIGH", "closed_at": "2026-12-13T11:00:00Z",
            "assignee": "engineer-a", "reviewer": "supervisor",
            "latest_resolution": {
                "actual_action": "restarted service", "resolution_note": "error rate normalized",
                "sop_followed": "YES", "deviation_reason": None,
            },
            "rca_current": {"version_id": "RCA-v3", "summary": "upstream timeout", "freshness": "FRESH"},
            "rca_freshness": "FRESH", "rca_observation": "CONFIRMED",
        })
        message_http = FakeHttp(Response(200, {"id": "summary-message"}))
        result = asyncio.run(
            DiscordRestOperations(config=config(), transport=message_http, store=store).deliver_discord_action(summary)
        )
        assert result.disposition == "DELIVERED"
        content = message_http.calls[0][2]["content"]
        assert "error rate normalized" in content
        assert "RCA-v3" in content

        lock = create_record(store, "LOCK_THREAD", {"incident_id": "INC-1"})
        lock_http = FakeHttp(Response(200, {}))
        lock_result = asyncio.run(
            DiscordRestOperations(config=config(), transport=lock_http, store=store).deliver_discord_action(lock)
        )
        assert lock_result.disposition == "DELIVERED"
        assert lock_http.calls[0][2] == {"locked": True}

        archive = create_record(store, "ARCHIVE_THREAD", {"incident_id": "INC-1"})
        archive_http = FakeHttp(Response(200, {}))
        archive_result = asyncio.run(
            DiscordRestOperations(config=config(), transport=archive_http, store=store).deliver_discord_action(archive)
        )
        assert archive_result.disposition == "DELIVERED"
        assert archive_http.calls[0][2] == {"archived": True}
    finally:
        store.close()


def test_reply_renders_complete_sources_once_without_changing_limits(tmp_path):
    store = AdapterStore(tmp_path / "sources.sqlite3")
    try:
        store.ensure_mapping(ExternalMapping({
            "incident_id": "INC-1", "target": "DISCORD", "external_id": "thread-1",
            "display_id": "Incident INC-1", "url": None,
        }, server_id="server-1", thread_id="thread-1"))
        http = FakeHttp(Response(200, {"id": "reply-1"}))
        operations = DiscordRestOperations(config=config(), transport=http, store=store)
        refs = [
            dict(source=source, incident_id="INC-1", version_id=v, snapshot_id=s, reference_id=r)
            for source, v, s, r in (
                ("INCIDENT", None, None, "event-1"),
                ("RCA", "version-1", None, None),
                ("EVIDENCE", None, "latest-snapshot", None),
                ("EVIDENCE", "version-1", "snapshot-2", "record-1"),
                ("SOP", "version-1", "knowledge-1", "section-3"),
            )
        ]
        text = "STALE / INCONCLUSIVE / DEGRADED @everyone"
        payload = dict(answer=text, citations=refs + [refs[-1]], request_id="1",
                       server_id="server-1", thread_id="thread-1", incident_id="INC-1")
        record = create_record(store, "CHATOPS_REPLY", payload, "request:1")
        outcome = asyncio.run(operations.deliver_discord_action(record))
        assert outcome.disposition == "DELIVERED"
        assert len(http.calls) == 1
        body = http.calls[0][2]
        assert body["allowed_mentions"] == {"parse": []}
        content = body["content"]
        assert content.startswith(text)
        assert content.count("section-3") == 1
        assert all(key in content for key in (
            "INC-1", "event-1", "version-1", "snapshot-2", "record-1", "knowledge-1", "latest-snapshot",
        ))
        assert "None" not in content
        for change in ({"thread_id": "other"}, {"citations": [dict(refs[0], incident_id="other")]},
                       {"answer": "x" * 1999}, {"citations": [dict(refs[-1], snapshot_id=None)]}):
            invalid = create_record(store, "CHATOPS_REPLY", {**payload, **change}, "request:1")
            assert asyncio.run(operations.deliver_discord_action(invalid)).disposition == "FAILED"
        assert len(http.calls) == 1
    finally:
        store.close()
