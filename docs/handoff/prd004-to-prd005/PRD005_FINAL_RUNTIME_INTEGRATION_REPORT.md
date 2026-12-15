# PRD-005 Final Runtime Integration ? Delivery Report

## Candidate and source

Worktree C:/Projects/aiops-prd005-final-runtime-integration. Local branch
feature/prd005-final-runtime-integration. The implementation candidate is the
commit carrying this report. Run git rev-parse HEAD from the worktree to
identify it before checkout, deployment approval or Git delivery.

Integration baseline checkpoint 563f1edd0da3e98f396d3122acf19a81e9de4128.
The two local merges integrated Presentation Fix dec8841 and then SPEC-021,
from Product c57f304. The Presentation Fix's parent is SPEC-020 dad0025.
All four fixed commits are ancestors of the baseline:

| Source | Commit |
|---|---|
| Product, SPEC-018/019/019-R1 | c57f3042f5e0900429e5cf81ca95e405e926c2ff |
| SPEC-020 | dad0025e7d735bce28559a382043dfae47975648 |
| Presentation Fix | dec884167fef567a22e73da221b92003250050b6 |
| SPEC-021 | 2b77bb3f670294bb240c099d96a949566eae2039 |

The objects were already local. Frozen src/product_contracts.py remains blob
87304debcbe3ffaf54353d279ab3b85c98a53434. Domain Workflow guards, RCA and
Knowledge ownership, and the Dashboard and Candidate code remain at their
approved baseline. The new host keeps the existing synchronous
run_correlation_runtime.py entry and loopback Product HTTP listener.

## Implementation and P0 acceptance

| Area | Change and evidence |
|---|---|
| Single Runtime | The normal builder injects a one-time-bound local mapping reader into its sole ProductService. The Operational loop starts after Domain readiness, owns one Gateway and Worker, and uses one adapter ledger. The normal-builder test uses isolated Native stores and real Product HTTP and verifies Product identity, mapping reads and degraded startup. |
| P0-A external authorization | Mode, Product readiness, destination readiness and the corresponding dispatch opt-in gate the Operational paths. Checks at Gateway login/admission, Handler and each model round, durable Reply, native reconciliation, provider adapters and REST transport protect the side effects. Denial tests count zero Handler, Provider, external HTTP and Gateway connections across the applicable seams. Disabled-mode ledger reads remain local. |
| P0-B delivery lock order | Worker, Reply and reconciliation use one coordinator. A durable send takes the coordinator lock before the Thread sequencer. Fresh ledger state is reloaded under the coordinator lock and Discord rechecks Thread, Incident and authorization before delivery. An isolated synchronized case exercises concurrent Reply and update, then Closing Summary ? Lock ? Archive. A separate delivery executor lets the async REST and Product-read lane make progress. |
| Drain and unknown outcomes | Admission stops before draining callbacks and polling. The loop stays alive for coordinator bridge work. A timed-out Discord bridge suppresses new Discord dispatch until restart, retains unknown outcome and drains or cancels loop tasks while REST threads rely on their own socket timeouts. The fault test checks unknown state and drain. Shutdown preserves the ledger and allows later reconciliation before any eligible retry. |
| Presentation and Provider | Retains typed failure text, rendered citations, and saved answer reuse. The regression suite includes closed/locked/remapped suppression, durable deduplication and authorization revocation between model rounds. Tests use the real scoped Handler with Fake Gemini and exercise the formal SDK event path with a stub SDK. Production uses the pinned Gemini SDK with one approved GenerationBudget and SPEC-021 limits. |

## Verification

- Baseline checkpoint regression: 124 passed, 24 subtests passed.
- Candidate focused regression: 188 passed, 2 skipped, 24 subtests passed.
  The two skips require an explicit local Chromium executable.
- Supplemental browser verification: both skipped Dashboard cases passed with the existing Chrome on loopback;
  7 passed in the supplemental run including the 5 Runtime/Gateway cases.
- Independent read-only Reviewer initially identified callback shadowing,
  per-round Provider authorization, stop-aware admission, possible default
  executor starvation, bounded drain, Gateway reconnect and Active ChromaDB
  path protection. Main Agent corrected and exercised the affected paths.
  The final targeted Source review found no remaining P0 blocker in the
  formal Runtime/Gateway/ExternalDelivery paths.
- Offline Integration PASS. Live Acceptance NOT_EXECUTED.
  Final Host E2E NOT_EXECUTED. No production database or provider was used.

Tests used the existing C:/Projects/aiops-prd005/.venv/Scripts/python.exe,
Python 3.12.10, pytest 9.2.0, google-genai 2.25.0 and chromadb 1.5.9.
Installed metadata did not include discord.py. requirements.txt pins
discord.py==2.7.1. Actual Gateway SDK import and login remain Host acceptance
items. Installation requires separate PM approval.

Focused suite from the candidate worktree, with the existing venv:

```powershell
& $RuntimePython -B -m pytest -q -rs -p no:cacheprovider tests/operational_integration tests/incident_chatops tests/test_product_contracts.py tests/test_product_http.py tests/test_product_reads.py tests/test_product_runtime.py tests/test_product_workflow.py tests/dashboard tests/knowledge_candidate tests/test_runtime_host_e2e.py tests/test_runtime_retry_worker_cli.py tests/test_prd005_runtime_integration.py
```

## Host handoff and remaining boundaries

Follow [single Runtime Host setup](../../../configs/operational_integration/README.md).
Use the approved continuous Runtime YAML and untracked Operational TOML.
Preserve Active ChromaDB, Native stores, Candidate store and closed Incidents.
Use a separate durable Adapter SQLite database. Configure verified Jira
Project, Issue Type, service account, assignees, status and transition IDs.
Configure the designated Discord Bot, Server, regular text channel, Intents
and permissions. Supply secrets in the local process environment. The
default Loopback Product port with Operational enabled is 8765 and the
Dashboard route is /incidents/{encoded_incident_id}.

Dispatch starts disabled. PM must approve actual destinations and external
side effects before enabling Live dispatch. ChatOps also requires independent
Project, key and approved remaining generation budget. At budget zero or
without local readiness, the Runtime suppresses questions and continues
authorized operational sync. Substitute the local paths after authorization:

```powershell
& $RuntimePython scripts/run_correlation_runtime.py --config $RuntimeYaml --product-port 8765 --operational-config $OperationalToml
```

Stop with Ctrl+C and allow the owning process to exit. Preserve the ledger
and log the attempted generation count before any authorized restart. The
Gateway does not automatically reconnect. If the Gateway or services are
unavailable during the demo, preserve Live evidence and use the timestamped
recorded presentation in the separate recorded mode.

If a process stops after generation but before saving the reply obligation,
it can generate again when the same event is delivered after restart.
Existing stored answers are reused. The native mapping API rejects changing
a primary mapping or binding a Discord Thread to another Incident. An
out-of-contract manual rebinding plus event redelivery is outside the
durable request-identity guarantee. The existing M2 composition requires
locally configured Jira and Discord credentials to open the adapter ledger.
Delayed HTTP may outlive an async deadline, so timeout does not prove that
the remote action was cancelled.

Proposed final Git delivery after separate PM authorization: verify the
candidate SHA and clean worktree, push only feature/prd005-final-runtime-integration
to the approved remote ref, verify the exact remote SHA, and open a PR only
if authorized. Merge and formal Live/Final Host validation require their
own PM authorization.
