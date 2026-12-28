"""Group registrations by canonical task group ID, independently of the run date."""

import json
from hashlib import sha256


def identify_series(group: str) -> str:
    """Index the typed group identity without embedding parameters in a URL.

    :param group: Canonical template ID and ordered identity literals.
    :returns: Stable desk identifier shared by all runtime choices for this group.
    """
    return sha256(group.encode()).hexdigest()


def render_group(template: str, values: tuple[object, ...]) -> str:
    """Serialize positional identity values as unambiguous typed LCL literals.

    :param template: Stable group template identifier.
    :param values: Identity parameters in declaration-list order.
    :returns: Canonical group ID, including parentheses for no parameters.
    :raises ValueError: Identity values are non-scalar or non-finite.
    """
    literals: list[str] = []
    for value in values:
        if type(value) not in (str, bool, int, float):
            raise ValueError(
                f"Use a scalar identity value for {template}, got {type(value).__name__}."
            )
        literals.append(
            str(value)
            if isinstance(value, bool)
            else json.dumps(value, ensure_ascii=False, allow_nan=False)
        )
    return f"{template}({', '.join(literals)})"
