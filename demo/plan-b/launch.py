"""Run the Plan B Native product with synthetic input and isolated stores."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
from getpass import getpass
import json
import logging
import msvcrt
import os
from pathlib import Path
import signal
import sqlite3
import sys
from threading import Thread
import webbrowser

import yaml

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parents[1]
HOME = SOURCE.parent
sys.path.insert(0, str(SOURCE / "src"))
sys.path.insert(0, str(HERE))

from event_detection.store.event_store import EventStore
from recorded_rca import attach_dashboard_example, render
from runtime_orchestration.cli import build_runtime_application
from runtime_orchestration.config import load_runtime_config
from runtime_orchestration.worker import RuntimeWorkerMode

URL = "http://127.0.0.1:8765"
DISCORD_CHANNEL = "1580994908599095338"
CHATOPS_ATTEMPT_LIMIT = 12 + 200  # Previous allocation ceiling plus the final PM authorization.


def seed(store, cases):
    existing = {event["event_id"] for event in store.read_all_authoritative()}
    for case in cases:
        if case["event_id"] in existing:
            continue
        store.write({
            "detected_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "event_source": "log_event_detection",
            "event_type": "brute_force_detected",
            "detection_method": "rule_based",
            "confidence": 0.99,
            "trace_id": None,
            "downstream_service": None,
            "external_service": None,
            "status": "OPEN",
            "triggered_features": {},
            "raw_log_sample": [],
            **case,
        })


def prompt_env(name, label):
    value = os.environ.get(name, "").strip() or getpass(label + ": ").strip()
    if not value:
        raise SystemExit(f"Missing {label}. Use Native mode while preparing credentials.")
    os.environ[name] = value


def operational_settings(root):
    print(f"PM-approved destination: Jira SCRUM / Discord channel {DISCORD_CHANNEL}")
    if input("Type PLAN B only after confirming Plan A dispatch is disabled and Plan B owns the bot: ") != "PLAN B":
        raise SystemExit("External dispatch was not enabled.")
    prompt_env("JIRA_SERVICE_ID", "Jira service account email")
    prompt_env("JIRA_API_TOKEN", "Jira API token")
    prompt_env("DISCORD_BOT_TOKEN", "Discord bot token")
    budget = root / "chatops-budget-allocations"
    allocated = sum(int(line) for line in budget.read_text(encoding="ascii").splitlines()) if budget.exists() else 0
    project = ""
    attempts = 0
    if allocated >= CHATOPS_ATTEMPT_LIMIT:
        print("ChatOps budget fully allocated. Jira/Discord sync remains enabled.")
    else:
        project = (os.environ.get("PLAN_B_CHATOPS_PROJECT")
                   or input("Your independent ChatOps Google project ID (Enter to skip): ")).strip()
        if project:
            prompt_env("CHATOPS_GEMINI_API_KEY", "Plan B Gemini API key")
            os.environ["CHATOPS_GEMINI_MODEL"] = "gemini-3.5-flash-lite"
            attempts = min(4, CHATOPS_ATTEMPT_LIMIT - allocated)
    path = root / "operational.toml"
    path.write_text(f"""
[integration]
data_mode = "DEVELOPMENT_TEST"
allow_development_dispatch = true
allow_live_dispatch = false
adapter_db_path = {json.dumps(str(root / "adapter.sqlite3"), ensure_ascii=False)}
poll_interval_seconds = 2

[jira]
base_url = "https://fire8752.atlassian.net"
project_key = "SCRUM"
issue_type_id = "10003"
service_id_env = "JIRA_SERVICE_ID"
api_token_env = "JIRA_API_TOKEN"
status_to_do = "10000"
status_in_progress = "10001"
status_waiting_for_review = "10009"
status_done = "10002"
transition_to_do = "11"
transition_in_progress = "21"
transition_waiting_for_review = "2"
transition_done = "31"

[discord]
server_id = "1580992001128669188"
channel_id = "{DISCORD_CHANNEL}"
bot_user_id = "1580993167094845492"
bot_token_env = "DISCORD_BOT_TOKEN"

[dashboard]
base_url = "{URL}"
detail_path = "/incidents/{{incident_id}}"

[profiles]
"engineer-a" = "712020:0e18aa01-ff1b-4b3c-b384-83b1d6b6a781"
"engineer-b" = "712020:8e042099-bec0-4c63-bc5e-e673248a4617"
"engineer-c" = "70121:a6be00a8-91c1-41fb-9d1a-f1b8bcb6565f"
supervisor = "712020:cf7ec35b-17ef-4fb3-a771-cf1ee77debee"

[chatops]
project = {json.dumps(project, ensure_ascii=False)}
remaining_generation_attempts = {attempts}
""", encoding="utf-8")
    return path, attempts


def verify_handoff(root):
    manifest = HOME / "handoff.json"
    if not manifest.is_file():
        return
    expected = json.loads(manifest.read_text(encoding="utf-8"))["external"]
    if any(not (root / name).is_file() for name in expected["files"]):
        raise SystemExit("Restored external data is incomplete. Restore the complete handoff before dispatch.")
    ledger = root / "adapter.sqlite3"
    with closing(sqlite3.connect(ledger.as_uri() + "?mode=ro", uri=True)) as connection:
        actual = connection.execute(
            "SELECT incident_id, target, external_id, thread_id FROM external_mappings"
        ).fetchall()
    if not {tuple(row) for row in expected["mappings"]}.issubset(actual):
        raise SystemExit("Restored Jira/Discord mappings do not match the handoff. Dispatch was not enabled.")
    budget = sum(int(line) for line in (root / "chatops-budget-allocations").read_text().splitlines())
    if budget < expected["reserved_attempts"]:
        raise SystemExit("Restored ChatOps budget is older than the handoff.")


def run(args):
    attach_dashboard_example()
    mode = "external" if args.operations or args.external_local else "native"
    root = HOME / "data" / mode
    if args.operations:
        verify_handoff(root)
    root.mkdir(parents=True, exist_ok=True)
    settings = yaml.safe_load((SOURCE / "configs/runtime_orchestration.yaml").read_text(encoding="utf-8"))
    settings.pop("rca", None)
    settings["loop"]["mode"] = "continuous"
    config_path = root / "runtime.yaml"
    config_path.write_text(yaml.safe_dump(settings), encoding="utf-8")
    config = load_runtime_config(config_path)
    fixtures = json.loads((HERE / "events.json").read_text(encoding="utf-8"))
    operations, attempts = operational_settings(root) if args.operations else (None, 0)
    if operations:
        handler = logging.FileHandler(root / "chatops-diagnostics.log", encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        for name in ("runtime_orchestration.operational", "operational_integration.discord_gateway",
                     "operational_integration.discord_chatops"):
            logging.getLogger(name).addHandler(handler)
    scenario = fixtures["scenario"]
    runs = fixtures["scenario_runs"]
    if mode == "external":
        runs = [*runs, *fixtures["external_scenario_runs"]]
    cases = [
        {**scenario, "event_id": event_id, "trace_id": trace_id,
         "triggered_features": {**scenario["triggered_features"], "trace_id": trace_id},
         "raw_log_sample": [dict(log, trace_id=trace_id) for log in scenario["raw_log_sample"]]}
        for event_id, trace_id in runs
    ]
    seed(EventStore(root / config.authority_stores.event_store_path), [*fixtures[mode], *cases])
    app = build_runtime_application(
        config, project_root=root, config_path=config_path,
        product_data_mode="DEVELOPMENT_TEST", product_port=8765,
        candidate_db=root / "candidates.sqlite3", operational_config=operations,
    )
    stop = app.worker.stop_controller.request_stop
    previous = signal.signal(signal.SIGINT, lambda *_args: stop())
    try:
        if attempts:
            # Reserve capacity before starting the in-memory provider budget.
            # Even after a crash, an unused reservation cannot be spent twice.
            with (root / "chatops-budget-allocations").open("a", encoding="ascii") as reservation:
                reservation.write(f"{attempts}\n")
                reservation.flush()
                os.fsync(reservation.fileno())
        print(f"Plan B Dashboard {URL} | Synthetic incidents | Press Enter or Ctrl+C to stop.", flush=True)
        if not args.no_browser:
            Thread(target=webbrowser.open, args=(URL,), daemon=True).start()

        def wait_for_enter():
            sys.stdin.readline()
            stop()

        Thread(target=wait_for_enter, daemon=True).start()
        app.run(RuntimeWorkerMode.CONTINUOUS)
    finally:
        signal.signal(signal.SIGINT, previous)
        app.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--operations", action="store_true")
    mode.add_argument("--external-local", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    mode.add_argument("--recorded", action="store_true")
    args = parser.parse_args()
    if args.recorded:
        output = HOME / "data" / "target08-recorded.html"
        output.parent.mkdir(parents=True, exist_ok=True)
        render(output)
        print(output, flush=True)
        if not args.no_browser:
            webbrowser.open(output.as_uri())
        return
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    with (HOME / "runtime.lock").open("a+b") as lock:
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise SystemExit("Plan B is already running.") from None
        run(args)


if __name__ == "__main__":
    main()
