"""Read-only local inspection for one adapter mapping and delivery record."""

from __future__ import annotations

import argparse
import json
from typing import Any

from product_contracts import DeliveryTarget, Failure, FailureStatus, Found, Result

from .store import AdapterStore


def inspect_delivery(
    store: AdapterStore,
    incident_id: str,
    target: DeliveryTarget,
    delivery_id: str | None = None,
) -> Result[dict[str, Any]]:
    """Return status metadata only; never exposes stored payload or reconciles."""
    mapping = store.read_mapping(incident_id, target)
    if delivery_id:
        record = store.get_record(delivery_id)
        if record is None or record.incident_id != incident_id or record.target != target:
            return Failure(
                FailureStatus.NOT_FOUND,
                {
                    "source": "ADAPTER_INSPECTOR",
                    "code": "DELIVERY_NOT_FOUND",
                    "retry_disposition": None,
                    "message": "No matching scoped delivery exists",
                    "field_path": None,
                },
            )
    else:
        latest = store.latest_record(incident_id, target)
        record = latest
    delivery = record.wire_state() if record else None
    return Found(
        {
            "incident_id": incident_id,
            "target": target,
            "mapping": {
                "status": "FOUND" if isinstance(mapping, Found) else mapping.status.value,
                "value": mapping.value if isinstance(mapping, Found) else None,
                "error": None if isinstance(mapping, Found) else mapping.error,
            },
            "delivery": delivery,
            "delivery_attempt_count": record.attempt_count if record else None,
            "delivery_retry_after": record.retry_after if record else None,
            "operator_retry_reason": record.operator_reason if record else None,
        }
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only SPEC-020 Adapter Store inspection")
    parser.add_argument("--db", required=True, help="adapter-owned SQLite path")
    parser.add_argument("--incident-id", required=True)
    parser.add_argument("--target", required=True, choices=("JIRA", "DISCORD"))
    parser.add_argument("--delivery-id")
    args = parser.parse_args()
    try:
        store = AdapterStore(args.db, read_only=True)
    except (OSError, ValueError):
        return 2
    try:
        result = inspect_delivery(store, args.incident_id, args.target, args.delivery_id)
        output = {"status": "FOUND", "value": result.value} if isinstance(result, Found) else {
            "status": result.status.value, "error": result.error
        }
        print(json.dumps(output, ensure_ascii=False, sort_keys=True, indent=2))
        return 0 if isinstance(result, Found) else 1
    finally:
        store.close()


if __name__ == "__main__":
    raise SystemExit(main())
