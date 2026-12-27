# Domino for Home Assistant

![Built with Grok Bot](https://img.shields.io/badge/Built%20with-Grok%20Bot-111111?style=flat)

Domino shows you what falls over.

It is a read-only [Home Assistant app](https://contributors.home-assistant.io/apps/) (the name for add-ons since 2026.2). It discovers the devices, entities, areas, automations, scripts, scenes, helpers and dashboards in a Home Assistant, stores them as a graph, and follows that graph out to the end of the chain.

It runs in the sidebar as **Domino**, through ingress. It never calls a service, never saves configuration, and never restarts anything. It does not log or store the Home Assistant token.

[Spook's X-ray](https://spook.boo/xray), by Franck Nijhof, already shows the home: rooms and floors, what uses each device (including templates and dashboards), devices behind a hub, Zigbee and UniFi paths, energy, problems, and tools for AI agents. Domino is a companion to that, and it runs without Spook. Spook shows you your home. Domino shows you what falls over.

What Domino adds:

- A what-if simulator. Add, swap, or upgrade a device or its entities and see what would be affected and what would need remapping, without changing Home Assistant.
- The full cascade. A script call, and an event that script fires which another automation listens for, are followed to the end of the chain.
- A nightly diff of what changed.
- Purchase and warranty notes, with CSV import and export.
- Physical devices, so two HA records for the same hardware can share one blast radius and one purchase note.
- Circular-trigger detection, so a loop across automations, scripts, scenes, entities and custom events is listed with its severity and guards.
- Print / Save as PDF reports for impact, loops and device inventory, with Home Assistant timezone timestamps.
- Share mode, so a map can be posted when asking for help. IP addresses, MAC addresses, BSSIDs and serial numbers are masked, including inside names and entity ids. Product codes such as `M2-b7060e` and `03A52B` are left as written.
- It does not need Spook installed.

The screenshots below are the fictional **Cedar House**, served by the dev mode. Nothing in them is a real home.

![Overview of Cedar House: counts, an integration that failed to load, an ignored discovery, unavailable UPS sensors, and warranties that are expiring or already expired.](docs/images/overview.png)

## How this differs from Related

Home Assistant's Related lookup follows the registry one step: the device, its entities, the area, the integration, and automations that name that entity in a trigger, condition, or action field. It stops there.

- A template is not opened. Morning brief in Cedar House has no `entity_id` fields at all. Related comes back empty. Domino shows the office temperature, the solar and battery sensors, and the call to Announce, and marks each one as a template reference.

![Morning brief. Every reference was found inside a template, including the call to the Announce script.](docs/images/morning-brief.png)

- A dashboard card is not read. A light that only appears on a wall panel is still shown on that view here.
- It is not a chain. Related will not tell you that removing the Hue Bridge takes the bulbs, which takes the Evening lights script, which takes the Evening hall lights automation, including an event that script fires for another automation to hear. What breaks walks that chain.

![What breaks if the Hue Bridge goes away: the two bulbs, the scenes and scripts that control them, and the automations further along the chain.](docs/images/hue-bridge-impact.png)

- Related has no page for everything involved in one automation, no list of what changed since yesterday, and nowhere to write a warranty date.

![Everything involved in Goodnight: the script it calls, the scene, the lights, the Hue integration, and the dashboards those lights appear on.](docs/images/goodnight-involved.png)

## What the next release adds

Not released.

- What-if simulator. Choose add, swap, or upgrade, then see entity mapping, affected items, and remapping needs. An optional checklist lists the Home Assistant steps to replace or upgrade a physical device, including every grouped HA record, what still points at the old entities, and what to remap.
- Refresh no longer fails when a configured integration depends on another configured integration whose domain sorts later.
- What-if swap and upgrade pickers list physical hardware only. A grouped device appears once, same-hardware records across integrations resolve to one device, and a channel, sensor, child record, or via-device part resolves to the parent hardware. Disabled duplicates are left out.
- What-if swap and upgrade suggest replacement hardware of the same type with no references found. The replacement search remains, so any hardware can still be chosen.

## What 1.1.3 adds

Released 2026-12-19.

- Aligned tables shrink status, type, and kind pills to their labels so the name column keeps the remaining width. Search results use Name, Context, Kind, and Status columns.
- What changed uses those tables, and hides routine live sensor value ticks until you choose to show them.
- The `mcp` integration is shown as MCP. Names that only differ by HTML entities are not listed as renames.

## What 1.1.2 adds

Released 2026-12-19.

- The header search box is slimmer, the section links stay on one desktop row, and Refresh stays visible on wide pages.
- Overview, Health, Findings, Loops, and unused lists use aligned tables with the status or type pill on the left.
- Search and Inventory hide disabled devices by default. Inventory can group by area, lists HomeKit Bridge records as services and software, and can dismiss records that are no longer in Home Assistant.
- Printed inventory headings include a device count. Names decode HTML entities, and lowercase integration slugs are shown with a readable title.

## What 1.1.1 adds

Released 2026-12-19.

- Printable reports default to landscape. Inventory headings stay with their tables, and a continuation header does not say "(continued)" until a table actually continues. Tick boxes stay beside multi-line loop titles.
- If printing does not open inside the Home Assistant Companion App, open Domino in a regular browser (Safari, Chrome, or Firefox) to print or save as PDF.
- Physical devices, grouped hardware, and standalone HA devices are counted with the same terms on Overview, Search, Physical, and the Inventory PDF. Services and software, and records that are not in the latest refresh, are listed separately.
- Child devices nest under the parent they connect through. Linking HA devices uses a searchable picker.
- Findings, Changes, and Search show the parent device and integration. Updated rows name the fields that changed.
- Settings can refresh daily, weekly, monthly, or only on demand, and can keep the last 30, 90, or 365 days of snapshots, or all of them.

## Print / Save as PDF

What breaks, item pages, loops, Inventory, and Physical devices open a point-in-time report. The printable page is landscape, black on white, and is a document of its own so it can print from Home Assistant Ingress. Use the browser dialog to print or to save as PDF.

If printing does not open inside the Home Assistant Companion App on macOS or iOS, open Domino in a regular browser (Safari, Chrome, or Firefox) to print or save as PDF.

## What 1.1.0 adds

Released 2026-12-19.

- Physical devices. When Home Assistant has two device records for the same hardware, Domino can group them. It suggests a group when the records share a MAC address or another hardware identifier from the device registry. What breaks then walks the combined blast radius, with the physical device at the top. Impact maps and inventory then reflect the hardware on the wall.
- Purchase and warranty notes sit on the physical device when records are grouped, so one piece of hardware has one record.
- **Loops** finds circular trigger chains across automations, scripts, scenes, groups and custom events. A write that cannot fire the next trigger is not counted. Each loop shows the chain, severity, and guards such as mode, conditions, delays and disabled automations.
- **Print / Save as PDF** opens a point-in-time impact or loop report at `/print/impact`, `/print/loop` and `/print/loops`. The page is ink-friendly black on white, with the physical device at the top when there is one, parent names beside generic entities, tick boxes, a notes box, an Ingress `<base>`, and a three-part footer: date and time, `Domino v1.1.0`, and `Page X of Y`. The printable page is a document of its own, so it works inside Home Assistant Ingress.
- Inventory and Physical devices open `/print/inventory`, grouped by area, with physical hardware, standalone HA devices, and purchase notes. Print reports keep each item on one page and reprint a continuation header on later pages, including an area name with "(continued)" when that table continues. Timestamps use the Home Assistant install timezone from `/api/config`.

## What 1.0.0 does

- Discovers devices, entities, areas, floors, labels, integrations and config entries, automations, scripts, scenes, helpers, dashboards and, when the Supervisor allows it, installed apps.
- Finds entity references inside templates and dashboard cards, including stacks, sections, mushroom cards and button actions. Templates are scanned as text. They are never executed.
- Stores nodes and relationships in SQLite. The file is `/data/system-map.db`, which Home Assistant backs up with the app.
- Overview, search, an item page (Uses and Used by), **What breaks if this goes away**, **Everything involved**, **What-if**, and **What changed** since the previous refresh.
- Refreshes nightly, and whenever you press Refresh. The first refresh is a baseline and does not list the whole system as new.

![What changed between the two Cedar House refreshes: a bedroom light appeared, a porch light disappeared, and the UPS integration went into setup retry.](docs/images/changes.png)

- Optional purchase and warranty notes on each device: date, store, order number, price, warranty end, and notes. Warranties that end within six months are highlighted. CSV import and export. A refresh never overwrites this layer.

![Purchase and warranty. Rows expiring within six months are marked, and the expired UPS warranty is marked separately.](docs/images/inventory.png)

- IP addresses, MAC addresses and serial numbers are stored and shown, because they are useful on your own network. **Share mode** masks them everywhere in the UI and in the CSV, including when they sit inside a name, an entity id, a path or a state. The same address always becomes the same stand-in, so a masked link still matches. A product code (`M2-b7060e`, `03A52B`) and a `dynamic:` reference id are left as written. The database keeps the real values, so turning share mode off shows them again.

![The Hue Bridge page with share mode on. The IP, MAC and serial are masked. The purchase note is not.](docs/images/device-share-mode.png)

Search covers names, domains, manufacturers and, unless share mode is on, serial numbers and addresses.

![Search for solar: the export automation, the power sensor, and the daily energy helper.](docs/images/search-solar.png)

## Install on Home Assistant OS

This is aimed at Home Assistant OS on a Raspberry Pi 5 (`aarch64`). The image is also built for `amd64`. There is no published host port. Only administrators see the sidebar entry, because the app talks to Home Assistant as an administrator and the allow-list is what keeps it read-only.

The Supervisor builds the image on the Pi. The first install takes several minutes.

Domino 1.1.3 is published at [github.com/darthurbrown/ha-domino](https://github.com/darthurbrown/ha-domino).

1. Settings → Apps → Install app. Open the menu (three dots) and choose **Repositories**.
2. Add `https://github.com/darthurbrown/ha-domino`, then close the dialog. If the list is stale, use the menu to reload.
3. Install **Domino for Home Assistant** from the store, then start it.
4. Open **Domino** in the sidebar.

The app asks for the Supervisor **manager** role so it can list installed apps. That lowers the security score by one. Home Assistant API access is on, which means the process holds an admin token. The token is used for the allow-listed reads and is not written to disk or to the log. The web server accepts connections only from the Supervisor (`172.30.32.2`), which is how ingress and the watchdog reach it.

The configuration page sets the nightly time and the initial share-mode switch. Those values are copied into the database the first time it is created. After that, change them in the app. They survive a restart. Changing the configuration page later does not override the database.

## Upgrading from HA System Map 0.1.0

`domino` is a new slug. Home Assistant installs it as a new local app, `local_domino`, with a new data directory. It does not migrate `/data` from `local_ha_system_map`. Uninstalling the old app can delete that directory, so copy the database first.

The file name did not change. Both apps use `system-map.db`. Opening that file is the upgrade: tables are created only if they are missing, and a 0.1.0 file already has them. Nodes, edges, snapshots, the changes list, purchase notes and settings stay in the file. Settings already stored are not overwritten by the new app's options page.

On Home Assistant OS the data directories are usually:

- `/mnt/data/supervisor/addons/data/local_ha_system_map/`
- `/mnt/data/supervisor/addons/data/local_domino/`

Some installs show the same tree under `/usr/share/hassio/addons/data/`. Inside either app the directory is mounted at `/data`, which is why the program still opens `/data/system-map.db`.

1. Install Domino from the repository and stop it before it has been left running. If it already started, stop it. An empty `system-map.db` from that first start would be the file you are about to replace.
2. Stop HA System Map (`local_ha_system_map`).
3. Copy `system-map.db`, and `system-map.db-wal` and `system-map.db-shm` if they exist, from the old data directory into the new one.
4. Start Domino and confirm the map, the purchase notes and the changes list.
5. Uninstall HA System Map after that check.

A checkout used for dev mode keeps its database at `domino/data/system-map.db`. Move a file that still sits under the old `ha_system_map/data/` directory if you want those local notes. Standalone mode still uses `./data/system-map.db` in the current directory.

The environment names `HSM_DEV`, `HSM_OPTIONS` and `HSM_WS_MAX_SIZE` are unchanged.

## Standalone mode

Use this when Home Assistant is not running the app for you: Home Assistant Container, a Supervised install you reach over the network, or a comparison from another machine. `python3 -m app` talks to Core directly when `HA_URL` is set. It uses the same read-only allow-list as the app. Installed apps are skipped, because that list comes from the Supervisor, and the UI says so.

Create a long-lived access token on your profile page in Home Assistant. Put it in the environment. The process keeps it in memory for the connection and does not write it to the database, the log, or the summary.

```bash
python3 -m pip install -r requirements-dev.txt
cd domino
export HA_URL=http://homeassistant.local:8123
# A long-lived access token from your profile page.
# Leave it in the environment. Do not pass it as an argument.
export HA_TOKEN
python3 -m app
```

The UI binds to `127.0.0.1:8099`. Open <http://127.0.0.1:8099/> on the machine that is running it. `--host` can widen that, and `--db` chooses the SQLite file. The default database is `./data/system-map.db` in the current directory.

`HA_URL` is an `http` or `https` address, optionally with a path prefix, and with no username, password, or query. `https` uses a `wss` WebSocket and the system certificate store. A self-signed certificate is refused. A token in the URL is refused. The WebSocket accepts registry messages larger than 1 MiB. Set `HSM_WS_MAX_SIZE` to a byte count to cap that.

One refresh, without leaving the server running, prints counts to stdout. The lines are the Home Assistant version, a count per kind, how many edges were found inside templates, how many dynamic references were left unresolved, how many referenced entities are missing, and how many warnings were recorded. Names, IP addresses, MAC addresses and serial numbers are not printed.

```bash
python3 -m app refresh
```

`--dev` still serves Cedar House and does not use `HA_URL`. Inside the Home Assistant app, where `HA_URL` is unset, `python3 -m app` keeps using the Supervisor.

## Dev mode, without Home Assistant

From a checkout, with Python 3.12:

```bash
python3 -m pip install -r requirements-dev.txt
cd domino
python3 -m app --dev --reset
```

Open <http://127.0.0.1:8099/>. `--reset` rebuilds the Cedar House database, including a previous refresh so the changes page has something to show. `--dev` binds to localhost only and does not contact a Supervisor.

```bash
python3 -m pytest
```


## Layout

```
repository.yaml          the app repository
CHANGELOG.md
domino/
  config.yaml            name, slug domino, ingress, options
  Dockerfile             ghcr.io/home-assistant/base:3.24
  run.sh
  DOCS.md                the Documentation tab
  CHANGELOG.md
  app/                   discovery, graph, queries, web API
  web/                   the sidebar UI
  fixtures/              Cedar House
tests/
release/                 drafts that have not been posted
```

## Known gaps

- Template helpers and YAML template sensors do not return their template text on the API. Links inside those templates are missing. Templates in automations, scripts, scenes and dashboard cards are read.
- A dashboard Home Assistant generates itself, such as Map, has no cards to read.
- A Jinja expression that builds an id with `~` or `+` is marked dynamic and is not guessed. An event type that is itself a template is not followed.
- Installed-app links are a name match (Mosquitto to MQTT, and a slug that contains the integration domain). They are not a Supervisor guarantee.
- Person and device-tracker locations are stored only as available or unavailable. Camera tokens, configuration URLs, and latitude and longitude are not stored.
- There is no picture of the graph, no automation traces, and no reading of YAML files in `/config`.
- Standalone mode does not list installed apps. That list is only available from the Supervisor.
- A long-lived access token is a user token. Home Assistant does not offer a read-only token. This program sends only the allow-listed reads, and the token is still able to do more if some other program uses it.
- The image has not been built on a Pi in this project, and it has not been run against a live Home Assistant from this draft. The discovery client is tested against a fake WebSocket and REST source with the same shape as the fixtures.
- A device page does not yet link to that device in X-ray. Spook's panel is at `/spook`, and X-ray is a tab of it. The published X-ray pages do not give a single stable path for one device that this app can link to without guessing.

## Credits

Domino was designed by David Brown (@darthurbrown) and built with Grok Bot, his AI assistant. Inspired by and designed to complement Spook's X-ray by Franck Nijhof.

## License

MIT. Copyright 2026 David A Brown.
