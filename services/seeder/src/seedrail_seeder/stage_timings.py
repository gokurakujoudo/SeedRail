"""Measure LCL stages in a dedicated diagnostic Seeder process.

Use one probe per isolated run. The probe temporarily wraps the entry points of
the installed lclang version. It never records source text, inputs or results.
"""

from collections import Counter
from collections.abc import Callable, Generator
from contextlib import ExitStack, contextmanager
from functools import wraps
from inspect import iscoroutinefunction
from time import perf_counter_ns
from typing import Any
from unittest.mock import patch

from lclang.config import Config, config_loader, document_parser
from lclang.lang import Frame
from lclang.lang.runtime.frame import binding_evaluation

from . import snapshot_preview


class StageTimings:
    """Accumulate exclusive time and invocation counts on one interpreter thread.

    :param clock: Monotonic time in nanoseconds.
    """

    def __init__(self, clock: Callable[[], int] = perf_counter_ns) -> None:
        """Start an empty measurement without altering the interpreter.

        :param clock: Monotonic time in nanoseconds.
        :returns: None.
        """
        self.clock = clock
        self.elapsed: Counter[str] = Counter()
        self.counts: Counter[str] = Counter()
        self._active: list[tuple[str, object]] = []
        self._previous = 0
        self._seen: dict[int, object] = {}

    def _record_interval(self) -> None:
        """Bill the interval to the most recently entered still active call.

        :returns: None. Nested and interleaved calls cannot double count time.
        """
        now = self.clock()
        if self._active:
            self.elapsed[self._active[-1][0]] += now - self._previous
        self._previous = now

    @contextmanager
    def measure_stage(self, stage: str) -> Generator[None]:
        """Record a stage even when it raises or an awaiting task is cancelled.

        :param stage: Fixed stage name, never a user-supplied label.
        :yields: Control to the original operation.
        """
        slot = stage, object()
        self._record_interval()
        self._active.append(slot)
        self.counts[stage] += 1
        try:
            yield
        finally:
            self._record_interval()
            self._active.remove(slot)

    def _definition_stage(self, frame: Frame, name: str) -> str:
        """Distinguish fresh evaluations of the same immutable AST from cache hits.

        :param frame: Owner of the definition.
        :param name: Name within the owner, used only during the lookup.
        :returns: A category, without any template or field identifier.
        """
        node = frame.module.definitions[name]
        if id(node) in self._seen:
            return "reevaluate"
        self._seen[id(node)] = node
        return "evaluate"

    def _wrap_call(self, fn: Callable[..., Any], stage: str) -> Callable[..., Any]:
        """Keep synchronous and asynchronous entry points in their original form.

        :param fn: Unmodified callable.
        :param stage: Stage to charge.
        :returns: A callable forwarding the original arguments and result.
        """
        if iscoroutinefunction(fn):

            @wraps(fn)
            async def time_async(*args: Any, **kwargs: Any) -> Any:
                """Time an awaited invocation.

                :param args: Positional arguments.
                :param kwargs: Named arguments.
                :returns: Original result.
                """
                key = self._definition_stage(*args, **kwargs) if stage == "definition" else stage
                with self.measure_stage(key):
                    return await fn(*args, **kwargs)

            return time_async

        @wraps(fn)
        def time_sync(*args: Any, **kwargs: Any) -> Any:
            """Time a synchronous invocation.

            :param args: Positional arguments.
            :param kwargs: Named arguments.
            :returns: Original result.
            """
            with self.measure_stage(stage):
                return fn(*args, **kwargs)

        return time_sync

    @contextmanager
    def trace_lcl(self) -> Generator[None]:
        """Trace lclang 1.1.4 in an isolated diagnostic interpreter.

        :yields: Control to one preview. All patches are restored on exit.
        """
        with ExitStack() as scope:
            scope.callback(self._seen.clear)
            for owner, name, stage in (
                (document_parser, "parse_document", "parse"),
                (config_loader, "parse_document", "parse"),
                (binding_evaluation, "parse_expression", "parse_expression"),
                (config_loader.ConfigLoader, "expand", "expand"),
                (Config, "__post_init__", "validate"),
                (Config, "to_frame", "frame"),
                (snapshot_preview, "define_frame", "input_frame"),
                (Frame, "evaluate", "expression"),
                (Frame, "evaluate_definition", "definition"),
            ):
                original = getattr(owner, name)
                scope.enter_context(patch.object(owner, name, self._wrap_call(original, stage)))
            yield
