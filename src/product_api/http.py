"""Loopback JSON transport for the frozen SPEC-018 routes."""

from __future__ import annotations

from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
from threading import Thread
from urllib.parse import parse_qs, unquote, urlsplit

from dashboard.routes import content as dashboard_content
from knowledge_candidate.http import dispatch as candidate_dispatch
from product_contracts import DEFAULT_EVIDENCE_LIMIT, HTTP_STATUS, FailureStatus, ProductService

from .service import failure, invalid, not_found, valid_id


_BAD_ESCAPE = re.compile(r"%(?![0-9a-fA-F]{2})")
_MAX_BODY_BYTES = 1024 * 1024
_ACTIONS = {
    "start-work": "start_work",
    "resolutions": "submit_resolution",
    "review-attempts": "review_attempt",
}


class InvalidRequest(ValueError):
    def __init__(self, field: str) -> None:
        self.field = field


def _path(value: str):
    if _BAD_ESCAPE.search(value):
        raise InvalidRequest("path")
    try:
        target = urlsplit(value)
        if target.scheme or target.netloc or target.fragment or not target.path.startswith("/"):
            raise InvalidRequest("path")
        parts = [unquote(part, encoding="utf-8", errors="strict")
                 for part in target.path[1:].split("/")]
    except (ValueError, UnicodeError) as exc:
        raise InvalidRequest("path") from exc
    return parts, target.query


def _parameters(query: str, allowed: set[str]) -> dict[str, str]:
    try:
        decoded = parse_qs(query, keep_blank_values=True, strict_parsing=True,
                           encoding="utf-8", errors="strict", max_num_fields=len(allowed))
    except (ValueError, UnicodeError) as exc:
        raise InvalidRequest("query") from exc
    for key, values in decoded.items():
        if key not in allowed or len(values) != 1:
            raise InvalidRequest("query")
    return {key: values[0] for key, values in decoded.items()}


def _pairs(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise InvalidRequest("body")
        result[key] = value
    return result


def _bad_constant(_value):
    raise InvalidRequest("body")


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *_args) -> None:
        # Request targets may contain operator-supplied identifiers.
        pass

    def _read_body(self) -> dict:
        sizes = self.headers.get_all("Content-Length", [])
        if (self.headers.get("Transfer-Encoding") is not None or len(sizes) != 1
                or self.headers.get_content_type() != "application/json"
                or not re.fullmatch(r"[0-9]{1,7}", sizes[0])):
            raise InvalidRequest("body")
        size = int(sizes[0])
        if not 1 <= size <= _MAX_BODY_BYTES:
            raise InvalidRequest("body")
        try:
            raw = self.rfile.read(size)
            if len(raw) != size:
                raise InvalidRequest("body")
            data = json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs, parse_constant=_bad_constant)
        except (ValueError, TimeoutError, RecursionError) as exc:
            raise InvalidRequest("body") from exc
        if not isinstance(data, dict):
            raise InvalidRequest("body")
        return data

    def _route(self, service: ProductService, method: str):
        path, query = _path(self.path)
        if method == "GET" and path == ["api", "health"]:
            _parameters(query, set())
            return service.health()
        if path[:2] == ["api", "knowledge-candidates"]:
            return candidate_dispatch(self, method, path[2:], query, _parameters, InvalidRequest)
        if path[:2] != ["api", "incidents"]:
            return not_found()
        if method == "GET" and len(path) == 2:
            view = _parameters(query, {"view"}).get("view")
            return service.list_incidents(view) if view in ("active", "history") else invalid("view")
        if len(path) < 3 or not valid_id(path[2]):
            return invalid("incident_id")
        incident_id, tail = path[2], path[3:]
        if method == "POST":
            _parameters(query, set())
            if len(tail) != 1 or tail[0] not in _ACTIONS:
                return not_found()
            return getattr(service, _ACTIONS[tail[0]])(incident_id, self._read_body())
        if tail == ["evidence"]:
            params = _parameters(query, {"version_id", "evidence_snapshot_id", "basis", "limit"})
            if "basis" in params and params["basis"] != "latest_capture":
                return invalid("basis")
            raw_limit = params.get("limit", str(DEFAULT_EVIDENCE_LIMIT))
            if not re.fullmatch(r"[0-9]+", raw_limit):
                return invalid("limit")
            digits = raw_limit.lstrip("0") or "0"
            if len(digits) > 2:
                return invalid("limit")
            return service.read_bounded_evidence(
                incident_id, version_id=params.get("version_id"),
                evidence_snapshot_id=params.get("evidence_snapshot_id"),
                latest_capture="basis" in params, limit=int(digits),
            )
        if tail == ["sop-references"]:
            return service.read_sop_references(
                incident_id, version_id=_parameters(query, {"version_id"}).get("version_id"))
        _parameters(query, set())
        if not tail:
            return service.read_incident(incident_id)
        if tail == ["resolution-revisions"]:
            return service.list_resolution_revisions(incident_id)
        if tail == ["rca"]:
            return service.read_rca(incident_id)
        if len(tail) == 3 and tail[:2] == ["rca", "versions"]:
            return service.read_rca_version(incident_id, tail[2])
        if len(tail) == 2 and tail[0] == "operations":
            return service.read_operation(incident_id, tail[1])
        return not_found()

    def _respond(self, method: str) -> None:
        try:
            hosts = self.headers.get_all("Host", [])
            if len(hosts) != 1 or hosts[0].lower() not in self.server.allowed_hosts:
                raise InvalidRequest("host")
            if method == "GET":
                asset = dashboard_content(*_path(self.path))
                if asset is not None:
                    mime, payload = asset
                    self._write_payload(200, payload, mime)
                    return
            result = self._route(self.server.service, method)
            payload = json.dumps(asdict(result), ensure_ascii=False, allow_nan=False).encode("utf-8")
        except InvalidRequest as exc:
            result = invalid(exc.field)
            payload = json.dumps(asdict(result)).encode("utf-8")
        except Exception:
            result = failure(FailureStatus.INTEGRITY_FAILURE, "PRODUCT", "PRODUCT_READ_FAILURE",
                             "The Product operation could not be confirmed.")
            payload = json.dumps(asdict(result)).encode("utf-8")
        self._write_json(HTTP_STATUS[result.status], payload)

    def send_error(self, code, message=None, explain=None) -> None:
        # The stdlib's parser and unsupported methods use this before routing.
        self.close_connection = True
        payload = json.dumps(asdict(invalid("request"))).encode("utf-8")
        self._write_json(HTTP_STATUS[FailureStatus.INVALID], payload)

    def _write_json(self, status: int, payload: bytes) -> None:
        self._write_payload(status, payload, "application/json; charset=utf-8")

    def _write_payload(self, status: int, payload: bytes, mime: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            if self.command != "HEAD":
                self.wfile.write(payload)
        except (OSError, TimeoutError):
            pass

    def do_GET(self) -> None:
        self._respond("GET")

    def do_POST(self) -> None:
        self._respond("POST")


class ProductHttpServer(ThreadingHTTPServer):
    daemon_threads = False

    def __init__(self, service: ProductService, port: int, *, candidate_service=None) -> None:
        self.service = service
        self.candidate_service = candidate_service
        super().__init__(("127.0.0.1", port), _Handler)
        bound_port = self.server_address[1]
        self.allowed_hosts = {"127.0.0.1", "localhost", f"127.0.0.1:{bound_port}", f"localhost:{bound_port}"}
        self._runner: Thread | None = None

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(5)
        return connection, address

    def start(self) -> None:
        runner = Thread(target=self.serve_forever, kwargs={"poll_interval": 0.1},
                        name="product-http")
        runner.start()
        self._runner = runner

    def close(self) -> None:
        if self._runner is not None:
            self.shutdown()
            self._runner.join()
            self._runner = None
        self.server_close()
