"""Small stdlib JSON HTTP transport with explicit, in-memory authorization.

No credentials are loaded from disk/environment and no request is made during
construction. Host composition supplies the local auth values and one
transport per remote service. Cross-origin URLs are rejected before sending.
"""

from __future__ import annotations

import base64
import json as jsonlib
from dataclasses import dataclass
from typing import Any, Callable
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


@dataclass(frozen=True, slots=True)
class JsonHttpResponse:
    status_code: int
    headers: Any
    body: bytes

    def json(self) -> Any:
        if not self.body:
            return None
        return jsonlib.loads(self.body.decode("utf-8"))


class _RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class UrllibJsonTransport:
    def __init__(
        self,
        *,
        origin: str,
        authorization: str,
        opener: Callable[..., Any] | None = None,
    ) -> None:
        parts = urlsplit(origin)
        if (
            parts.scheme != "https"
            or not parts.netloc
            or parts.username is not None
            or parts.password is not None
            or parts.query
            or parts.fragment
        ):
            raise ValueError("HTTP transport base must be an HTTPS URL without query or fragment")
        if not authorization or "\r" in authorization or "\n" in authorization:
            raise ValueError("authorization header is required")
        self.origin = f"https://{parts.netloc.lower()}"
        self.path_prefix = parts.path.rstrip("/")
        self.authorization = authorization
        self._opener = opener or build_opener(_RejectRedirects()).open

    @classmethod
    def jira_cloud(cls, *, base_url: str, service_id: str, api_token: str, opener=None):
        if not service_id or "@" not in service_id or not api_token or ":" in service_id:
            raise ValueError("Jira Cloud service ID must be an email and token must be supplied locally")
        raw = f"{service_id}:{api_token}".encode("utf-8")
        auth = "Basic " + base64.b64encode(raw).decode("ascii")
        return cls(origin=base_url, authorization=auth, opener=opener)

    @classmethod
    def discord_bot(cls, *, api_base_url: str, bot_token: str, opener=None):
        if not bot_token:
            raise ValueError("Discord Bot token must be supplied locally")
        return cls(origin=api_base_url, authorization=f"Bot {bot_token}", opener=opener)

    def request(
        self,
        method: str,
        url: str,
        *,
        json: Any = None,
        params: Any = None,
        timeout: float,
    ) -> JsonHttpResponse:
        if timeout <= 0:
            raise ValueError("positive request timeout is required")
        parsed = urlsplit(url)
        candidate_origin = f"{parsed.scheme}://{parsed.netloc.lower()}"
        if (
            candidate_origin != self.origin
            or parsed.scheme != "https"
            or (self.path_prefix and not (parsed.path == self.path_prefix or parsed.path.startswith(self.path_prefix + "/")))
        ):
            raise ValueError("HTTP request URL is outside the configured HTTPS origin")
        query = parsed.query
        if params:
            extra = urlencode(params, doseq=True)
            query = f"{query}&{extra}" if query else extra
        request_url = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, query, ""))
        body = None if json is None else jsonlib.dumps(
            json, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
        headers = {
            "Accept": "application/json",
            "Authorization": self.authorization,
            "User-Agent": "aiops-spec020-operational-integration/1.0",
        }
        if body is not None:
            headers["Content-Type"] = "application/json"
        request = Request(request_url, data=body, headers=headers, method=method.upper())
        try:
            with self._opener(request, timeout=timeout) as response:
                return JsonHttpResponse(
                    int(response.status), response.headers, response.read()
                )
        except HTTPError as response:
            # Preserve status and Retry-After for service adapters while never
            # putting provider bodies, headers, or credentials in diagnostics.
            return JsonHttpResponse(
                int(response.code), response.headers, response.read()
            )
