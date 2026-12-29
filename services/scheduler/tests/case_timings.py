"""Summarize the total elapsed time of each pytest case."""

import xml.etree.ElementTree as ElementTree
from pathlib import Path


def report_durations(report: Path) -> None:
    """Rank cases by elapsed time across setup, call and teardown.

    :param report: Temporary pytest JUnit report with total durations.
    :returns: None. Print at most twenty cases, retaining parameter IDs.
    :raises OSError: The report cannot be read.
    :raises ElementTree.ParseError: The report contains malformed XML.
    :raises ValueError: A case duration is not numeric.
    """
    totals: dict[str, float] = {}
    for case in ElementTree.parse(report).iter("testcase"):
        key = f"{case.get('classname')}::{case.get('name')}"
        totals[key] = totals.get(key, 0.0) + float(case.attrib["time"])
    print(f"Slowest cases from {len(totals)} (setup + call + teardown):")
    for name, seconds in sorted(totals.items(), key=lambda pair: -pair[1])[:20]:
        print(f"{seconds:9.3f}s  {name}")
