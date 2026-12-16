"""A refresh report that is safe to print.

Counts only. Names, addresses, serial numbers and template text stay out of
the string, including when a Home Assistant version field is unexpected.
"""

from __future__ import annotations

import re

_VERSION = re.compile(r"^[0-9A-Za-z._-]{1,32}$")


def format_summary(nodes, edges, *, ha_version: str, warnings: list[str]) -> str:
    counts: dict[str, int] = {}
    dynamic = 0
    unresolved = 0
    for node in nodes:
        counts[node.kind] = counts.get(node.kind, 0) + 1
        if node.kind == "dynamic":
            dynamic += 1
        if node.state_summary == "missing":
            unresolved += 1
    template_edges = sum(1 for edge in edges if edge.confidence == "template")
    lines = [f"ha_version: {_version(ha_version)}", "nodes:"]
    for kind in sorted(counts):
        lines.append(f"  {kind}: {counts[kind]}")
    lines.append(f"template_edges: {template_edges}")
    lines.append(f"dynamic_references: {dynamic}")
    lines.append(f"unresolved_references: {unresolved}")
    lines.append(f"warnings: {len(warnings)}")
    return "\n".join(lines) + "\n"


def _version(value: str) -> str:
    text = (value or "").strip()
    if _VERSION.fullmatch(text):
        return text
    return "unknown"
