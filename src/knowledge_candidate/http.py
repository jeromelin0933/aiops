"""Candidate HTTP route dispatch using the Product transport's request parser."""

from product_api.service import valid_id
from product_contracts import Found

from .service import invalid, missing, unavailable


def dispatch(handler, method, tail, query, parse_parameters, invalid_request):
    try:
        parse_parameters(query, set())
        service = handler.server.candidate_service
        ready = service is not None and isinstance(handler.server.service.health(), Found)
        if not tail:
            if method == "GET":
                return service.list_candidates() if ready else unavailable()
            body = handler._read_body()
            if body.keys() != {"incident_id", "resolution_revision", "actor_profile_id", "reason"}:
                return invalid("body")
            return service.create_manual(**body) if ready else unavailable()
        if not valid_id(tail[0]):
            return invalid("candidate_id")
        if len(tail) == 1 and method == "GET":
            return service.detail(tail[0]) if ready else unavailable()
        if len(tail) == 2 and tail[1] == "review" and method == "POST":
            body = handler._read_body()
            if body.keys() != {"review_operation_id", "actor_profile_id", "decision", "review_note"}:
                return invalid("body")
            return service.review(tail[0], **body) if ready else unavailable()
        return missing()
    except invalid_request as exc:
        return invalid(exc.field)
