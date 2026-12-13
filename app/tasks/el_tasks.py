import asyncio
import threading
from app.tasks.celery_app import celery_app

_worker_loop_lock = threading.Lock()
_worker_loop: asyncio.AbstractEventLoop | None = None
_worker_thread: threading.Thread | None = None


def _run_on_worker_loop(coro):
    """Reuse one persistent event loop per Celery worker process so DB pools stay warm."""
    global _worker_loop, _worker_thread
    with _worker_loop_lock:
        if _worker_loop is None or _worker_loop.is_closed():
            ready = threading.Event()
            loop = asyncio.new_event_loop()

            def _loop_runner():
                asyncio.set_event_loop(loop)
                ready.set()
                loop.run_forever()

            t = threading.Thread(target=_loop_runner, daemon=True, name="aide-el-loop")
            t.start()
            ready.wait()
            _worker_loop = loop
            _worker_thread = t
    fut = asyncio.run_coroutine_threadsafe(coro, _worker_loop)
    return fut.result()


@celery_app.task(bind=True, name='app.tasks.el_tasks.run_el', max_retries=None)
def run_el(self, run_id, queued_at=None):
    from app.services.ai.el_background import run
    if _run_on_worker_loop(run(run_id, queued_at=queued_at)) == 'BUSY':
        raise self.retry(countdown=120)
