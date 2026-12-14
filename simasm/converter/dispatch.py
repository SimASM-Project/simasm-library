"""One dispatch point from a JSON specification to SimASM code.

The convert command (``%%simasm convert`` and ``ConvertEngine``), ``simasm.convert_model``,
and ``convert_json_to_simasm`` all go through ``convert_json_data``, so every entry point
chooses the same converter for the same input.

Activity Cycle Diagram specifications exist in two dialects, and each has its own converter.

- The classic dialect describes the end of an activity by a ``bto_event`` entry. It is read by
  ``simasm.converter.acd.schema`` and converted by ``simasm.converter.acd.converter``.
- The extended dialect gives each activity a ``duration`` and writes ``consume`` and
  ``produce`` entries with multiplicities and at-end arc conditions. It is read by
  ``simasm.converter.acd.schema_x`` and converted by ``simasm.converter.acd.converter_x``.

``acd_dialect`` tells the two apart by the keys of the activities. Neither converter accepts
the other dialect, so a specification that mixes the two, or carries neither key, is an error.
"""

import json
from pathlib import Path
from typing import Any, Dict, Union

from .dsl_schema import FormalismType

ACD_CLASSIC = "classic"
ACD_EXTENDED = "extended"

_FORMALISM_ALIASES = {
    "event_graph": FormalismType.EVENT_GRAPH,
    "eg": FormalismType.EVENT_GRAPH,
    "acd": FormalismType.ACD,
    "devs": FormalismType.DEVS,
}


def _as_formalism(formalism: Union[str, FormalismType]) -> FormalismType:
    """Accept a FormalismType or one of the names event_graph, eg, acd, devs."""
    if isinstance(formalism, FormalismType):
        return formalism
    key = str(formalism).strip().lower()
    if key not in _FORMALISM_ALIASES:
        raise ValueError(
            f"Unsupported formalism: {formalism}. Use 'event_graph' (or 'eg'), 'acd', or 'devs'."
        )
    return _FORMALISM_ALIASES[key]


def acd_dialect(json_data: Dict[str, Any]) -> str:
    """Return ``"classic"`` or ``"extended"`` for an ACD specification.

    An activity with a ``bto_event`` key is classic, one with a ``duration`` key is extended.
    A ValueError is raised when the specification has no activities, when an activity has
    neither key or both, or when the activities do not all use the same dialect.
    """
    activities = json_data.get("activities")
    if not isinstance(activities, list) or not activities:
        raise ValueError("ACD specification has no 'activities' list, so its dialect cannot be determined.")
    found = set()
    for i, activity in enumerate(activities):
        name = activity.get("name", f"#{i}") if isinstance(activity, dict) else f"#{i}"
        has_bto = isinstance(activity, dict) and "bto_event" in activity
        has_duration = isinstance(activity, dict) and "duration" in activity
        if has_bto and has_duration:
            raise ValueError(
                f"ACD activity '{name}' has both 'bto_event' (classic dialect) and 'duration' "
                f"(extended dialect). Use one dialect for the whole specification."
            )
        if not has_bto and not has_duration:
            raise ValueError(
                f"ACD activity '{name}' has neither 'bto_event' (classic dialect) nor 'duration' "
                f"(extended dialect)."
            )
        found.add(ACD_CLASSIC if has_bto else ACD_EXTENDED)
    if len(found) > 1:
        raise ValueError(
            "ACD specification mixes the classic dialect ('bto_event') and the extended dialect "
            "('duration') across its activities. Use one dialect for the whole specification."
        )
    return found.pop()


def convert_json_data(json_data: Dict[str, Any], formalism: Union[str, FormalismType]) -> str:
    """Convert a parsed JSON specification to SimASM code.

    Args:
        json_data: the specification as a dictionary
        formalism: a FormalismType, or one of 'event_graph', 'eg', 'acd', 'devs'

    Returns:
        the generated SimASM source code
    """
    kind = _as_formalism(formalism)

    if kind == FormalismType.EVENT_GRAPH:
        from .event_graph.schema import EventGraphSpec
        from .event_graph.converter import convert_eg

        return convert_eg(EventGraphSpec.from_dict(json_data))

    if kind == FormalismType.ACD:
        if acd_dialect(json_data) == ACD_EXTENDED:
            from .acd.schema_x import parse_pure_acd_json
            from .acd.converter_x import convert_acd as convert_acd_x

            return convert_acd_x(parse_pure_acd_json(json_data))

        from .acd.schema import ACDSpec
        from .acd.converter import convert_acd

        return convert_acd(ACDSpec.from_dict(json_data))

    if kind == FormalismType.DEVS:
        from .devs.schema import DEVSSpec
        from .devs.converter import convert_devs

        return convert_devs(DEVSSpec.from_dict(json_data))

    raise ValueError(f"Unsupported formalism: {formalism}")


def convert_json_to_simasm(json_path: Union[str, Path], formalism: Union[str, FormalismType]) -> str:
    """Load a JSON specification from a file and convert it to SimASM code."""
    with open(json_path, "r", encoding="utf-8") as f:
        json_data = json.load(f)
    return convert_json_data(json_data, formalism)
