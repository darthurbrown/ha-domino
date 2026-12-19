"""Relationship names shared by the parser, the database and the UI.

Use-edges point from the thing that depends on something to the thing it
uses, except ``shown_on`` and ``member_of``, which point the other way and
are reversed when the impact walk asks "who depends on this?".
"""

from __future__ import annotations

# src uses dst. fires_event is walked for "everything involved" but not for
# impact: firing an event does not mean the automation depends on that event.
FORWARD_USE = frozenset(
    {
        "triggers",
        "checks",
        "controls",
        "calls",
        "reads_in_template",
        "listens_event",
        "navigates_to",
        "based_on",
        "related_app",
        "fires_event",
        "depends_on",
    }
)
IMPACT_FORWARD = FORWARD_USE - {"fires_event"}

# Stored as the used thing → the user. The depends view reverses these.
REVERSE_USE = frozenset({"shown_on", "member_of"})

STRUCTURAL = frozenset(
    {
        "belongs_to_device",
        "in_area",
        "on_floor",
        "provided_by",
        "via_device",
        "child_of",
        "has_label",
        "part_of",
        "tracks",
        "grouped_as",
    }
)

REL_LABELS = {
    "triggers": "Triggers",
    "checks": "Checks",
    "controls": "Controls",
    "calls": "Calls",
    "reads_in_template": "Reads in a template",
    "listens_event": "Listens for",
    "fires_event": "Fires event",
    "navigates_to": "Navigates to",
    "based_on": "Blueprint",
    "related_app": "Related app",
    "shown_on": "Shown on",
    "member_of": "Member of",
    "belongs_to_device": "Device",
    "in_area": "Area",
    "on_floor": "Floor",
    "provided_by": "Provided by",
    "via_device": "Connected through",
    "child_of": "Part of device",
    "has_label": "Label",
    "part_of": "Part of",
    "tracks": "Tracks",
    "grouped_as": "Physical device",
    "depends_on": "Depends on",
}

CONFIDENCE_LABELS = {
    "explicit": "Explicit",
    "template": "Template",
    "dynamic": "Dynamic",
}


# When the page is the destination of a structural edge, describe it from
# this side. "Connected through the bulb" is the bulb's sentence, not the hub's.
INBOUND_LABELS = {
    "belongs_to_device": "Has entity",
    "in_area": "Contains",
    "on_floor": "Contains",
    "provided_by": "Provides",
    "via_device": "Hub for",
    "child_of": "Includes",
    "has_label": "Applied to",
    "part_of": "Includes",
    "tracks": "Tracked by",
    "grouped_as": "Includes HA device",
}


def rel_label(rel: str) -> str:
    return REL_LABELS.get(rel, rel.replace("_", " "))


def inbound_label(rel: str) -> str:
    return INBOUND_LABELS.get(rel, rel_label(rel))
