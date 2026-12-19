"""Server-rendered printable reports.

These pages are a full document of their own, so Home Assistant Ingress can
print or save them as PDF without the sidebar UI and without relying on
window.print() inside the hash-routed app.
"""

from __future__ import annotations

from html import escape
from urllib.parse import quote

from .display import area_heading, decode_text, format_integration_list
from .reports import format_stamp


def render_report(
    report: dict,
    *,
    base: str,
    demo_name: str = "",
    privacy: bool = False,
    version: str = "",
) -> str:
    title = report.get("heading") or report.get("title") or "Domino report"
    back = report.get("back_hash") or "#/"
    tz_name = report.get("ha_time_zone") or ""
    generated = format_stamp(report.get("generated_at") or "", tz_name=tz_name)
    left, right = continuation_headers(report, demo_name=demo_name)
    if report.get("kind") == "inventory":
        body_parts = [
            _footer_source(generated, version),
            _toolbar(back),
            '<article class="report">',
            _header(report, demo_name=demo_name, privacy=privacy),
            _inventory_counts(report),
            *[_inventory_area(area) for area in report.get("areas") or []],
            _inventory_extra("Services and software", report.get("services") or []),
            _inventory_extra("Not in the latest refresh", report.get("stale") or []),
            _notes(),
            "</article>",
        ]
    else:
        body_parts = [
            _footer_source(generated, version),
            _toolbar(back),
            '<article class="report">',
            _header(report, demo_name=demo_name, privacy=privacy),
            _physical(report.get("physical")),
            _target(report),
            _purchase(report.get("purchase"), physical=bool(report.get("physical"))),
            _subject(report.get("subject")),
            _summary(report.get("summary") or ""),
            *[_section(section) for section in report.get("sections") or []],
            _notes(),
            "</article>",
        ]
    return _document(
        title,
        base,
        "\n".join(part for part in body_parts if part),
        generated=generated,
        continuation_left=left,
        continuation_right=right,
    )


def render_missing(
    message: str,
    *,
    base: str,
    version: str = "",
    generated_at: str = "",
    tz_name: str = "",
) -> str:
    generated = format_stamp(generated_at, tz_name=tz_name)
    body = (
        _footer_source(generated, version)
        + _toolbar("#/")
        + '<article class="report"><header class="report-header">'
        + '<p class="brand">Domino</p><h1>Report not found</h1>'
        + f"<p>{escape(message)}</p></header></article>"
    )
    return _document("Report not found · Domino", base, body, generated=generated)


def continuation_headers(report: dict, *, demo_name: str = "") -> tuple[str, str]:
    kind = report.get("kind") or ""
    left = (report.get("continuation_left") or "").strip()
    right = (report.get("continuation_right") or "").strip()
    if kind == "inventory":
        left = left or "Device Inventory"
        if demo_name:
            right = f"{demo_name} demo (continued)"
        else:
            right = right or "Device inventory (continued)"
        return left, right
    if kind == "loops":
        left = left or "Circular trigger loops"
        if demo_name:
            right = f"{demo_name} demo (continued)"
        else:
            right = right or "Loops (continued)"
        return left, right
    if not left:
        physical = report.get("physical") or {}
        target = report.get("target") or {}
        name = physical.get("name") or target.get("display_name") or target.get("name") or ""
        kind_label = physical.get("kind_label") or target.get("kind_label") or ""
        left = f"{name} · {kind_label}" if name and kind_label else (name or kind_label)
    if not right:
        title = report.get("title") or "Report"
        if str(title).startswith("What breaks"):
            right = "What breaks (continued)"
        elif kind == "loop":
            right = "Circular trigger loop (continued)"
        else:
            right = f"{title} (continued)"
    return left, right


def _footer_source(generated: str, version: str) -> str:
    version_label = f"Domino v{version}" if version else "Domino"
    return (
        '  <div class="print-footer-source" aria-hidden="true">'
        f'<span class="print-footer-generated">{escape(generated)}</span>'
        f'<span class="print-footer-version">{escape(version_label)}</span>'
        "</div>\n"
    )


def footer_css(
    generated: str,
    version: str,
    *,
    continuation_left: str = "",
    continuation_right: str = "",
) -> str:
    """Fill the @page margin boxes for this report."""
    version_label = f"Domino v{version}" if version else "Domino"
    return (
        "@page {\n"
        "  size: landscape;\n"
        f"  @bottom-left {{ content: {_css_string(generated)}; }}\n"
        f"  @bottom-center {{ content: {_css_string(version_label)}; }}\n"
        f"  @top-left {{ content: {_css_string(continuation_left)}; }}\n"
        f"  @top-right {{ content: {_css_string(continuation_right)}; }}\n"
        "}\n"
        "@page :first {\n"
        "  @top-left { content: none; }\n"
        "  @top-right { content: none; }\n"
        "}\n"
    )


def footer_css_href(generated: str, *, continuation_left: str = "", continuation_right: str = "") -> str:
    query = "generated=" + quote(generated, safe="")
    if continuation_left:
        query += "&left=" + quote(continuation_left, safe="")
    if continuation_right:
        query += "&right=" + quote(continuation_right, safe="")
    return "print/footer.css?" + query


def _css_string(value: str) -> str:
    cleaned = (value or "").replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", "")
    return f'"{cleaned}"'


def _document(
    title: str,
    base: str,
    body: str,
    *,
    generated: str = "",
    continuation_left: str = "",
    continuation_right: str = "",
) -> str:
    footer_href = escape(
        footer_css_href(generated, continuation_left=continuation_left, continuation_right=continuation_right),
        quote=True,
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{escape(title)} · Domino</title>
  <base href="{escape(base, quote=True)}">
  <link rel="stylesheet" href="static/print.css">
  <link rel="stylesheet" href="{footer_href}">
</head>
<body class="print-report">
{body}
  <script src="static/print.js"></script>
</body>
</html>
"""


def _toolbar(back_hash: str) -> str:
    href = "./" + back_hash if back_hash.startswith("#") else back_hash
    return f"""  <div class="print-toolbar">
    <a href="{escape(href, quote=True)}">Back to the map</a>
    <button type="button" id="print-now">Print / Save as PDF</button>
    <p class="toolbar-note">This page is a point-in-time report. Use the browser print dialog to print it or save it as a PDF. It works inside Home Assistant Ingress because it is a page of its own. If printing does not open inside the Home Assistant Companion App, open Domino in a regular browser (Safari, Chrome, or Firefox) to print or save as PDF.</p>
  </div>
"""


def _header(report: dict, *, demo_name: str, privacy: bool) -> str:
    target = report.get("target") or {}
    physical = report.get("physical") or {}
    name = physical.get("name") or target.get("display_name") or target.get("name") or ""
    kind = physical.get("kind_label") or target.get("kind_label") or ""
    tz_name = report.get("ha_time_zone") or ""
    bits = [
        f"Generated {escape(format_stamp(report.get('generated_at') or '', tz_name=tz_name))}",
    ]
    if report.get("snapshot_at"):
        bits.append(f"Map snapshot {escape(format_stamp(report['snapshot_at'], tz_name=tz_name))}")
    if report.get("ha_version"):
        bits.append(f"Home Assistant {escape(str(report['ha_version']))}")
    if demo_name:
        bits.append(escape(demo_name) + " demo")
    if privacy:
        bits.append("Share mode is on")
    severity = ""
    if report.get("severity_label"):
        severity = f'<p class="severity">{escape(report["severity_label"])}</p>'
    kicker = report.get("kicker") or "Point-in-time impact report"
    hint = report.get("hint")
    if hint is None:
        hint = "Tick each box with a pen as you work. Names include the parent device so a line such as Battery stays unambiguous on paper."
    hint_html = f'<p class="hint">{escape(hint)}</p>' if hint else ""
    target_line = ""
    if report.get("kind") != "inventory":
        target_line = f'<p class="target-line">{escape(name)}{(" · " + escape(kind)) if kind else ""}</p>'
    return f"""    <header class="report-header">
      <p class="brand">Domino</p>
      <p class="kicker">{escape(kicker)}</p>
      <h1>{escape(report.get("title") or "Report")}</h1>
      {target_line}
      {severity}
      <p class="stamp">{" · ".join(bit for bit in bits if bit)}</p>
      {hint_html}
    </header>
"""


def _physical(physical: dict | None) -> str:
    if not physical:
        return ""
    facts = [
        ("Area", physical.get("area")),
        ("Manufacturer", physical.get("manufacturer")),
        ("Model", physical.get("model")),
        ("HA device records", str(physical.get("member_count") or len(physical.get("members") or []))),
    ]
    members = physical.get("members") or []
    member_html = _checklist(members) if members else "<p class=\"empty\">No HA device records are grouped on this hardware.</p>"
    return f"""    <section class="block physical-block">
      <h2>Physical device</h2>
      <p class="lede">This hardware sits at the top of the report. Everything below is the blast radius under it.</p>
      <p class="physical-name">{escape(physical.get("name") or "")}</p>
      {_facts(facts)}
      <h3>Grouped HA device records</h3>
      {member_html}
    </section>
"""


def _target(report: dict) -> str:
    target = report.get("target") or {}
    physical = report.get("physical") or {}
    if not target:
        return ""
    if physical and target.get("node_id") == physical.get("node_id"):
        return ""
    if report.get("kind") in {"loops"}:
        return ""
    facts = [
        ("Kind", target.get("kind_label")),
        ("State", target.get("state")),
        ("Area", target.get("area")),
        ("Manufacturer", target.get("manufacturer")),
        ("Model", target.get("model")),
        ("Parent device", target.get("physical_name") or target.get("device_name")),
        ("Domain", target.get("domain")),
    ]
    heading = "Report target" if physical else "Device" if target.get("kind") in {"device", "physical_device"} else "Report target"
    return f"""    <section class="block meta-block">
      <h2>{escape(heading)}</h2>
      <p class="physical-name">{escape(target.get("display_name") or target.get("name") or "")}</p>
      {_facts(facts)}
    </section>
"""


def _purchase(purchase: dict | None, *, physical: bool) -> str:
    if not purchase:
        return ""
    facts = [
        ("Purchased", purchase.get("purchase_date")),
        ("Store", purchase.get("store")),
        ("Order", purchase.get("order_number")),
        ("Price", purchase.get("price")),
        ("Warranty ends", purchase.get("warranty_end")),
        ("Warranty", purchase.get("warranty_state")),
        ("Notes", purchase.get("notes")),
    ]
    heading = "Purchase and warranty"
    return f"""    <section class="block meta-block">
      <h2>{heading}</h2>
      {_facts(facts)}
    </section>
"""


def _subject(subject: dict | None) -> str:
    if not subject:
        return ""
    if subject.get("kind") == "loop":
        facts = [
            ("Severity", subject.get("severity_label")),
            ("Steps", str(subject.get("length") or "")),
        ]
        return f"""    <section class="block meta-block">
      <h2>Loop</h2>
      {_facts(facts)}
    </section>
"""
    if subject.get("kind") == "loops":
        return ""
    groups = subject.get("groups") or []
    if not groups and not subject.get("summary"):
        return ""
    parts = [
        '    <section class="block">',
        f'      <h2>What {escape(subject.get("name") or "this")} uses</h2>',
    ]
    if subject.get("summary"):
        parts.append(f'      <p class="lede">{escape(subject["summary"])}</p>')
    meta = []
    if subject.get("state"):
        meta.append(("State", subject.get("state")))
    if subject.get("mode"):
        meta.append(("Mode", subject.get("mode")))
    if meta:
        parts.append(_facts(meta))
    for group in groups:
        parts.append(f'      <h3>{escape(group.get("heading") or "")}</h3>')
        parts.append(_checklist(group.get("items") or []))
    parts.append("    </section>")
    return "\n".join(parts)


def _summary(text: str) -> str:
    if not text:
        return ""
    return f'    <p class="summary">{escape(text)}</p>\n'


def _section(section: dict) -> str:
    items = section.get("items") or []
    note = section.get("note") or ""
    heading = section.get("heading") or ""
    body = _checklist(items) if items else '<p class="empty">None.</p>'
    note_html = f'<p class="lede">{escape(note)}</p>' if note else ""
    return f"""    <section class="block">
      <h2>{escape(heading)} <span class="count">{len(items)}</span></h2>
      {note_html}
      {body}
    </section>
"""


def _notes() -> str:
    lines = "".join('<div class="notes-line"></div>' for _ in range(6))
    return f"""    <section class="block notes">
      <h2>Notes</h2>
      <div class="notes-box">{lines}</div>
    </section>
"""


def _checklist(items: list[dict]) -> str:
    rows = []
    for item in items:
        label = item.get("display_name") or item.get("name") or ""
        meta = []
        if item.get("kind_label") and item.get("kind") != "step":
            meta.append(item["kind_label"])
        if item.get("how"):
            meta.append(item["how"])
        if item.get("state") and item.get("kind") not in {"loop", "step"}:
            meta.append(item["state"])
        if item.get("present") is False:
            meta.append("not in the latest refresh")
        if item.get("detail"):
            meta.append(item["detail"])
        if item.get("confidence_label") and item.get("confidence") not in {"", "explicit"}:
            meta.append(item["confidence_label"])
        box = "☐" if item.get("checkbox", True) else ""
        extra = f'<span class="item-meta">{escape(" · ".join(meta))}</span>' if meta else ""
        row_class = "check-row chain-row" if item.get("kind") == "step" else "check-row"
        rows.append(
            f'<li class="{row_class}"><span class="box" aria-hidden="true">{box}</span>'
            f'<span class="item-name">{escape(label)}</span>{extra}</li>'
        )
    return '<ul class="checklist">' + "".join(rows) + "</ul>"


def _facts(pairs: list[tuple[str, object]]) -> str:
    rows = []
    for label, value in pairs:
        text = "" if value is None else str(value).strip()
        if not text:
            continue
        rows.append(_fact_row(label, text))
    if not rows:
        return ""
    return '<dl class="facts meta-block">' + "".join(rows) + "</dl>"


def _fact_row(label: str, value: str) -> str:
    return f"<dt>{escape(label)}</dt><dd>{escape(value)}</dd>"


def _inventory_counts(report: dict) -> str:
    counts = report.get("counts") or {}
    warranty = counts.get("warranty") or {}
    facts = [
        ("Physical devices", counts.get("physical_devices")),
        ("Grouped hardware", counts.get("grouped_hardware")),
        ("Standalone HA devices", counts.get("standalone_ha_devices")),
        ("Services and software", counts.get("services") or ""),
        ("Not in the latest refresh", counts.get("stale") or ""),
        ("Areas", counts.get("areas")),
        ("No area", counts.get("unassigned") or ""),
        ("In warranty", warranty.get("ok") or ""),
        ("Ending within six months", warranty.get("soon") or ""),
        ("Expired", warranty.get("expired") or ""),
        ("No warranty recorded", warranty.get("none") or ""),
    ]
    return f"""    <section class="block inventory-summary meta-block">
      <h2>Summary</h2>
      {_facts(facts)}
    </section>
"""


def _inventory_area(area: dict) -> str:
    name = decode_text(area.get("name") or "Unassigned")
    physical = area.get("physical") or []
    standalone = area.get("standalone") or []
    count = len(physical) + len(standalone)
    heading = area_heading(name, count)
    parts = [
        '    <section class="block area-block">',
        f'      <h2 class="area-name">{escape(heading)}</h2>',
    ]
    if physical:
        parts.append('      <h3>Physical devices</h3>')
        for item in physical:
            parts.append(_physical_card(item))
    if standalone:
        standalone_heading = f"{name} · Standalone HA devices" if physical else heading
        parts.append(_standalone_table(standalone, area_name=name, heading=standalone_heading, show_heading=bool(physical)))
    if not physical and not standalone:
        parts.append('      <p class="empty">None.</p>')
    parts.append("    </section>")
    return "\n".join(parts)


def _physical_card(item: dict) -> str:
    facts = [
        ("Manufacturer / model", item.get("manufacturer_model") or item.get("manufacturer") or item.get("model")),
        ("Integrations", item.get("integration")),
        ("HA device records", str(item.get("member_count") or len(item.get("members") or []))),
    ]
    members = item.get("members") or []
    member_html = ""
    if members:
        rows = []
        for member in members:
            bits = [
                format_integration_list(member.get("integration") or ""),
                decode_text(member.get("manufacturer") or ""),
                decode_text(member.get("model") or ""),
            ]
            extra = " · ".join(bit for bit in bits if bit)
            missing = "" if member.get("present", True) else " · not in the latest refresh"
            rows.append(
                f'<li class="member-row"><span class="item-name">{escape(decode_text(member.get("name") or ""))}</span>'
                f'<span class="item-meta">{escape(extra + missing)}</span></li>'
            )
        member_html = '<ul class="member-list">' + "".join(rows) + "</ul>"
    purchase = _purchase_facts(item)
    removed = "" if item.get("present", True) else ' <span class="item-meta">not in the latest refresh</span>'
    return f"""      <article class="device-card">
        <p class="physical-name">{escape(decode_text(item.get("name") or ""))}{removed}</p>
        <p class="item-meta">Physical device</p>
        {_facts(facts)}
        {member_html}
        {purchase}
      </article>
"""


def _standalone_table(
    items: list[dict],
    *,
    area_name: str,
    heading: str | None = None,
    show_heading: bool = True,
) -> str:
    rows = []
    for item in items:
        model = item.get("manufacturer_model") or " ".join(
            bit for bit in (decode_text(item.get("manufacturer") or ""), decode_text(item.get("model") or "")) if bit
        )
        purchase = _purchase_line(item)
        removed = "" if item.get("present", True) else " · not in the latest refresh"
        depth = int(item.get("depth") or 0)
        prefix = "↳ " if depth else ""
        rows.append(
            f'<tr class="inventory-row depth-{depth}">'
            f"<td>{escape(prefix + decode_text(item.get('name') or ''))}{escape(removed)}</td>"
            f"<td>{escape(decode_text(model))}</td>"
            f"<td>{escape(format_integration_list(item.get('integration') or ''))}</td>"
            f"<td>{escape(purchase)}</td>"
            "</tr>"
        )
    title = heading or area_heading(area_name, len(items))
    heading_html = f'<h3 class="standalone-heading">{escape(title)}</h3>' if show_heading else ""
    return (
        heading_html
        + '<table class="inventory-table">'
        "<thead>"
        f'<tr class="area-continued-head"><th colspan="4">{escape(title)}</th></tr>'
        "<tr>"
        "<th>Device</th><th>Manufacturer / model</th><th>Integration</th><th>Purchase and warranty</th>"
        "</tr></thead>"
        "<tbody>" + "".join(rows) + "</tbody></table>"
    )


def _inventory_extra(heading: str, items: list[dict]) -> str:
    if not items:
        return ""
    title = area_heading(heading, len(items))
    return (
        '    <section class="block area-block">'
        f'      <h2 class="area-name">{escape(title)}</h2>'
        + _standalone_table(items, area_name=heading, heading=title, show_heading=False)
        + "    </section>"
    )


def _purchase_facts(item: dict) -> str:
    facts = [
        ("Purchased", item.get("purchase_date")),
        ("Store", item.get("store")),
        ("Order", item.get("order_number")),
        ("Price", item.get("price")),
        ("Warranty ends", item.get("warranty_end")),
        ("Warranty", item.get("warranty_label") or item.get("warranty_state")),
        ("Notes", item.get("notes")),
    ]
    html = _facts(facts)
    if not html:
        return ""
    return '<div class="purchase-block">' + html + "</div>"


def _purchase_line(item: dict) -> str:
    bits = []
    if item.get("purchase_date"):
        bits.append(f"Purchased {item['purchase_date']}")
    if item.get("store"):
        bits.append(item["store"])
    if item.get("order_number"):
        bits.append(item["order_number"])
    if item.get("price"):
        bits.append(item["price"])
    if item.get("warranty_end"):
        label = item.get("warranty_label") or item.get("warranty_state") or ""
        warranty = f"Warranty {item['warranty_end']}"
        if label:
            warranty += f" ({label})"
        bits.append(warranty)
    if item.get("notes"):
        bits.append(item["notes"])
    return " · ".join(bits)
