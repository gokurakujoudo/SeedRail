"""Build disposable exchange commands for Worker tests."""

import socket
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from ctypes import c_void_p
from datetime import date

from seedrail_contracts.task_definitions import InstanceKey
from seedrail_contracts.worker_dispatch import DispatchRequest
from seedrail_worker.execution_store import prepare_store, read_report, write_store
from seedrail_worker.windows_jobs import ProcessInfo, kernel
from seedrail_worker.wrapper_pool import reserve_ticket


def quote_program(listener: socket.socket) -> str:
    """Build a writer that acknowledges each quote after flushing it to disk.

    :param listener: Test-owned loopback socket that supplies the next quote.
    :returns: Python source for a child that exits when the feed closes.
    :raises OSError: The test could not open a local listener.
    """
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    listener.settimeout(15)
    return f"""import socket
with socket.create_connection({listener.getsockname()!r}, timeout=30) as feed:
    with open("quotes", "ab", buffering=0) as output:
        while quote := feed.recv(1):
            output.write(quote)
            feed.sendall(quote)
"""


@contextmanager
def open_feed(listener: socket.socket) -> Iterator[socket.socket]:
    """Keep the writer alive after the first acknowledged quote.

    :param listener: Socket passed to the quote program.
    :yields: The open feed. Closing it lets the writer finish normally.
    :raises AssertionError: The writer did not acknowledge the quote.
    :raises OSError: The writer failed to connect or the connection timed out.
    """
    with listener.accept()[0] as feed:
        feed.settimeout(15)
        feed.sendall(b"q")
        assert feed.recv(1) == b"q"
        yield feed


def build_request(code="print('quote')", **options):
    """Build a pricing dispatch with explicit test-owned inputs.

    :param code: Body of the market data command.
    :param options: Overrides for the dispatch.
    :returns: A frozen command for this execution.
    """
    fields = dict(
        source="daily",
        execution_id=1,
        key=InstanceKey("price", date(2026, 2, 9)),
        version=0,
        attempt=1,
        worker="pricing",
        argv=(sys.executable, "-IB", "-c", code),
    )
    return DispatchRequest(**(fields | options))


def wait_for_exit(command: ProcessInfo, timeout_ms: int = 15_000) -> int:
    """Wait on the native handle, then read the command's actual exit status.

    :param command: Process whose handle the caller still owns.
    :param timeout_ms: Maximum wait for the operating system to signal termination.
    :returns: Windows exit code.
    :raises AssertionError: The process did not signal or had no exit code.
    :raises OSError: Windows rejected the status query.
    """
    status = kernel.WaitForSingleObject(c_void_p(command.handle), timeout_ms)
    assert status == 0, (command.handle, status, timeout_ms)
    code = command.read_exit()
    assert code is not None
    return code


def wait_for_wrapper(host, source: str, execution_id: int) -> None:
    """Keep the handle valid until the real Wrapper finishes persisting its report.

    :param host: Worker with a local journal and a running health publisher.
    :param source: Database that owns the dispatch.
    :param execution_id: Execution expected to finish.
    :returns: None after verifying the original terminal evidence.
    """
    with host.lock:
        order = host.query_execution(source, execution_id)
        assert order
        if order.ticket in host.pool.live:
            _, wrapper = host.pool.live[order.ticket]
            assert wait_for_exit(wrapper) == 0
        assert host.query_execution(source, execution_id).reason


def wait_until(probe):
    """Wait for a bounded observable process transition.

    :param probe: Function that returns a truthy result when ready.
    :returns: The first matching observation.
    :raises AssertionError: The process failed to reach the requested state.
    """
    end = time.monotonic() + 15
    while time.monotonic() < end:
        if result := probe():
            return result
        time.sleep(0.02)
    raise AssertionError(f"Timed out waiting for {probe!r}.")


def save_order(root, request, stop=None):
    """Prepare a local reservation before starting the job.

    :param root: Private journal.
    :param request: Frozen pricing command.
    :param stop: Stop already committed by the operator.
    :returns: Ticket for this order.
    """
    prepare_store(root, "pricing")
    with write_store(root) as db:
        ticket = reserve_ticket(db, request, root / "logs").ticket
        db.execute("UPDATE executions SET stop=?", (stop,))
    return ticket


def read_order(root):
    """Read an order while the Wrapper is running or after exit.

    :param root: Directory containing exactly one order.
    :returns: Last recorded facts.
    """
    with write_store(root) as db:
        return read_report(db.execute("SELECT * FROM executions").fetchone())
