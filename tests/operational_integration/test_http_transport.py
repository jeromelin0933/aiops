from __future__ import annotations

import base64
import json

import pytest

from operational_integration.http_transport import UrllibJsonTransport


class FakeResponse:
    status = 200
    headers = {"Content-Type": "application/json"}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    def read(self):
        return b'{"ok":true}'


def test_jira_and_discord_transport_auth_and_json_serialization_are_in_memory():
    seen = []

    def opener(request, *, timeout):
        seen.append((request, timeout))
        return FakeResponse()

    jira = UrllibJsonTransport.jira_cloud(
        base_url="https://jira.example.test", service_id="service@example.test",
        api_token="local-fake-token", opener=opener,
    )
    result = jira.request(
        "POST", "https://jira.example.test/rest/api/3/issue",
        json={"fields": {"summary": "synthetic"}}, timeout=3,
    )
    assert result.json() == {"ok": True}
    assert seen[0][0].get_header("Authorization") == "Basic " + base64.b64encode(
        b"service@example.test:local-fake-token"
    ).decode("ascii")
    assert json.loads(seen[0][0].data) == {"fields": {"summary": "synthetic"}}
    assert seen[0][1] == 3

    discord = UrllibJsonTransport.discord_bot(
        api_base_url="https://discord.com/api/v10", bot_token="local-fake-token", opener=opener,
    )
    discord.request("GET", "https://discord.com/api/v10/channels/1", timeout=2)
    assert seen[1][0].get_header("Authorization") == "Bot local-fake-token"


def test_transport_rejects_cross_origin_before_http_call():
    seen = []
    transport = UrllibJsonTransport(
        origin="https://jira.example.test", authorization="Basic local-fake",
        opener=lambda *args, **kwargs: seen.append((args, kwargs)),
    )
    with pytest.raises(ValueError, match="outside"):
        transport.request("GET", "https://evil.example.test/path", timeout=1)
    assert seen == []


def test_transport_rejects_insecure_or_invalid_auth_configuration():
    with pytest.raises(ValueError):
        UrllibJsonTransport(origin="http://jira.example.test", authorization="Basic x")
    with pytest.raises(ValueError):
        UrllibJsonTransport.jira_cloud(
            base_url="https://jira.example.test", service_id="", api_token="token"
        )
