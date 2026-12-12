"""Start the test-only Dashboard with isolated Native data on loopback."""

from datetime import datetime, timezone
import os
from pathlib import Path
import signal
import sys
from tempfile import TemporaryDirectory
from threading import Thread

from event_detection.store.event_store import EventStore
from runtime_orchestration.cli import build_runtime_application
from runtime_orchestration.worker import RuntimeWorkerMode
from test_product_http import _config
from test_runtime_host_e2e import _event


def main():
    config_path, config = _config()
    with TemporaryDirectory(prefix="aiops-r1-preview-") as directory:
        root = Path(directory)
        event = _event("EVT-R1-PREVIEW", "brute_force_detected", datetime.now(timezone.utc),
                       source_ip="203.0.113.84")
        EventStore(root / config.authority_stores.event_store_path).write(event)
        app = build_runtime_application(config, project_root=root, config_path=config_path,
                                        product_data_mode="DEVELOPMENT_TEST", product_port=0)
        stop = app.worker.stop_controller.request_stop

        def wait_for_enter():
            os.read(sys.stdin.fileno(), 1)
            stop()

        previous = signal.signal(signal.SIGINT, lambda *_args: stop())
        try:
            print(f"Preview: http://127.0.0.1:{app.product_http.server_address[1]}/", flush=True)
            print("Press Enter or Ctrl+C to stop.", flush=True)
            Thread(target=wait_for_enter, daemon=True).start()
            app.run(RuntimeWorkerMode.CONTINUOUS)
        finally:
            signal.signal(signal.SIGINT, previous)
            app.close()


if __name__ == "__main__":
    main()
