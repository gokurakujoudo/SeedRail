"""Identify one rolling schedule by its template and complete typed parameters."""

import json
from hashlib import sha256

from .seed_batches import ParameterValue


def identify_series(template: str, parameters: dict[str, ParameterValue]) -> str:
    """Produce a stable identity independent of business date and key ordering.

    :param template: Task group template ID, independent of its rendered group name.
    :param parameters: All evaluated values including defaults.
    :returns: A deterministic hexadecimal identifier for one parameter combination.
    :raises ValueError: A numeric input is not finite.
    """
    payload = json.dumps([template, parameters], sort_keys=True, allow_nan=False)
    return sha256(payload.encode()).hexdigest()
