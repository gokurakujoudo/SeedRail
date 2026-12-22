"""Test background readers under actual command output and injected I/O failures."""

import pytest
from seedrail_worker.execution_store import write_store
from seedrail_worker.output_streams import OutputStreams
from seedrail_worker.process_wrapper import run_wrapper
from worker_examples import build_request, read_order, save_order


@pytest.mark.parametrize("phase", ["write", "flush"])
def test_disk_failure(tmp_path, monkeypatch, phase):
    """Fail a real reader while the quote importer is still running.

    :param tmp_path: Journal to inspect after termination.
    :param monkeypatch: Inject the storage failure at the file boundary.
    :param phase: Failed stream operation.
    :returns: None.
    """
    from unittest.mock import Mock

    original = OutputStreams.copy_stream

    def lose_storage(self, reader, output):
        """Replace one file operation with an out-of-space error.

        :param self: Capture owner.
        :param reader: Child pipe.
        :param output: Real stream file.
        :returns: None.
        """
        with output:
            target = Mock(wraps=output)
            target.name = output.name
            target.__enter__ = Mock(return_value=target)
            target.__exit__ = Mock(return_value=False)
            getattr(target, phase).side_effect = OSError(28, "No space")
            original(self, reader, target)

    monkeypatch.setattr(OutputStreams, "copy_stream", lose_storage)
    ticket = save_order(tmp_path, build_request("import time;print(42,flush=True);time.sleep(10)"))
    run_wrapper(tmp_path, ticket)
    report = read_order(tmp_path)
    assert report.reason == "logs" and report.elapsed < 5
    with write_store(tmp_path) as db:
        assert "28" in db.execute("SELECT fault FROM worker").fetchone()[0]
