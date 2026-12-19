"""Server-rendered printable reports.

These pages are a full document of their own, so Home Assistant Ingress can
print or save them as PDF without the sidebar UI and without relying on
window.print() inside the hash-routed app.
"""

from __future__ import annotations

from html import escape
from urllib.parse import quote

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
    generated = format_stamp(report.get("generated_at") or "")
    body = [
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
    return _document(title, base, "\n".join(part for part in body if part), generated=generated)


def render_missing(message: str, *, base: str, version: str = "", generated_at: str = "") -> str:
    generated = format_stamp(generated_at)
    body = (
        _footer_source(generated, version)
        + _toolbar("#/")
        + '<article class="report"><header class="report-header">'
        + '<p class="brand">Domino</p><h1>Report not found</h1>'
        + f"<p>{escape(message)}</p></header></article>"
    )
    return _document("Report not found · Domino", base, body, generated=generated)


def _footer_source(generated: str, version: str) -> str:
    version_label = f"Domino v{version}" if version else "Domino"
    return (
        '  <div class="print-footer-source" aria-hidden="true">'
        f'<span class="print-footer-generated">{escape(generated)}</span>'
        f'<span class="print-footer-version">{escape(version_label)}</span>'
        "</div>\n"
    )


def footer_css(generated: str, version: str) -> str:
    """Fill the left and centre @page margin boxes for this report."""
    version_label = f"Domino v{version}" if version else "Domino"
    return (
        "@page {\n"
        f"  @bottom-left {{ content: {_css_string(generated)}; }}\n"
        f"  @bottom-center {{ content: {_css_string(version_label)}; }}\n"
        "}\n"
    )


def footer_css_href(generated: str) -> str:
    return "print/footer.css?generated=" + quote(generated, safe="")


def _css_string(value: str) -> str:
    cleaned = (value or "").replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ").replace("\r", "")
    return f'"{cleaned}"'


def _document(title: str, base: str, body: str, *, generated: str = "") -> str:
    footer_href = escape(footer_css_href(generated), quote=True)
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
    <p class="toolbar-note">This page is a point-in-time report. Use the browser print dialog to print it or save it as a PDF. It works inside Home Assistant Ingress because it is a page of its own.</p>
  </div>
"""


def _header(report: dict, *, demo_name: str, privacy: bool) -> str:
    target = report.get("target") or {}
    physical = report.get("physical") or {}
    name = physical.get("name") or target.get("display_name") or target.get("name") or ""
    kind = physical.get("kind_label") or target.get("kind_label") or ""
    bits = [
        f"Generated {escape(format_stamp(report.get('generated_at') or ''))}",
    ]
    if report.get("snapshot_at"):
        bits.append(f"Map snapshot {escape(format_stamp(report['snapshot_at']))}")
    if report.get("ha_version"):
        bits.append(f"Home Assistant {escape(str(report['ha_version']))}")
    if demo_name:
        bits.append(escape(demo_name) + " demo")
    if privacy:
        bits.append("Share mode is on")
    severity = ""
    if report.get("severity_label"):
        severity = f'<p class="severity">{escape(report["severity_label"])}</p>'
    return f"""    <header class="report-header">
      <p class="brand">Domino</p>
      <p class="kicker">Point-in-time impact report</p>
      <h1>{escape(report.get("title") or "Report")}</h1>
      <p class="target-line">{escape(name)}{(" · " + escape(kind)) if kind else ""}</p>
      {severity}
      <p class="stamp">{" · ".join(bit for bit in bits if bit)}</p>
      <p class="hint">Tick each box with a pen as you work. Names include the parent device so a line such as Battery stays unambiguous on paper.</p>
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
    return f"""    <section class="block">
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
    return f"""    <section class="block">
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
        return f"""    <section class="block">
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
        rows.append(
            f'<li class="check-row"><span class="box" aria-hidden="true">{box}</span>'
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
    return '<dl class="facts">' + "".join(rows) + "</dl>"


def _fact_row(label: str, value: str) -> str:
    return f"<dt>{escape(label)}</dt><dd>{escape(value)}</dd>"
