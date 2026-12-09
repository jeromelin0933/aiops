"""Product Workflow uses and replays native SPEC-009 durable records."""

from incident_management import IncidentManager, SqliteIncidentStore
from product_api.service import IncidentReads
from product_api.workflow import HumanWorkflow
from product_contracts import FailureStatus
from test_runtime_host_e2e import NOW, _event, _HostRuntime


def test_workflow_receipts_keep_original_result_and_enforce_review_guard(tmp_path):
    event = _event("EVT-PRODUCT-WORKFLOW", "brute_force_detected", NOW, source_ip="203.0.113.83")
    runtime = _HostRuntime(tmp_path, [event])
    try:
        runtime.run_until_idle()
        reads = IncidentReads(runtime.incidents, runtime.event_store)
        incident, = reads.list_incidents("active").value
        incident_id = incident["incident_id"]
        revisions = []
        workflow = HumanWorkflow(runtime.incidents, runtime.incident_manager, runtime.clock,
                                 {"engineer-a", "engineer-b", "supervisor"}, revisions.append)
        wrong_actor = dict(workflow_operation_id="start", actor_profile_id="engineer-b")
        assert workflow.start_work(incident_id, wrong_actor).status is FailureStatus.FORBIDDEN
        start = dict(wrong_actor, actor_profile_id="engineer-a")
        first = workflow.start_work(incident_id, start)
        assert first.value["resulting_status"] == "IN_PROGRESS"
        resolution = dict(
            workflow_operation_id="resolution-1", actor_profile_id="engineer-a",
            actual_action="Restarted the service", resolution_note="Service is responding",
            sop_followed="NO", deviation_reason="The documented endpoint was unavailable",
        )
        submitted = workflow.submit_resolution(incident_id, resolution).value
        assert submitted["resolution"]["revision"] == 1
        assert revisions == [submitted["resolution"]]
        assert workflow.submit_resolution(
            incident_id, dict(resolution, workflow_operation_id="resolution-2")).value["resolution"]["revision"] == 2
        review = dict(
            workflow_operation_id="review-stale", actor_profile_id="supervisor",
            target_resolution_revision=1, review_approved=True, recovery_verified=True,
        )
        assert workflow.review_attempt(incident_id, review).status is FailureStatus.CONFLICT
        failed = workflow.review_attempt(incident_id, dict(
            review, workflow_operation_id="review-failed", target_resolution_revision=2,
            recovery_verified=False,
        )).value
        assert failed["resulting_status"] == "AWAITING_REVIEW"
        assert failed["review"]["recovery_verified"] is False
        closed = workflow.review_attempt(incident_id, dict(
            review, workflow_operation_id="review-closed", target_resolution_revision=2,
        )).value
        assert closed["resulting_status"] == "CLOSED"
        assert workflow.start_work(incident_id, start) == first
        assert workflow.read_operation(incident_id, "resolution-1").value == submitted
        conflict = workflow.submit_resolution(incident_id, dict(resolution, resolution_note="Changed"))
        assert conflict.status is FailureStatus.CONFLICT
        assert conflict.error["code"] == "WORKFLOW_RECEIPT_CONFLICT"
        assert conflict.error["retry_disposition"] == "REPAIR_REQUIRED"
        assert workflow.read_operation("INC-other", "resolution-1").status is FailureStatus.NOT_FOUND
        assert [row["revision"] for row in reads.list_resolution_revisions(incident_id).value] == [1, 2]
    finally:
        runtime.close()
    with SqliteIncidentStore(str(tmp_path / "incidents.sqlite3")) as reopened:
        workflow = HumanWorkflow(reopened, IncidentManager(reopened), runtime.clock, {"engineer-a"})
        assert workflow.read_operation(incident_id, "resolution-1").value == submitted
        assert workflow.start_work(incident_id, start) == first
