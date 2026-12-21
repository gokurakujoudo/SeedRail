"""Share option semantics between the CLI and a scheduled Seeder Task."""

import argparse
import json
from datetime import date
from pathlib import Path

from seedrail_contracts.seed_batches import ParameterValue


def parse_parameters(items: list[str]) -> dict[str, ParameterValue]:
    """Decode literal scalar arguments and reject repeated keys.

    :param items: Entries in NAME=VALUE notation, with JSON or plain text values.
    :returns: Literal values passed to lclang without evaluating user strings.
    :raises ValueError: A key is empty, repeated or bound to a nonscalar value.
    """
    result: dict[str, ParameterValue] = {}
    for item in items:
        name, separator, raw = item.partition("=")
        if not separator or not name or name in result:
            raise ValueError(f"Provide each parameter once as NAME=VALUE. Check {name!r}.")
        try:
            value = json.loads(raw)
        except ValueError:
            value = raw
        if not isinstance(value, (str, int, float)):
            raise ValueError(f"Parameter {name!r} requires a string, number or boolean.")
        result[name] = value
    return result


def build_parser(*, embedded: bool = False) -> argparse.ArgumentParser:
    """Parse nested commands without exiting the host preview process.

    :param embedded: Disable help and process exits for scheduled commands.
    :returns: Parser for the installed seeder executable.
    """
    parser = argparse.ArgumentParser(
        prog="seedrail-seeder",
        allow_abbrev=False,
        exit_on_error=not embedded,
        add_help=not embedded,
        description="Preview one group as JSON or export a Seed file. Errors return a nonzero status.",
    )
    parser.add_argument(
        "--template", required=True, type=Path, help="Required path to a trusted .lclcfg group."
    )
    parser.add_argument(
        "--as-of-date",
        required=True,
        type=date.fromisoformat,
        help="Required business date (YYYY-MM-DD).",
    )
    parser.add_argument(
        "--param",
        action="append",
        default=[],
        help="Repeat NAME=VALUE to override group defaults. Values are JSON scalars or plain text.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Optional JSON file to replace atomically. Omit for preview on stdout.",
    )
    return parser
