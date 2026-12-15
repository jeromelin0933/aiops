"""Discord REST v10 operations for the single Host-owned Bot transport.

The transport is supplied by Host composition and must share the one approved
Bot identity. This module never creates a Gateway client, reads a token, or
makes a request during construction/import. Unknown writes are reconciled by
stable message nonce or exact thread identity; a miss never proves absence.
"""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol
from urllib.parse import quote

from product_contracts import Failure, FailureStatus, Found, Result, ThreadContext

from .delivery import DeliveryOutcome, Reconciliation, _error
from .store import AdapterStore, DeliveryRecord, ExternalMapping


def format_chatops_reply(incident_id: str, answer: str, citations: list) -> str | None:
    """Keep the verified answer and every distinct source together or send neither."""
    if not isinstance(answer, str) or not answer.strip() or not isinstance(citations, list):
        return None
    lines = {}
    for item in citations:
        if not isinstance(item, dict) or item.get("incident_id") != incident_id:
            return None
        source = item.get("source")
        version, snapshot, ref = (item.get(k) for k in ("version_id", "snapshot_id", "reference_id"))
        for key in (incident_id, version, snapshot, ref):
            if key is not None and (
                not isinstance(key, str) or not key.strip() or not key.isprintable() or "`" in key
            ):
                return None
        if source == "INCIDENT" and version is None and snapshot is None:
            line = f"事件 `{ref}`" if ref else ""
        elif source == "RCA" and version and snapshot is None and ref is None:
            line = f"RCA 版本 `{version}`"
        elif source == "EVIDENCE" and snapshot:
            line = f"證據快照 `{snapshot}`"
            if ref:
                line += f"／紀錄 `{ref}`"
            if version:
                line += f"／RCA 版本 `{version}`"
        elif source == "SOP" and version and snapshot and ref:
            line = f"SOP 參照 `{ref}`／知識快照 `{snapshot}`／RCA 版本 `{version}`"
        else:
            return None
        if line:
            lines[line] = None
    if citations:
        answer += f"\n\n**資料來源** · Incident `{incident_id}`"
        answer += "".join(f"\n• {line}" for line in lines)
    return answer if len(answer.encode("utf-16-le")) <= 4000 else None


class DiscordHttpResponse(Protocol):
    status_code: int
    headers: Any

    def json(self) -> Any: ...


class DiscordHttpTransport(Protocol):
    def request(
        self, method: str, url: str, *, json: Any = None, params: Any = None, timeout: float
    ) -> DiscordHttpResponse: ...


@dataclass(frozen=True, slots=True)
class DiscordRestConfig:
    server_id: str
    channel_id: str
    bot_user_id: str
    api_base_url: str = "https://discord.com/api/v10"
    request_timeout_seconds: float = 10.0
    reconciliation_page_limit: int = 20

    def __post_init__(self) -> None:
        if not self.server_id or not self.channel_id or not self.bot_user_id:
            raise ValueError("Discord Server, channel, and Bot user IDs are required")
        if not self.api_base_url.startswith("https://") or self.request_timeout_seconds <= 0:
            raise ValueError("Discord REST requires an HTTPS base URL and positive timeout")
        if not 1 <= self.reconciliation_page_limit <= 100:
            raise ValueError("reconciliation page limit must be between 1 and 100")


class DiscordRestOperations:
    """Discord REST operation mapping that uses the Host's injected Bot session."""

    def __init__(self, *, config: DiscordRestConfig, transport: DiscordHttpTransport, store: AdapterStore):
        self.config = config
        self.transport = transport
        self.store = store
        self.base_url = config.api_base_url.rstrip("/")

    async def read_thread_context(self, server_id: str, thread_id: str) -> Result[ThreadContext]:
        if server_id != self.config.server_id:
            return self._failure("DISCORD_SERVER_MISMATCH", "Thread lookup does not target the configured Server")
        try:
            response = await self._request("GET", f"/channels/{quote(thread_id, safe='')}")
        except Exception as exc:
            return self._failure("DISCORD_THREAD_READ_UNAVAILABLE", f"{type(exc).__name__} while reading Discord Thread")
        if response.status_code != 200:
            return self._failure("DISCORD_THREAD_READ_UNAVAILABLE", f"Discord Thread read returned HTTP {response.status_code}")
        value = response.json()
        guild_id = str(value.get("guild_id", ""))
        if (
            guild_id != server_id
            or str(value.get("id", "")) != thread_id
            or str(value.get("parent_id", "")) != self.config.channel_id
            or int(value.get("type", -1)) not in (10, 11)
        ):
            return self._failure("DISCORD_THREAD_IDENTITY_MISMATCH", "Discord returned a different Thread identity", FailureStatus.INTEGRITY_FAILURE)
        metadata = value.get("thread_metadata")
        if (
            not isinstance(metadata, dict)
            or not isinstance(metadata.get("locked"), bool)
            or not isinstance(metadata.get("archived"), bool)
        ):
            return self._failure(
                "DISCORD_THREAD_LIFECYCLE_UNCONFIRMED",
                "Discord did not provide confirmed locked and archived Thread state",
                FailureStatus.INTEGRITY_FAILURE,
            )
        return Found({
            "server_id": guild_id,
            "thread_id": str(value["id"]),
            "locked": metadata["locked"],
            "archived": metadata["archived"],
        })

    async def deliver_discord_action(self, record: DeliveryRecord) -> DeliveryOutcome:
        if record.target != "DISCORD":
            return self._failed("DISCORD_TARGET_MISMATCH", "Discord received a non-Discord delivery", "NON_RETRYABLE")
        if record.action == "CREATED_NOTIFICATION":
            if (
                record.payload.get("server_id") != self.config.server_id
                or record.payload.get("channel_id") != self.config.channel_id
            ):
                return self._failed("DISCORD_NOTIFICATION_DESTINATION_MISMATCH", "Created notification does not match configured Server/channel")
            return await self._create_message(
                record, self.config.channel_id, str(record.payload.get("content", ""))
            )
        if record.action == "CREATE_THREAD":
            return await self._create_thread(record)
        if record.action in ("THREAD_UPDATE", "CLOSING_SUMMARY", "CHATOPS_REPLY"):
            mapping = self.store.read_thread_mapping(record.incident_id)
            if not isinstance(mapping, Found):
                return self._failed("DISCORD_THREAD_MAPPING_UNAVAILABLE", "No confirmed Thread mapping is available")
            if record.action == "CHATOPS_REPLY" and (
                record.payload.get("server_id") != self.config.server_id
                or mapping.value.server_id != self.config.server_id
                or record.payload.get("thread_id") != mapping.value.thread_id
                or record.payload.get("incident_id") != record.incident_id
                or record.source_identity != f"request:{record.payload.get('request_id')}"
            ):
                return self._failed("DISCORD_REPLY_SCOPE", "Reply destination changed", "NON_RETRYABLE")
            content = self._message_content(record)
            if content is None:
                return self._failed("DISCORD_REPLY_INVALID", "Invalid or oversized reply", "NON_RETRYABLE")
            return await self._create_message(record, mapping.value.thread_id, content)
        if record.action in ("LOCK_THREAD", "ARCHIVE_THREAD"):
            mapping = self.store.read_thread_mapping(record.incident_id)
            if not isinstance(mapping, Found):
                return self._failed("DISCORD_THREAD_MAPPING_UNAVAILABLE", "No confirmed Thread mapping is available")
            field = "locked" if record.action == "LOCK_THREAD" else "archived"
            try:
                response = await self._request(
                    "PATCH",
                    f"/channels/{quote(mapping.value.thread_id, safe='')}",
                    body={field: True},
                )
            except Exception as exc:
                return DeliveryOutcome(
                    "OUTCOME_UNKNOWN",
                    error=_error(f"DISCORD_{field.upper()}_OUTCOME_UNKNOWN", f"{type(exc).__name__} during Discord Thread update"),
                )
            if response.status_code not in (200, 204):
                return self._http_failure(f"DISCORD_{field.upper()}", response)
            return DeliveryOutcome("DELIVERED", external_id=mapping.value.thread_id)
        return self._failed("DISCORD_ACTION_UNSUPPORTED", "Discord action is not supported", "NON_RETRYABLE")

    async def reconcile_discord_action(self, record: DeliveryRecord) -> Reconciliation:
        if record.target != "DISCORD":
            return Reconciliation("AMBIGUOUS", error=_error("DISCORD_TARGET_MISMATCH", "Discord received a non-Discord delivery"))
        if record.action == "CREATE_THREAD":
            notification = self.store.find_delivery(
                record.incident_id, "DISCORD", "CREATED_NOTIFICATION", f"incident:{record.incident_id}"
            )
            if not notification or notification.status != "DELIVERED" or not notification.external_id:
                return Reconciliation("UNKNOWN", error=_error("DISCORD_STARTER_MESSAGE_UNAVAILABLE", "Thread starter message identity is unavailable"))
            try:
                response = await self._request(
                    "GET",
                    f"/channels/{quote(self.config.channel_id, safe='')}/messages/{quote(notification.external_id, safe='')}",
                )
                if response.status_code != 200:
                    return Reconciliation("UNKNOWN", error=_error("DISCORD_THREAD_RECONCILIATION_UNKNOWN", "Starter message read did not confirm Thread absence or presence"))
                message = response.json()
                thread = message.get("thread")
                if not thread:
                    return Reconciliation("UNKNOWN", error=_error("DISCORD_THREAD_ABSENCE_UNPROVEN", "Starter message has no visible Thread; absence is not confirmed"))
                # This GET is scoped to the confirmed starter message. Discord's
                # Thread ID is a different snowflake from that message ID.
                return self._thread_match(record.incident_id, thread)
            except Exception as exc:
                return Reconciliation("UNKNOWN", error=_error("DISCORD_THREAD_RECONCILIATION_UNKNOWN", f"{type(exc).__name__} while reading starter message"))

        if record.action in ("CREATED_NOTIFICATION", "THREAD_UPDATE", "CLOSING_SUMMARY", "CHATOPS_REPLY"):
            channel_id = self.config.channel_id
            if record.action != "CREATED_NOTIFICATION":
                mapping = self.store.read_thread_mapping(record.incident_id)
                if not isinstance(mapping, Found):
                    return Reconciliation("UNKNOWN", error=_error("DISCORD_THREAD_MAPPING_UNAVAILABLE", "Thread mapping is unavailable"))
                channel_id = mapping.value.thread_id
            return await self._reconcile_message(record, channel_id)

        if record.action in ("LOCK_THREAD", "ARCHIVE_THREAD"):
            mapping = self.store.read_thread_mapping(record.incident_id)
            if not isinstance(mapping, Found):
                return Reconciliation("UNKNOWN", error=_error("DISCORD_THREAD_MAPPING_UNAVAILABLE", "Thread mapping is unavailable"))
            state = await self.read_thread_context(mapping.value.server_id or "", mapping.value.thread_id or "")
            if not isinstance(state, Found):
                return Reconciliation("UNKNOWN", error=_error("DISCORD_THREAD_STATE_UNKNOWN", "Thread lifecycle could not be confirmed"))
            complete = state.value["locked"] if record.action == "LOCK_THREAD" else state.value["archived"]
            if complete:
                return Reconciliation("MATCHED", external_id=mapping.value.thread_id, mapping=mapping.value)
            return Reconciliation("UNKNOWN", error=_error("DISCORD_THREAD_STEP_UNCONFIRMED", "Thread state does not prove whether the step occurred"))
        return Reconciliation("UNKNOWN", error=_error("DISCORD_ACTION_UNSUPPORTED", "Discord action is not supported"))

    async def _create_thread(self, record: DeliveryRecord) -> DeliveryOutcome:
        channel_id = str(record.payload.get("channel_id", ""))
        if channel_id != self.config.channel_id or record.payload.get("server_id") != self.config.server_id:
            return self._failed("DISCORD_THREAD_DESTINATION_MISMATCH", "Thread creation does not match configured destination")
        notification = self.store.find_delivery(
            record.incident_id, "DISCORD", "CREATED_NOTIFICATION", f"incident:{record.incident_id}"
        )
        if not notification or notification.status != "DELIVERED" or not notification.external_id:
            return self._failed("DISCORD_STARTER_MESSAGE_UNAVAILABLE", "No confirmed starter message exists")
        path = (
            f"/channels/{quote(channel_id, safe='')}/messages/"
            f"{quote(notification.external_id, safe='')}/threads"
        )
        body = {
            "name": str(record.payload.get("name", f"Incident {record.incident_id}"))[:100],
            "auto_archive_duration": int(record.payload.get("auto_archive_duration", 10080)),
        }
        try:
            response = await self._request("POST", path, body=body)
        except Exception as exc:
            return DeliveryOutcome("OUTCOME_UNKNOWN", error=_error("DISCORD_CREATE_THREAD_OUTCOME_UNKNOWN", f"{type(exc).__name__} during Discord Thread creation"))
        if response.status_code not in (200, 201):
            return self._http_failure("DISCORD_CREATE_THREAD", response)
        try:
            thread = response.json()
            # The response identifies the new Thread; the starter message ID
            # is only the POST route's parent resource and must not be compared
            # with the returned Thread ID.
            result = self._thread_match(record.incident_id, thread)
            if result.disposition != "MATCHED":
                return DeliveryOutcome("OUTCOME_UNKNOWN", error=result.error)
            return DeliveryOutcome("DELIVERED", external_id=result.external_id, mapping=result.mapping)
        except Exception as exc:
            return DeliveryOutcome("OUTCOME_UNKNOWN", error=_error("DISCORD_CREATE_THREAD_RESPONSE_INCOMPLETE", f"{type(exc).__name__} in Discord Thread response"))

    async def _create_message(self, record: DeliveryRecord, channel_id: str, content: str) -> DeliveryOutcome:
        if not content.strip():
            return self._failed("DISCORD_MESSAGE_EMPTY", "Discord message content is empty", "NON_RETRYABLE")
        body = {
            "content": content[:2000],
            "nonce": hashlib.sha256(record.delivery_id.encode("ascii")).hexdigest()[:24],
            "enforce_nonce": True,
            "allowed_mentions": {"parse": []},
        }
        try:
            response = await self._request(
                "POST", f"/channels/{quote(channel_id, safe='')}/messages", body=body
            )
        except Exception as exc:
            return DeliveryOutcome("OUTCOME_UNKNOWN", error=_error("DISCORD_MESSAGE_OUTCOME_UNKNOWN", f"{type(exc).__name__} during Discord message creation"))
        if response.status_code not in (200, 201):
            return self._http_failure("DISCORD_MESSAGE", response)
        try:
            message_id = str(response.json()["id"])
        except Exception as exc:
            return DeliveryOutcome("OUTCOME_UNKNOWN", error=_error("DISCORD_MESSAGE_RESPONSE_INCOMPLETE", f"{type(exc).__name__} in Discord message response"))
        return DeliveryOutcome("DELIVERED", external_id=message_id)

    async def _reconcile_message(self, record: DeliveryRecord, channel_id: str) -> Reconciliation:
        nonce = hashlib.sha256(record.delivery_id.encode("ascii")).hexdigest()[:24]
        before: str | None = None
        for _ in range(self.config.reconciliation_page_limit):
            params: dict[str, Any] = {"limit": 100}
            if before:
                params["before"] = before
            try:
                response = await self._request(
                    "GET", f"/channels/{quote(channel_id, safe='')}/messages", params=params
                )
            except Exception as exc:
                return Reconciliation("UNKNOWN", error=_error("DISCORD_MESSAGE_RECONCILIATION_UNKNOWN", f"{type(exc).__name__} while reading Discord history"))
            if response.status_code != 200:
                return Reconciliation("UNKNOWN", error=_error("DISCORD_MESSAGE_RECONCILIATION_UNKNOWN", f"Discord history read returned HTTP {response.status_code}"))
            messages = response.json()
            matches = [
                item for item in messages
                if str(item.get("nonce", "")) == nonce
                and str((item.get("author") or {}).get("id", "")) == self.config.bot_user_id
            ]
            if len(matches) > 1:
                return Reconciliation("AMBIGUOUS", error=_error("DISCORD_MESSAGE_NONCE_NOT_UNIQUE", "Multiple Bot messages match the stable delivery nonce"))
            if len(matches) == 1:
                return Reconciliation("MATCHED", external_id=str(matches[0]["id"]))
            if len(messages) < 100:
                break
            before = str(messages[-1].get("id", ""))
            if not before:
                break
        # A bounded history miss is never proof that a message was not sent.
        return Reconciliation("UNKNOWN", error=_error("DISCORD_MESSAGE_ABSENCE_UNPROVEN", "No message matched in bounded history; absence is not confirmed"))

    def _thread_match(
        self, incident_id: str, thread: dict[str, Any], *, expected_thread_id: str | None = None
    ) -> Reconciliation:
        thread_id = str(thread.get("id", ""))
        server_id = str(thread.get("guild_id", ""))
        parent_id = str(thread.get("parent_id", ""))
        if (
            not thread_id
            or server_id != self.config.server_id
            or parent_id != self.config.channel_id
            or int(thread.get("type", -1)) not in (10, 11)
            or (expected_thread_id is not None and thread_id != expected_thread_id)
        ):
            return Reconciliation("AMBIGUOUS", error=_error("DISCORD_THREAD_IDENTITY_MISMATCH", "Discord returned a different Server or parent channel"))
        mapping = ExternalMapping(
            {
                "incident_id": incident_id,
                "target": "DISCORD",
                "external_id": thread_id,
                "display_id": f"Incident {incident_id}",
                "url": f"https://discord.com/channels/{server_id}/{thread_id}",
            },
            server_id=server_id,
            thread_id=thread_id,
        )
        return Reconciliation("MATCHED", external_id=thread_id, mapping=mapping)

    def _message_content(self, record: DeliveryRecord) -> str | None:
        payload = record.payload
        if record.action == "CHATOPS_REPLY":
            return format_chatops_reply(record.incident_id, payload.get("answer"), payload.get("citations"))
        if record.action == "CLOSING_SUMMARY":
            lines = [
                f"Incident {record.incident_id} closed.",
                f"Severity: {payload.get('severity')}",
                f"Closed at: {payload.get('closed_at') or 'confirmed; timestamp unavailable'}",
                f"Assignee: {payload.get('assignee') or 'Unassigned'}",
                f"Reviewer: {payload.get('reviewer') or 'Unassigned'}",
            ]
            resolution = payload.get("latest_resolution")
            if resolution:
                lines.extend([
                    f"Actual action: {resolution.get('actual_action')}",
                    f"Resolution: {resolution.get('resolution_note')}",
                    f"SOP followed: {resolution.get('sop_followed')}",
                ])
                if resolution.get("deviation_reason"):
                    lines.append(f"Deviation: {resolution['deviation_reason']}")
            rca = payload.get("rca_current")
            if rca:
                lines.append(
                    f"RCA Current: {rca.get('version_id')} — {rca.get('summary')} "
                    f"({payload.get('rca_freshness') or 'freshness unavailable'})"
                )
            elif payload.get("rca_observation") == "UNAVAILABLE":
                lines.append("RCA: latest Product read unavailable; prior confirmed Current is retained")
            return "\n".join(lines)
        return str(payload.get("content", ""))

    async def _request(self, method: str, path: str, *, body: Any = None, params: Any = None):
        kwargs: dict[str, Any] = {"timeout": self.config.request_timeout_seconds}
        if body is not None:
            kwargs["json"] = body
        if params is not None:
            kwargs["params"] = params
        return await asyncio.to_thread(
            self.transport.request,
            method,
            self.base_url + path,
            **kwargs,
        )

    @staticmethod
    def _http_failure(operation: str, response: DiscordHttpResponse) -> DeliveryOutcome:
        status = int(response.status_code)
        if status == 429:
            retry_after = None
            try:
                delay = float(response.json().get("retry_after"))
                retry_after = (datetime.now(timezone.utc).timestamp() + max(0, delay))
                retry_after = datetime.fromtimestamp(retry_after, timezone.utc).isoformat()
            except (TypeError, ValueError, AttributeError):
                pass
            return DeliveryOutcome(
                "FAILED",
                error=_error(f"{operation}_RATE_LIMITED", "Discord rate limited the operation", "RETRYABLE"),
                retry_after=retry_after,
            )
        if 400 <= status < 500:
            return DeliveryOutcome(
                "FAILED",
                error=_error(f"{operation}_HTTP_{status}", f"Discord rejected the operation (HTTP {status})", "NON_RETRYABLE"),
            )
        return DeliveryOutcome(
            "OUTCOME_UNKNOWN",
            error=_error(f"{operation}_HTTP_{status}_OUTCOME_UNKNOWN", "Discord response does not prove whether the operation completed"),
        )

    @staticmethod
    def _failed(code: str, message: str, disposition: str = "REPAIR_REQUIRED") -> DeliveryOutcome:
        return DeliveryOutcome("FAILED", error=_error(code, message, disposition))

    @staticmethod
    def _failure(code: str, message: str, status: FailureStatus = FailureStatus.UNAVAILABLE) -> Failure:
        return Failure(
            status,
            {
                "source": "DISCORD_REST",
                "code": code,
                "retry_disposition": None,
                "message": message[:500],
                "field_path": None,
            },
        )
