"""Drain two binary pipes independently and report storage failures."""

import msvcrt
import os
from collections.abc import Generator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from threading import Thread
from typing import BinaryIO


class OutputStreams:
    """Keep raw bytes and offsets in separate per-execution files."""

    def __init__(self, directory: Path) -> None:
        """Prepare a log destination without starting any threads.

        :param directory: Unique directory for one ticket.
        :returns: None.
        """
        self.directory = directory
        self.errors: list[str] = []

    def copy_stream(self, reader: BinaryIO, output: BinaryIO) -> None:
        """Flush each chunk so disk errors can stop a running command.

        :param reader: Owned read end of the pipe.
        :param output: Owned binary log stream.
        :returns: None. A failed write signals the supervising loop.
        """
        try:
            with reader, output:
                while chunk := reader.read(65536):
                    output.write(chunk)
                    output.flush()
        except OSError as error:
            self.errors.append(
                f"Cannot capture {output.name}. Check log storage. OS error {error.errno}."
            )

    @contextmanager
    def open_handles(self, readers: ExitStack) -> Generator[tuple[int, ...]]:
        """Open inherited handles only during command creation.

        :param readers: Lifetime of the capture threads, beyond command exit.
        :yields: Native stdin, stdout and stderr handles.
        :raises OSError: Log files or child pipes cannot be opened.
        """
        with ExitStack() as writers:
            self.directory.mkdir(parents=True)
            descriptors = [writers.enter_context(open(os.devnull, "rb")).fileno()]
            for name in ("stdout", "stderr"):
                output = readers.enter_context((self.directory / name).open("xb"))
                source, target = os.pipe()
                writers.callback(os.close, target)
                reader = readers.enter_context(os.fdopen(source, "rb", buffering=0))
                thread = Thread(target=self.copy_stream, args=(reader, output))
                thread.start()
                readers.callback(thread.join)
                descriptors.append(target)
            for descriptor in descriptors:
                os.set_inheritable(descriptor, True)
            yield tuple(msvcrt.get_osfhandle(fd) for fd in descriptors)
