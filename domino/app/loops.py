"""Detect circular trigger chains across automations, scripts and scenes.

The walk follows writes, script calls and custom events. A write that
cannot satisfy the next trigger, such as ``turn_off`` against ``to: on``,
is not treated as a hop. Each cycle is stored once, in a canonical order.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict

from .logic import write_can_satisfy

_MAX_DEPTH = 16
_ACTOR_KINDS = frozenset({"automation", "script"})
_SEVERITY_RANK = {"high": 0, "medium": 1, "low": 2, "inactive": 3}
_SEVERITY_LABEL = {
    "high": "Likely unguarded",
    "medium": "Guarded or conditional",
    "low": "Includes a disabled automation",
    "inactive": "Automations are disabled",
}


def detect_loops(nodes: dict, by_src: dict, by_dst: dict) -> dict:
    """Return deduplicated cycles with chain steps, guards and severity."""
    profiles = _profiles(nodes)
    groups = _group_members(nodes, by_dst)
    adj: dict[str, list[dict]] = defaultdict(list)
    for src_id, profile in profiles.items():
        if nodes.get(src_id, {}).get("kind") not in _ACTOR_KINDS:
            continue
        for hop in _outgoing(src_id, profile, profiles, nodes, groups):
            adj[src_id].append(hop)

    cycles = _elementary_cycles(adj)
    loops = []
    for actor_ids, hops in cycles:
        loop = _present_cycle(actor_ids, hops, nodes, profiles)
        if loop:
            loops.append(loop)
    loops.sort(key=lambda item: (_SEVERITY_RANK.get(item["severity"], 9), item["summary"].lower(), item["id"]))
    counts = {"high": 0, "medium": 0, "low": 0, "inactive": 0, "total": len(loops)}
    for item in loops:
        counts[item["severity"]] = counts.get(item["severity"], 0) + 1
    return {"loops": loops, "counts": counts}


def loops_for(node_id: str, report: dict) -> list[dict]:
    return [
        item
        for item in report.get("loops") or []
        if any(actor.get("node_id") == node_id for actor in item.get("actors") or [])
        or any(
            (step.get("from") or {}).get("node_id") == node_id or (step.get("to") or {}).get("node_id") == node_id
            for step in item.get("chain") or []
        )
    ]


def _profiles(nodes: dict) -> dict[str, dict]:
    found = {}
    for node_id, node in nodes.items():
        if node.get("kind") not in {"automation", "script", "scene"}:
            continue
        logic = (node.get("attrs") or {}).get("logic")
        if isinstance(logic, dict):
            found[node_id] = logic
    return found


def _group_members(nodes: dict, by_dst: dict) -> dict[str, set[str]]:
    groups: dict[str, set[str]] = defaultdict(set)
    members: dict[str, set[str]] = defaultdict(set)
    for node_id, node in nodes.items():
        if node.get("domain") != "group" and node.get("platform") != "group":
            continue
        for edge in by_dst.get(node_id, []):
            if edge.get("rel") != "member_of":
                continue
            src = edge.get("src")
            if src:
                groups[node_id].add(src)
                members[src].add(node_id)
    # Store both directions on one map: group → members, member → groups.
    combined = {key: set(value) for key, value in groups.items()}
    for member, owned in members.items():
        combined.setdefault(member, set()).update(owned)
    return combined


def _outgoing(src_id: str, profile: dict, profiles: dict, nodes: dict, groups: dict) -> list[dict]:
    hops = []
    writes = _expand_writes(profile.get("writes") or [], profiles, nodes, groups)
    fires = list(profile.get("fires") or [])
    for script_id in profile.get("calls") or []:
        dst = _entity_node(script_id)
        if dst in profiles or (nodes.get(dst) or {}).get("kind") in _ACTOR_KINDS:
            hops.append(
                {
                    "dst": dst,
                    "verb": "calls",
                    "verb_label": "calls",
                    "via": dst,
                    "via_kind": "script" if dst.startswith("entity:script.") else "automation",
                }
            )
    for dst_id, other in profiles.items():
        if nodes.get(dst_id, {}).get("kind") != "automation":
            continue
        for trigger in other.get("triggers") or []:
            if trigger.get("kind") == "event":
                event_type = trigger.get("event_type") or ""
                if event_type and event_type in fires:
                    hops.append(
                        {
                            "dst": dst_id,
                            "verb": "fires",
                            "verb_label": "fires",
                            "via": f"event:{event_type}",
                            "via_kind": "event",
                            "event_type": event_type,
                        }
                    )
                continue
            for write in writes:
                watched = _watched_ids(trigger, groups)
                probe = dict(trigger)
                probe["entity_ids"] = list(watched)
                if write_can_satisfy(write, probe):
                    hops.append(
                        {
                            "dst": dst_id,
                            "verb": "writes",
                            "verb_label": _write_label(write),
                            "via": _entity_node(write["entity_id"]),
                            "via_kind": (nodes.get(_entity_node(write["entity_id"])) or {}).get("kind") or "entity",
                            "write": write,
                            "trigger": trigger,
                        }
                    )
                    break
    return _dedupe_hops(hops)


def _expand_writes(writes: list[dict], profiles: dict, nodes: dict, groups: dict) -> list[dict]:
    found = []
    seen = set()
    queue = list(writes)
    while queue:
        write = queue.pop()
        entity_id = (write.get("entity_id") or "").lower()
        key = (entity_id, write.get("polarity"), write.get("service"), write.get("state"))
        if not entity_id or key in seen:
            continue
        seen.add(key)
        found.append(write)
        node_id = _entity_node(entity_id)
        node = nodes.get(node_id) or {}
        if node.get("kind") == "scene" or write.get("polarity") == "scene":
            scene = profiles.get(node_id) or {}
            for nested in scene.get("writes") or []:
                queue.append(nested)
        for related in groups.get(node_id, ()):
            related_id = related.split(":", 1)[-1]
            queue.append(
                {
                    "entity_id": related_id,
                    "service": write.get("service") or "",
                    "polarity": write.get("polarity") or "unknown",
                    "state": write.get("state"),
                }
            )
    return found


def _watched_ids(trigger: dict, groups: dict) -> set[str]:
    watched = set()
    for entity_id in trigger.get("entity_ids") or []:
        if not isinstance(entity_id, str):
            continue
        lowered = entity_id.lower()
        watched.add(lowered)
        for related in groups.get(_entity_node(lowered), ()):
            watched.add(related.split(":", 1)[-1])
    return watched


def _elementary_cycles(adj: dict[str, list[dict]]) -> list[tuple[list[str], list[dict]]]:
    """Each directed cycle once, starting at its smallest actor id."""
    found: list[tuple[list[str], list[dict]]] = []
    seen: set[tuple[str, ...]] = set()
    starts = sorted(adj)

    def record(path: list[str], hops: list[dict]) -> None:
        rotated_ids, rotated_hops = _canonical(path, hops)
        key = tuple(rotated_ids)
        if key in seen:
            return
        seen.add(key)
        found.append((rotated_ids, rotated_hops))

    def dfs(start: str, current: str, path: list[str], hops: list[dict], visiting: set[str]) -> None:
        if len(path) > _MAX_DEPTH:
            return
        for hop in adj.get(current, []):
            nxt = hop["dst"]
            if nxt == start:
                record(path, hops + [hop])
                continue
            if nxt in visiting or nxt < start:
                continue
            visiting.add(nxt)
            path.append(nxt)
            hops.append(hop)
            dfs(start, nxt, path, hops, visiting)
            hops.pop()
            path.pop()
            visiting.remove(nxt)

    for start in starts:
        dfs(start, start, [start], [], {start})
    return found


def _canonical(path: list[str], hops: list[dict]) -> tuple[list[str], list[dict]]:
    if not path:
        return path, hops
    index = min(range(len(path)), key=lambda i: path[i])
    return path[index:] + path[:index], hops[index:] + hops[:index]


def _present_cycle(actor_ids: list[str], hops: list[dict], nodes: dict, profiles: dict) -> dict | None:
    if not actor_ids or len(actor_ids) != len(hops):
        return None
    actors = [_brief(nodes.get(actor_id) or {"node_id": actor_id, "kind": "automation", "name": actor_id}) for actor_id in actor_ids]
    chain = []
    for index, actor_id in enumerate(actor_ids):
        hop = hops[index]
        src = nodes.get(actor_id) or {"node_id": actor_id, "name": actor_id, "kind": "automation"}
        dst = nodes.get(hop["dst"]) or {"node_id": hop["dst"], "name": hop["dst"], "kind": "automation"}
        via_id = hop.get("via")
        via = None
        if via_id and via_id != hop["dst"]:
            via = nodes.get(via_id)
            if via is None and isinstance(via_id, str) and via_id.startswith("event:"):
                via = {"node_id": via_id, "kind": "event", "name": via_id.split(":", 1)[-1], "present": True}
            if via is None and isinstance(via_id, str) and via_id.startswith("entity:"):
                via = {"node_id": via_id, "kind": "entity", "name": via_id.split(":", 1)[-1], "present": True}
        if via:
            chain.append(
                {
                    "from": _brief(src),
                    "verb": hop["verb"],
                    "verb_label": hop["verb_label"],
                    "to": _brief(via),
                    "intermediate": True,
                }
            )
            trigger_label = "triggers" if (nodes.get(hop["dst"]) or {}).get("kind") == "automation" else "continues"
            chain.append(
                {
                    "from": _brief(via),
                    "verb": "triggers",
                    "verb_label": trigger_label,
                    "to": _brief(dst),
                }
            )
        else:
            chain.append(
                {
                    "from": _brief(src),
                    "verb": hop["verb"],
                    "verb_label": hop["verb_label"],
                    "to": _brief(dst),
                }
            )
    guards = [_guard(nodes.get(actor_id), profiles.get(actor_id) or {}) for actor_id in actor_ids]
    severity = _severity(guards)
    names = [actor["name"] for actor in actors]
    summary = " → ".join(names + [names[0]])
    digest = hashlib.sha1("|".join(actor_ids).encode()).hexdigest()[:12]
    return {
        "id": f"loop:{digest}",
        "severity": severity,
        "severity_label": _SEVERITY_LABEL[severity],
        "summary": summary,
        "actors": actors,
        "chain": chain,
        "guards": guards,
        "length": len(actor_ids),
    }


def _guard(node: dict | None, profile: dict) -> dict:
    node = node or {}
    kind = node.get("kind") or profile.get("kind") or ""
    state = node.get("state_summary") or ""
    disabled = kind == "automation" and state in {"off", "disabled"}
    mode = profile.get("mode") or ("single" if kind in {"automation", "script"} else "")
    notes = []
    if disabled:
        notes.append("disabled")
    if mode:
        notes.append(f"mode {mode}")
    if profile.get("conditions"):
        notes.append("has conditions")
    if profile.get("delay"):
        notes.append("has a delay")
    if profile.get("wait"):
        notes.append("waits")
    if profile.get("trigger_for"):
        notes.append("trigger holds for a duration")
    return {
        "node": _brief(node) if node.get("node_id") else None,
        "kind": kind,
        "mode": mode,
        "disabled": disabled,
        "conditions": bool(profile.get("conditions")),
        "delay": bool(profile.get("delay")),
        "wait": bool(profile.get("wait")),
        "trigger_for": bool(profile.get("trigger_for")),
        "notes": notes,
    }


def _severity(guards: list[dict]) -> str:
    autos = [item for item in guards if item.get("kind") == "automation"]
    if autos and all(item.get("disabled") for item in autos):
        return "inactive"
    if any(item.get("disabled") for item in autos):
        return "low"
    risky_mode = any((item.get("mode") or "single") in {"restart", "queued", "parallel"} for item in autos)
    all_guarded = bool(autos) and all(
        item.get("conditions") or item.get("delay") or item.get("wait") or item.get("trigger_for") for item in autos
    )
    if all_guarded:
        return "medium"
    if risky_mode:
        return "high"
    if autos and all((item.get("mode") or "single") == "single" for item in autos):
        # Mode single stops a re-entry while a run is still going, but a
        # finished run can still be retriggered by the next hop.
        return "medium" if any(item.get("conditions") or item.get("delay") for item in autos) else "high"
    return "high"


def _write_label(write: dict) -> str:
    polarity = write.get("polarity")
    if polarity == "on":
        return "turns on"
    if polarity == "off":
        return "turns off"
    if polarity == "toggle":
        return "toggles"
    if polarity == "scene":
        return "activates"
    if polarity == "set":
        state = write.get("state")
        return f"sets to {state}" if state else "sets"
    return "writes"


def _dedupe_hops(hops: list[dict]) -> list[dict]:
    seen = set()
    found = []
    for hop in hops:
        key = (hop["dst"], hop["verb"], hop.get("via"))
        if key in seen:
            continue
        seen.add(key)
        found.append(hop)
    return found


def _entity_node(entity_id: str) -> str:
    if entity_id.startswith("entity:") or entity_id.startswith("event:"):
        return entity_id
    return f"entity:{entity_id}"


def _brief(node: dict) -> dict:
    return {
        "node_id": node.get("node_id"),
        "kind": node.get("kind"),
        "name": node.get("name") or node.get("node_id"),
        "domain": node.get("domain"),
        "platform": node.get("platform"),
        "state_summary": node.get("state_summary"),
        "present": bool(node.get("present", True)),
    }
