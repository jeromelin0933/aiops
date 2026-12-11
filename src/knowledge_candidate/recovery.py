"""Runtime-owned reconciliation of committed SOP NO obligations."""

import logging
from threading import Event, Thread

from product_contracts import Failure


_LOG = logging.getLogger(__name__)


class CandidateRecovery:
    def __init__(self, product, candidates, *, interval=5):
        self.product = product
        self.candidates = candidates
        self.interval = interval
        self.stopping = Event()
        self.thread = None

    def start(self):
        self.thread = Thread(target=self._run, name="candidate-reconciliation")
        self.thread.start()

    def close(self):
        self.stop()
        if self.thread is not None:
            self.thread.join()
            self.thread = None

    def stop(self):
        self.stopping.set()

    def _run(self):
        while not self.stopping.is_set():
            self.scan()
            if self.stopping.wait(self.interval):
                return

    def scan(self):
        _LOG.info("Candidate reconciliation started")
        failures = set()
        confirmed = 0

        def succeeded(result):
            if isinstance(result, Failure):
                failures.add((result.error["source"], result.error["code"]))
                return False
            return True

        try:
            if not succeeded(self.candidates.initialize()):
                return
            incidents = set()
            for view in ("active", "history"):
                if self.stopping.is_set():
                    return
                result = self.product.list_incidents(view)
                if succeeded(result):
                    listed = {row["incident_id"] for row in result.value}
                    if incidents & listed:
                        failures.add(("PRODUCT", "CROSS_VIEW_MOVEMENT"))
                    incidents.update(listed)
            for incident_id in sorted(incidents):
                if self.stopping.wait(0.01):
                    return
                revisions = self.product.list_resolution_revisions(incident_id)
                if not succeeded(revisions):
                    continue
                for revision in revisions.value:
                    if self.stopping.is_set():
                        return
                    if revision["sop_followed"] == "NO":
                        confirmed += succeeded(self.candidates.ensure_automatic_candidate(revision))
        except Exception:
            failures.add(("CANDIDATE", "UNEXPECTED_RECONCILIATION_FAILURE"))
        finally:
            if failures or self.stopping.is_set():
                _LOG.warning("Candidate reconciliation incomplete: confirmed=%d failures=%s interrupted=%s",
                             confirmed, sorted(failures), self.stopping.is_set())
            else:
                _LOG.info("Candidate reconciliation ended: confirmed=%d", confirmed)
