# Changelog

## 1.1.0 - 2026-12-19

- Physical devices group one or more Home Assistant device records that are the same piece of hardware. Domino suggests a group when records share a MAC address or another hardware identifier already stored from the device registry. You can accept or dismiss a suggestion, link or unlink records, rename the physical device, and split a group back out.
- Groupings, names and purchase notes survive a refresh. A missing HA device stays on the physical device as not in the latest refresh. A new record with the same hardware id is suggested for the existing group.
- What breaks on a physical device, or on an HA device that belongs to one, walks the combined blast radius and puts the physical device at the top.
- Purchase and warranty notes live on the physical device, so two HA records for one piece of hardware share one record. Existing per-device notes are copied across when the records are grouped.
- Overview has a Physical devices tile. Search, Inventory and the Physical page list the groups and the HA records inside them.
- What breaks and What changed show the parent device name beside an entity. The Since field and Show button on What changed no longer overlap at tablet widths.
- Circular-trigger detection. Domino walks writes, script calls, scenes, groups and custom events, skips hops that cannot fire the next trigger (for example `turn_off` against `to: on`), and reports each cycle once with its chain, mode, conditions, delays and disabled status.
- Print / Save as PDF. What breaks, item pages, loop pages and the loops overview open a point-in-time printable report at `/print/impact`, `/print/loop` and `/print/loops`. Each printed page has a three-part footer: the generated date and time, `Domino v1.1.0`, and `Page X of Y`. A physical device is shown at the top when the target is that hardware or belongs to it, with grouped HA records and purchase notes. Parent device names sit beside generic entity names. Each affected row has a tick box, and the page ends with a notes box. The report is black on white, hides the app chrome, and is served as its own page with an Ingress `<base>` so Home Assistant can print it or save it as a PDF.
- Printable device inventory. Inventory and Physical devices open `/print/inventory`, grouped by area, with physical hardware, grouped HA records, standalone devices, and purchase or warranty notes. When an area table continues onto the next page, that page repeats the area name with "(continued)".
- Print reports keep device cards, checklist rows, chain rows and the notes box on one page, and later pages reprint a continuation header. Column headers repeat when a table spans pages.
- Printout timestamps use the Home Assistant install timezone from `/api/config`. Only `time_zone` is stored. Location fields are not kept. `tzdata` is installed so those zones resolve.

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
