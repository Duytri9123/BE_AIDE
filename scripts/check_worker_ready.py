"""Check the same Redis heartbeat used by queue admission; no AI calls."""
import os
import sys
import time
from pathlib import Path

backend_root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(backend_root))
os.chdir(backend_root)

from app.services import job_queue


def main():
    if '--el-inflight' in sys.argv[1:]:
        from app.services.el_run_store import RunStore

        store = RunStore()
        if store.path.exists():
            with store.connect() as db:
                active = db.execute(
                    "SELECT 1 FROM el_runs WHERE status IN ('RUNNING','PAUSING') AND lease_until > ? LIMIT 1",
                    (time.time(),),
                ).fetchone()
            if active:
                print('BUSY')
                return 1
        print('IDLE')
        return 0
    try:
        with job_queue.sync_client() as client:
            if '--reset-el' in sys.argv[1:]:
                client.delete(job_queue.EL_READY_KEY)
                return 0
            key = job_queue.EL_READY_KEY if '--el' in sys.argv[1:] else job_queue.READY_KEY
            ready = bool(client.exists(key))
        print('READY' if ready else 'NOT_READY')
        return 0 if ready else 1
    except Exception:
        print('UNAVAILABLE')
        return 2


if __name__ == '__main__':
    sys.exit(main())
