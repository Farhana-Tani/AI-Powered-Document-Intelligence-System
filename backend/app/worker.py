"""Background job queue.
Documents are the jobs: status=queued rows in the DB are the durable queue, so jobs survive restarts and several
API processes can share one database (a job is claimed with an atomic UPDATE). Swap for Redis/BullMQ/Celery by
re-implementing `enqueue`; the processing function itself is queue-agnostic."""
import logging
import queue
import threading
import time
import traceback

from sqlalchemy import select, update

from .errors import ProcessingError, public_error
from .models import Document, ProcessingEvent
from .orchestrator import process_document

log = logging.getLogger("docintel.worker")


class JobQueue:
    def __init__(self, ctx):
        self.ctx = ctx
        self.q: queue.Queue = queue.Queue()
        self.threads: list[threading.Thread] = []
        self.stop = threading.Event()

    def start(self):
        for i in range(self.ctx.settings.workers):
            t = threading.Thread(target=self._loop, name=f"worker-{i}", daemon=True)
            t.start()
            self.threads.append(t)
        self.recover()

    def recover(self):
        """Re-queue work interrupted by a crash/restart."""
        with self.ctx.Session() as s:
            s.execute(update(Document).where(Document.status == "processing").values(status="queued", stage="queued"))
            ids = s.execute(select(Document.id).where(Document.status == "queued").order_by(Document.created_at)).scalars().all()
            s.commit()
        for i in ids:
            self.q.put(i)

    def enqueue(self, doc_id):
        self.q.put(doc_id)

    def shutdown(self):
        self.stop.set()

    def pending(self):
        return self.q.qsize()

    def _loop(self):
        while not self.stop.is_set():
            try:
                doc_id = self.q.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                self.run_job(doc_id)
            except Exception:  # never let a worker die
                log.error("worker crashed on %s\n%s", doc_id, traceback.format_exc())
            finally:
                self.q.task_done()

    def run_job(self, doc_id):
        s = self.ctx.settings
        with self.ctx.Session() as session:
            claimed = session.execute(update(Document).where(Document.id == doc_id, Document.status == "queued")
                                      .values(status="processing", stage="starting", progress=1,
                                              attempts=Document.attempts + 1))
            session.commit()
            if claimed.rowcount != 1:
                return  # another worker has it, or it was deleted
            attempts = session.get(Document, doc_id).attempts
        try:
            process_document(self.ctx, doc_id)
        except ProcessingError as e:
            retry = (not e.permanent) and attempts < s.max_attempts
            self._fail(doc_id, e.kind, str(e), retry, attempts)
        except Exception as e:  # unexpected bug / environment problem: retry, then fail with the reason
            log.error("job %s failed\n%s", doc_id, traceback.format_exc())
            self._fail(doc_id, "internal_error", f"{type(e).__name__}: {e}", attempts < s.max_attempts, attempts)

    def _fail(self, doc_id, kind, message, retry, attempts):
        with self.ctx.Session() as session:
            d = session.get(Document, doc_id)
            if d is None:
                return
            log.info("Job %s attempt %s failed (%s)", doc_id, attempts, kind)
            message = public_error(kind, d.file_type)
            d.error, d.error_kind = message, kind
            d.status = "queued" if retry else "failed"
            d.stage = "retrying" if retry else "failed"
            session.add(ProcessingEvent(document_id=doc_id, stage="error", status="error",
                                        message=f"Attempt {attempts}: {message[:500]}" + (" (will retry)" if retry else "")))
            session.commit()
        if retry:
            delay = min(2 ** attempts, 30)
            threading.Timer(delay, lambda: self.q.put(doc_id)).start()
