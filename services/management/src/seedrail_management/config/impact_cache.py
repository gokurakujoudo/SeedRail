"""Keep a bounded set of source analyses for one Management service."""

from collections import OrderedDict
from dataclasses import dataclass, field
from hashlib import sha256
from typing import Any

type SourceKey = tuple[str, bytes, bool]


class SourceCache[T]:
    """Index static results by target group and exact content without retaining file text."""

    def __init__(self, capacity: int):
        """Set a limit independent of library size.

        :param capacity: Maximum number of recent analyses to retain.
        :returns: None.
        """
        self.capacity = capacity
        self.entries: OrderedDict[SourceKey, T] = OrderedDict()

    def read_source(
        self, template: str, source: str, *, local: bool = False
    ) -> tuple[SourceKey, T | None]:
        """Look up a file after the caller has checked its current visibility.

        :param template: Group whose definition or references are needed.
        :param source: Current version, review snapshot or proposed text.
        :param local: Whether unqualified task references belong to the target template.
        :returns: Lookup key and the cached result, if present.
        """
        key = template, sha256(source.encode()).digest(), local
        if key in self.entries:
            self.entries.move_to_end(key)
        return key, self.entries.get(key)

    def store_result(self, key: SourceKey, value: T) -> None:
        """Discard the least recently used analysis when the cache fills up.

        :param key: Content key returned by read_source.
        :param value: Static analysis without permissions or runtime observations.
        :returns: None.
        """
        self.entries[key] = value
        if len(self.entries) > self.capacity:
            self.entries.popitem(last=False)


@dataclass
class ImpactCache:
    """Keep declarations and positions separate so a large scan cannot evict the proposal.

    :param structures: Successful template declarations keyed by template and source.
    :param references: Matching line numbers and task names for each target and source.
    """

    structures: SourceCache[dict[str, Any]] = field(default_factory=lambda: SourceCache(64))
    references: SourceCache[list[tuple[int, str]]] = field(
        default_factory=lambda: SourceCache(1024)
    )
