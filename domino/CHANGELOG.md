# Changelog

## Unreleased

- What-if simulator for adding, swapping, or upgrading a device or its entities, including remapping needs and optional Home Assistant replacement steps for a physical device.
- Refresh no longer fails when a configured integration depends on another configured integration that sorts later.
- What-if swap and upgrade pickers list physical hardware only, including parent devices for channels, sensors, and other child records. Same-hardware records across integrations are listed once. Disabled duplicates are left out, and a disabled part name still finds the parent.
- What-if swap and upgrade suggest replacement hardware of the same type with no references found. The replacement search stays available.

## 1.1.3 - 2026-12-19

- Short pill columns on aligned tables shrink to fit, so names keep the remaining width. Search and the other list pages use those tables.
- What changed uses aligned Kind, Item, and Change tables. Routine live sensor value ticks are hidden until you choose to show them.
- MCP is capitalized, and a rename is skipped when the names match after HTML entities are decoded.

## 1.1.2 - 2026-12-19

- Header search is slimmer, and the section links stay on one desktop row with Refresh still visible.
- Health, findings, loops, and unused lists use aligned tables with the status pill in the first column.
- Search and Inventory hide disabled devices until you ask to see them. Inventory can group by area. HomeKit Bridge records are listed as services and software. Retired records can be dismissed.
- Printed inventory headings include a device count, and column headers repeat after a page break.
- Names decode HTML entities, and lowercase integration slugs are shown with a readable title.

## 1.1.1 - 2026-12-19

- Printable reports use landscape pages. Inventory tables keep headings with their rows, and "(continued)" is not printed on the first fragment of a table. Loop checklist boxes stay beside multi-line titles.
- The print page notes that the Home Assistant Companion App may block printing, and that a regular browser can print or save as PDF.
- Physical-device counts use the same terms everywhere: physical devices, grouped hardware, and standalone HA devices. Services, software, and records missing from the latest refresh are counted separately.
- Child devices nest under their parent in Inventory and in the printed inventory. Repeated manufacturer names are collapsed. Quoted names render normally.
- Findings, Changes, and Search show parent device and integration context. Updated rows name the fields that changed.
- Settings add daily, weekly, monthly, or manual refresh, and snapshot retention with Trim now.

## 1.1.0 - 2026-12-19

- Physical devices group HA device records that are the same hardware, with suggestions from MAC addresses and other registry identifiers, and with What breaks walking the combined blast radius.
- Purchase and warranty notes sit on the physical device. The overview tile counts physical hardware.
- Circular-trigger detection. Domino walks writes, script calls, scenes, groups and custom events, skips hops that cannot fire the next trigger (for example `turn_off` against `to: on`), and reports each cycle once with its chain, severity, mode, conditions, delays and disabled status.
- Print / Save as PDF impact and loop reports at `/print/impact`, `/print/loop` and `/print/loops`. A dedicated printable page lists the physical device first when there is one, the blast radius with tick boxes, parent names beside generic entities, and a notes box. Each printed page has a three-part footer: the generated date and time, `Domino v1.1.0`, and `Page X of Y`. The page is black on white, uses an Ingress `<base>`, and works inside Ingress.
- Printable device inventory at `/print/inventory`, grouped by area, with physical hardware, standalone HA devices and warranty details. Continuation pages reprint a running header, and items stay intact across page breaks. An area table that continues onto the next page repeats the area name with "(continued)".
- Printout timestamps use the Home Assistant install timezone. Discovery stores `time_zone` from `/api/config` and does not keep location fields. `tzdata` is installed so those zones resolve.

## 1.0.0

Domino for Home Assistant. The sidebar title is Domino. The add-on slug is `domino`. The proposed public repository name is `ha-domino`. This draft is not published.

- The cascade: what a device, script, or automation takes with it, including script calls and events other automations listen for, out to the end of the chain.
- A nightly diff of what changed.
- Purchase and warranty notes, with CSV import and export.
- Share mode masks IP addresses, MAC addresses, BSSIDs and serial numbers, including inside names, entity ids, paths and states. A product code such as `M2-b7060e` or `03A52B` is left as written, and so is a `dynamic:` reference id.
- Runs on its own. Spook is not required.
- The database file is still `/data/system-map.db`. A 0.1.0 database from `local_ha_system_map` opens unchanged. A new slug is a new app, so that file has to be copied. See the README.

## 0.1.0

- First prototype, under the name HA System Map, slug `ha_system_map`.
- Read-only discovery of devices, entities, areas, floors, labels, integrations, automations, scripts, scenes, helpers, dashboards and installed apps.
- Template and dashboard references, impact and “everything involved” views, and a changes list.
- Optional purchase and warranty notes, with CSV import and export.
- Share mode masks IP addresses, MAC addresses and serial numbers.
- Standalone mode talks to any Home Assistant URL with a long-lived token and can print a counts-only refresh.
- A refresh accepts entity registries larger than 1 MiB, links time-trigger and media-player group targets, and keeps arithmetic, service names, card-mod CSS, and dashboard navigation out of the dependency chain.
- Templates inside card-mod styles are read, and style text with no template is ignored. A quoted fragment is an entity only when it exists, or when it is passed to a state check or an entity field. A condition step in an action sequence is a check. Button-card `[[[ ]]]` scripts are scanned. What breaks follows use and display links to the end of the chain, and still lists pure navigation separately.
- Dashboard `perform_action` is read the same way as `service`. A card that is only shown under a visibility condition still counts as shown, and the condition is an extra check. Navigation-only pages are followed for several hops, with the hop count and the path kept separate from what breaks.
- Labels from the label registry are stored on devices and entities, with a label you can open from search. A device or entity carrying a label in `expected_offline_labels` (default `occasional`) is expected offline. Health and Findings keep those in their own collapsed section, and an entity inherits the label from its device.
- A config entry whose source is `ignore` is an ignored discovery. It stays out of Findings and the overview attention list, and is listed under Ignored discoveries. An ignored entry does not mark its integration as failed.
- Share mode masks IP and MAC addresses that appear inside device names, config entry titles, and entity names. The ordinary display is unchanged.
- Share mode replaces each IP address and MAC address with a stable stand-in in entity ids, paths, states, attributes, search results and CSV export. A 6-hex fragment after `_` or `-` is included. The stored graph keeps the real ids, and share mode off leaves the display unchanged.
- An entity named in a card, badge, section or view visibility condition is a check from that view, including nested and/or/not conditions and entity ids used as a state or numeric threshold. Displayed entities stay shown on the view.
