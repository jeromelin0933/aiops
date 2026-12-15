"""SPEC-021 contract fixture for the SPEC-020 background-call boundary."""

import asyncio
from copy import deepcopy
from threading import Event

import pytest

import product_contracts as contract
from incident_chatops.handler import IncidentChatOpsHandler, ToolCall

from test_handler import INCIDENT_ID, REQUEST, CountingProvider, Reads


async def call_from_fixture_client(handler: contract.ChatOpsHandler, request, refresh_thread, send):
    """Model just the caller boundary; production dispatch belongs to SPEC-020."""
    result = await asyncio.to_thread(handler.answer, request)
    if not isinstance(result, contract.Found):
        return result
    incident, thread_id, status, locked, archived = await refresh_thread()
    reply = result.value
    expected = (request["incident_id"], request["thread"]["thread_id"], request["request_id"])
    actual = (reply["incident_id"], reply["thread_id"], reply["request_id"])
    if (actual == expected and (incident, thread_id) == expected[:2]
            and status in contract.ACTIVE_STATUSES and not locked and not archived):
        await send(thread_id, reply)
    return result


@pytest.mark.parametrize("updated_state", [
    None, "closed", "locked", "archived", "remapped",
])
def test_background_handler_handoff_with_send_time_recheck(updated_state):
    started = Event()
    release = Event()

    class GatedProvider(CountingProvider):
        def compose(self, *args):
            started.set()
            if not release.wait(2):
                raise TimeoutError
            return super().compose(*args)

    request = deepcopy(REQUEST)
    thread_id = request["thread"]["thread_id"]
    reads = Reads()
    provider = GatedProvider((ToolCall("ReadIncident"),), "目前處理由 fixture 負責。")
    handler = IncidentChatOpsHandler(reads, provider)
    sent = []
    refreshed = []
    state = [INCIDENT_ID, thread_id, "OPEN", False, False]

    async def refresh_thread():
        refreshed.append(True)
        return tuple(state)

    async def send(where, reply):
        sent.append((where, reply))

    async def scenario():
        job = asyncio.create_task(call_from_fixture_client(handler, request, refresh_thread, send))
        try:
            assert await asyncio.to_thread(started.wait, 1)
            assert not job.done()
            assert not refreshed and not sent
            if updated_state == "closed":
                state[2] = "CLOSED"
            elif updated_state == "locked":
                state[3] = True
            elif updated_state == "archived":
                state[4] = True
            elif updated_state == "remapped":
                state[0] = "different-incident"
        finally:
            release.set()
        return await job

    result = asyncio.run(scenario())
    assert isinstance(result, contract.Found)
    assert refreshed == [True]
    assert result.value["citations"] == [{
        "source": "INCIDENT", "incident_id": INCIDENT_ID, "version_id": None,
        "snapshot_id": None, "reference_id": "confirmed-event",
    }]
    assert result.value["request_id"] == request["request_id"]
    assert result.value["incident_id"] == request["incident_id"]
    assert result.value["thread_id"] == thread_id
    assert sent == ([(thread_id, result.value)] if updated_state is None else [])
