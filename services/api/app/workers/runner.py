"""Worker process: ``python -m app.workers.runner``.

Two loops in one process:
* trading loop - every ``FX_WORKER_TICK_SECONDS``: reconcile and manage all open
  exposure, enforce risk halts, run pre-start checks, evaluate RUNNING bots.
  Starting the worker never starts a bot: bots only trade after a user starts them.
* job loop - backtests, validations, maintenance jobs from the durable queue.

By default this process is a small supervisor that runs the loops in a child process and
restarts it if it exits abnormally - including when a trading tick hangs (e.g. on a dead
database socket) for longer than ``HUNG_TICK_SECONDS``. The child exits if the supervisor
goes away, so stopping the supervisor never leaves an orphaned worker behind.
"""

from __future__ import annotations

import contextlib
import faulthandler
import logging
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from datetime import timedelta
from typing import Any, cast

from sqlalchemy import delete
from sqlalchemy.engine import CursorResult

from app.bootstrap import bootstrap
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.base import session_scope, utcnow
from app.models import AuditLog, WorkerHeartbeat
from app.services.audit import audit, notify
from app.services.leases import LeaseUnavailable
from app.services.trading_runtime import run_tick
from app.workers import queue

log = logging.getLogger("worker")
WORKER_ID = f"{socket.gethostname()}:{os.getpid()}"
stop_event = threading.Event()

HUNG_TICK_SECONDS = 180.0  # a normal tick takes seconds; a hung one froze trading for 12 minutes
EXIT_HUNG = 75
tick_started: float | None = None  # monotonic start of the trading tick in progress

# Out-of-process watchdog: the child touches this file after every completed trading loop iteration.
# A blocking C call (e.g. the MetaTrader5 library) can freeze every thread of the child, including
# its own watchdog - this froze trading for 2.5 hours - so the supervisor checks the file and kills
# a silent child. Startup gets extra time to connect.
ALIVE_ENV = "FX_WORKER_ALIVE_FILE"
ALIVE_STALE_SECONDS = HUNG_TICK_SECONDS + 60
STARTUP_GRACE_SECONDS = 300.0
SUPERVISOR_POLL_SECONDS = 5.0


def _touch_alive() -> None:
    path = os.environ.get(ALIVE_ENV)
    if path:
        try:
            with open(path, "w") as f:
                f.write(str(time.time()))
        except OSError:
            log.warning("could not update the worker alive file")


def heartbeat(info: dict[str, Any]) -> None:
    with session_scope() as s:
        hb = s.get(WorkerHeartbeat, WORKER_ID)
        if hb is None:
            s.add(WorkerHeartbeat(worker_id=WORKER_ID, last_seen=utcnow(), info=info))
        else:
            hb.last_seen, hb.info = utcnow(), info


def trading_loop() -> None:
    global tick_started
    st = get_settings()
    consecutive_errors = 0
    while not stop_event.is_set():
        started = time.monotonic()
        info: dict[str, Any] = {}
        try:
            tick_started = started
            info = run_tick()
            consecutive_errors = 0
        except LeaseUnavailable:
            info = {"skipped": "trading lease busy"}
        except Exception as exc:  # noqa: BLE001 - keep the loop alive, but make the failure loud
            consecutive_errors += 1
            log.exception("trading tick failed")
            try:
                with session_scope() as s:
                    audit(
                        s,
                        "system",
                        f"trading tick failed: {exc}",
                        "error",
                        data={"trace": traceback.format_exc()[-2000:]},
                    )
                    if consecutive_errors >= 3:
                        notify(
                            s,
                            "critical_error",
                            f"worker trading tick failing repeatedly: {exc}",
                            "critical",
                            dedupe_window=timedelta(minutes=15),
                        )
            except Exception:  # noqa: BLE001 - DB itself may be down
                log.exception("could not record tick failure")
        try:
            heartbeat(
                {"tick": info, "pid": os.getpid(), "tick_seconds": round(time.monotonic() - started, 2)}
            )
        except Exception:  # noqa: BLE001
            log.exception("heartbeat failed")
        finally:
            # The watchdog covers the whole iteration: a heartbeat stuck on a dead DB socket
            # froze trading for 29 minutes while only the tick itself was being timed.
            tick_started = None
        _touch_alive()
        stop_event.wait(max(0.2, st.worker_tick_seconds - (time.monotonic() - started)))


def handle_job(job_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    from app.services.backtest_service import execute_run, execute_validation

    if job_type == "backtest":
        return execute_run(payload["run_id"])
    if job_type == "backtest_validation":
        return execute_validation(payload["run_id"], payload["kind"], payload.get("params") or {})
    if job_type == "retention":
        days = get_settings().audit_retention_days
        with session_scope() as s:
            res = s.execute(
                delete(AuditLog).where(
                    AuditLog.created_at < utcnow() - timedelta(days=days),
                    AuditLog.category.in_(("strategy_evaluation", "system")),
                )
            )
            n = cast(CursorResult, res).rowcount
        return {"deleted": n}
    raise ValueError(f"unknown job type {job_type}")


def job_loop() -> None:
    st = get_settings()
    last_retention = 0.0
    while not stop_event.is_set():
        try:
            if time.monotonic() - last_retention > 24 * 3600:
                with session_scope() as s:
                    queue.enqueue(
                        s, "retention", {}, idempotency_key=f"retention:{utcnow().date().isoformat()}"
                    )
                last_retention = time.monotonic()
            job = queue.claim(WORKER_ID)
        except Exception:  # noqa: BLE001 - e.g. network/DB outage; retry instead of killing the thread
            log.exception("job queue unavailable")
            stop_event.wait(st.worker_job_poll_seconds)
            continue
        if job is None:
            stop_event.wait(st.worker_job_poll_seconds)
            continue
        try:
            res = handle_job(job.type, job.payload)
            queue.complete(job.id, res)
        except Exception as exc:  # noqa: BLE001
            log.exception("job %s failed", job.id)
            try:
                queue.fail(job.id, f"{type(exc).__name__}: {exc}")
            except Exception:  # noqa: BLE001 - the job lease expires and it is retried
                log.exception("could not mark job %s failed", job.id)


def _exit_when_supervisor_goes() -> None:
    """The supervisor holds our stdin open; EOF means it is gone, so stop rather than run orphaned."""
    try:
        while sys.stdin.read(1):
            pass
    except Exception:  # noqa: BLE001
        pass
    log.warning("supervisor went away; worker exiting")
    os._exit(0)


def run_worker(child: bool = False) -> None:
    st = get_settings()
    configure_logging(st.log_level)
    bootstrap()
    log.info("worker %s starting (tick %.1fs)", WORKER_ID, st.worker_tick_seconds)
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop_event.set())
    if child:
        threading.Thread(target=_exit_when_supervisor_goes, name="supervisor-watch", daemon=True).start()
    loops = {"trading": trading_loop, "jobs": job_loop}
    threads = {name: threading.Thread(target=fn, name=name, daemon=True) for name, fn in loops.items()}
    for t in threads.values():
        t.start()
    while not stop_event.is_set():
        stop_event.wait(1.0)
        started = tick_started
        if started is not None and time.monotonic() - started > HUNG_TICK_SECONDS:
            # A thread stuck in a socket read cannot be interrupted; exit so the supervisor restarts us.
            log.critical("trading tick hung for over %.0fs; exiting for a clean restart", HUNG_TICK_SECONDS)
            faulthandler.dump_traceback(file=sys.stderr, all_threads=True)  # where it was stuck
            logging.shutdown()
            os._exit(EXIT_HUNG)
        for name, t in list(threads.items()):
            if not t.is_alive() and not stop_event.is_set():
                log.error("worker loop %s died; restarting it", name)
                threads[name] = threading.Thread(target=loops[name], name=name, daemon=True)
                threads[name].start()
    log.info("worker stopping")
    for t in threads.values():
        t.join(timeout=30)


def supervise() -> None:
    """Run the worker in a child process and restart it whenever it exits abnormally."""
    configure_logging(get_settings().log_level)
    stopping = threading.Event()
    proc: subprocess.Popen[bytes] | None = None

    def _stop(*_: Any) -> None:
        stopping.set()
        if proc is not None and proc.poll() is None:
            proc.terminate()

    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, _stop)
    alive_file = os.path.join(tempfile.gettempdir(), f"fx-worker-alive-{os.getpid()}")
    delay = 5.0
    while not stopping.is_set():
        started = time.monotonic()
        spawned_at = time.time()
        with contextlib.suppress(OSError):
            os.remove(alive_file)
        proc = subprocess.Popen(
            [sys.executable, "-m", "app.workers.runner", "--child"],
            stdin=subprocess.PIPE,
            env={**os.environ, ALIVE_ENV: alive_file},
        )
        killed = False
        while (code := proc.poll()) is None and not stopping.is_set():
            stopping.wait(SUPERVISOR_POLL_SECONDS)
            try:
                last = os.path.getmtime(alive_file)
                limit = ALIVE_STALE_SECONDS
            except OSError:
                last, limit = spawned_at, STARTUP_GRACE_SECONDS
            silent = time.time() - last
            if proc.poll() is None and silent > limit:
                log.critical(
                    "worker silent for %.0fs (limit %.0fs); killing it for a clean restart", silent, limit
                )
                proc.kill()
                killed = True
        if code is None:
            code = proc.wait()
        if stopping.is_set() or (code == 0 and not killed):
            break
        delay = 5.0 if killed or time.monotonic() - started > 300 else min(delay * 2, 120.0)
        reason = (
            "frozen (killed by supervisor)"
            if killed
            else "hung trading tick"
            if code == EXIT_HUNG
            else f"exit code {code}"
        )
        log.error("worker exited (%s); restarting in %.0fs", reason, delay)
        stopping.wait(delay)
    with contextlib.suppress(OSError):
        os.remove(alive_file)
    log.info("worker supervisor stopping")


def main() -> None:
    if "--child" in sys.argv:
        run_worker(child=True)
    elif "--no-supervise" in sys.argv:
        run_worker()
    else:
        supervise()


if __name__ == "__main__":
    main()
