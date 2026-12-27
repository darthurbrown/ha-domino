# Domino

Domino shows you what falls over.

It reads your Home Assistant and follows the chain from a device, script, or automation through the things that depend on it, including script calls and events other automations listen for. It also looks for circular trigger loops, keeps an optional purchase and warranty note on each device, and keeps a nightly list of what changed.

It never calls a service, saves a configuration, or restarts anything. The Supervisor token, and a long-lived access token used in standalone mode, are not written to the database or to the log.

[Spook's X-ray](https://spook.boo/xray) draws the home: rooms and floors, what uses each device, hubs, Zigbee and UniFi paths, energy, problems, and tools for AI agents. Domino does not replace that, and it runs without Spook. Spook shows you your home. Domino shows you what falls over.

## Open it

After the app is started, it appears in the sidebar as **Domino**. Only administrators see it. There is no port on your network: it is served through ingress.

## Refresh

The map refreshes on the cadence in Settings: daily, weekly, monthly, or only when you press **Refresh**. The first refresh is a baseline. Later refreshes list what appeared, disappeared, became unavailable, or changed. What changed hides routine live sensor value ticks until you choose to show them. Snapshot retention defaults to 90 days and always keeps the latest snapshot.

## Loops

**Loops** lists circular trigger chains: an automation writes an entity, calls a script, or fires an event that leads back to an automation already in the chain. A write that cannot satisfy the next trigger, such as turning a light off when the other automation waits for `on`, is not counted. Each loop shows the chain, the severity, and guards such as mode, conditions, delays and disabled automations.

The time and share mode on the app configuration page are copied in the first time the database is created. After that, change them inside the app. They are stored with the map and survive a restart.

## Share mode

IP addresses, MAC addresses and serial numbers are shown by default. Turn on **Share mode** before you screenshot the map or export the CSV for someone else. Addresses written into names, entity ids, paths and states are masked too. A product code such as `M2-b7060e` or `03A52B` is left as written, and so is a `dynamic:` reference id. The real values stay in the database.

## Physical devices

A physical device is one piece of hardware. Home Assistant sometimes stores that hardware as more than one device record, for example a television on a local integration and again through HomeKit. Domino suggests a group when those records share a MAC address or another hardware identifier from the device registry. Open **Physical** to accept or dismiss a suggestion, or link records yourself. What breaks on the physical device, or on one of its HA records, shows the combined blast radius.

## What-if

**What-if** simulates adding, swapping, or upgrading a device or its entities. It shows the entity mapping, the automations, scripts, scenes, dashboards and other references that would be affected, and what would need remapping. Swap and upgrade choose physical hardware only. A grouped physical device is listed once. Records that share a MAC, serial, identifier value, or other hardware identity are listed once even before they are grouped. A shared hub serial prefix, such as a Victron system id, does not merge separate hardware. A record with no area folds in only when exactly one hardware cluster matches. A channel, sensor, or child record such as Grid L1 resolves to the parent hardware. A via-device record of the same hardware, such as a GX relay, a TV sensor, or a second integration record of the same meter, does the same. Disabled device records are not offered. Searching a disabled part name still finds the parent hardware. After the current hardware is chosen, Swap and Upgrade suggest other hardware of the same type with no references found. Same type means the main control entity is the same kind, ignoring configuration switches such as LED, auto-update, and auto-off. No references found means Domino's impact data lists no automation, script, scene, dashboard view, helper, or other reference, directly or further along the chain. The current hardware is not suggested. The replacement search stays below the suggestions, so any hardware can still be chosen. Include Home Assistant replacement steps to get a checklist for the physical device, including grouped HA records, what still points at the old entities, and what to remap. The simulation does not change Home Assistant.

## Print / Save as PDF

On What breaks, What-if, an item page, a loop, or the loops list, **Print / Save as PDF** opens a point-in-time report. The header has the generated time and the map snapshot time. If the target is a physical device, or belongs to one, that hardware is at the top with its area, manufacturer, model, grouped HA records and purchase notes. Affected rows have a tick box so you can cross them off on paper. Generic names such as Battery keep the parent device beside them. A notes box is at the bottom. The printable page is landscape, black on white, and does not include the sidebar, search or action buttons. It is a page of its own, so printing works inside the Home Assistant Ingress frame. Use the browser dialog to print or to save as PDF.

If printing does not open inside the Home Assistant Companion App, open Domino in a regular browser (Safari, Chrome, or Firefox) to print or save as PDF.

Inventory and Physical devices also open **Print / Save as PDF**. That report lists physical hardware and standalone HA devices by area, with manufacturer, model, integrations and purchase notes. Area headings read `Kitchen · 3 devices`. Child devices sit under the parent they connect through. Services and software, including HomeKit Bridge records, and records that are not in the latest refresh, are listed separately. Unassigned devices are last. Each printed page has the generated time, Domino version and page number. Later pages reprint a continuation header. If an area table continues onto the next page, that page repeats the area name with the column headers. Device cards, table rows and the notes box stay on one page.

Printout times use the Home Assistant timezone. Domino reads `time_zone` from `/api/config` during refresh and stores only that value.

## Purchase and warranty

Inventory can group the live list by area, hide disabled devices until you ask to see them, and dismiss records that are no longer in Home Assistant. On a device page, a physical device page, or on Inventory, you can record a purchase date, store, order number, price, warranty end and notes. Discovery never overwrites them. When HA records are grouped, the notes live on the physical device. Warranties that end within six months are highlighted, and expired ones are marked. Export and import those columns as CSV. A column you leave out of an import is kept. A blank cell clears that field.

## Upgrading from HA System Map 0.1.0

The slug changed from `ha_system_map` to `domino`. Home Assistant installs that as a new app, `local_domino`, with its own data directory. It does not move the old database.

The file name is still `system-map.db`. Copy it, and the `-wal` and `-shm` files if they are there, from the old app's data directory to the new one before you uninstall `local_ha_system_map`. Stop both apps while you copy. Domino opens that file as it is. Purchase notes and settings already in it are kept. The steps, including the host paths, are in the repository README.

## Standalone

On a machine that is not the Home Assistant host, set `HA_URL` to the Core address and `HA_TOKEN` to a long-lived access token, then run `python3 -m app`. The page is on `127.0.0.1:8099`. The token is not written to the database or the log. Installed apps are left out of that refresh. `python3 -m app refresh` prints counts only: kinds, template references, and unresolved references.

## What a refresh cannot see

- The template text inside a template helper or a YAML template sensor. Home Assistant does not return it. Templates inside automations, scripts, scenes and dashboard cards are read.
- Cards on a dashboard that Home Assistant generates for you, such as the Map dashboard.
- A Jinja expression that builds an entity id with `~` or `+`. That reference is marked dynamic and is not guessed.
- An event whose type is itself a template.
- Installed apps, when this program is not running under the Supervisor. Inside the app, listing them needs the Manager role. The default configuration asks for that role, which lowers the security score by one.
- Person and device-tracker locations. Those states are stored only as available or unavailable.
