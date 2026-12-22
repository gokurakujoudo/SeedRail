"""Bind native lclang CLI options to one SeedRail request without evaluating parameter text."""

import json
from collections.abc import Sequence
from pathlib import Path

from lclang.cli.option_parser import parse_common_options
from lclang.utils import parse_ymd
from seedrail_contracts.seed_batches import ParameterValue

from .template_inputs import SeedRequest


def read_request(tokens: Sequence[str]) -> SeedRequest:
    """Validate native options for both CLI calls and future Seeder Task commands.

    The native parser keeps the last override for a repeated name. Use the
    original option values so marked expressions remain literal data and
    omitted business dates cannot silently become the host's current date.

    :param tokens: Native lclang options following the seed command.
    :returns: Bound request, with no destination for previews and dry runs.
    :raises ValueError: An explicit date or template is missing, a path is
        invalid or an override is not a supported scalar input.
    :raises Exception: lclang rejects the option syntax or compact business date.
    """
    options = parse_common_options(tokens)
    if options.help_requested or options.as_of_text is None:
        raise ValueError("Supply --as-of YYYYMMDD when seeding a template.")
    values = options.overrides.copy()
    template = values.pop("template", None)
    output = values.pop("output", None)
    if not isinstance(template, str) or not template.strip():
        raise ValueError("Select a group file with -o template PATH.")
    if output is not None and (not isinstance(output, str) or not output.strip()):
        raise ValueError(f"Provide an output filename for {template}.")
    parameters: dict[str, ParameterValue] = {}
    for key, raw in values.items():
        if key.startswith("logger."):
            continue
        name = key.removeprefix("parameters.")
        if name == key or not name.isidentifier():
            raise ValueError(f"Unknown seed override {key!r}. Use -o parameters.<name> VALUE.")
        try:
            value = json.loads(raw) if isinstance(raw, str) else raw
        except ValueError:
            value = raw
        if not isinstance(value, (str, int, float)):
            raise ValueError(f"Parameter {name!r} requires a string, number or boolean.")
        parameters[name] = value
    return SeedRequest(
        template=Path(template),
        as_of_date=parse_ymd(options.as_of_text),
        parameters=parameters,
        output=Path(output) if output and not options.dryrun else None,
    )
