# Domino for Home Assistant

Domino shows you what falls over.

It is a read-only [Home Assistant app](https://contributors.home-assistant.io/apps/). The sidebar title is **Domino**. It does not call services, save configuration, or restart anything.

[Spook's X-ray](https://spook.boo/xray), by Franck Nijhof, already draws the home: rooms and floors, what uses each device (including templates and dashboards), devices behind a hub, Zigbee and UniFi paths, energy, problems, and tools for AI agents. Domino does not replace that. Spook shows you your home. Domino shows you what falls over.

The screenshots in the repository README are the fictional Cedar House demo. Nothing in them is a real home.

## Install

On Home Assistant OS, add the repository `https://github.com/darthurbrown/ha-domino` to the app store (Settings → Apps → Install app, then Repositories in the menu), then install **Domino for Home Assistant** from the store. The first build on a Raspberry Pi 5 takes several minutes. Start the app and open Domino. Only administrators see it.

There is no port on your network. Ingress serves the page.

The database file is `/data/system-map.db`. If you already run the 0.1.0 app (`local_ha_system_map`), copy that file across before you uninstall the old app. The steps are in the repository README, under "Upgrading from 0.1.0".

## Using it

Press **Refresh** or wait for the scheduled refresh. Settings can refresh daily, weekly, monthly, or only on demand. The first one is a baseline. Later ones list what appeared, disappeared, or became unavailable.

**What breaks** walks the chain from a device, integration, or automation, including a script it calls and an event another automation listens for, out to the end of the chain. **Everything involved** lists the triggers, templates, scripts, devices and dashboards that belong to one automation or script.

**What-if** simulates adding, swapping, or upgrading a device or its entities. Swap and upgrade choose physical hardware only. Same-hardware records across integrations resolve to one device, and a channel, child record, or via-device part resolves to the parent device. Disabled duplicates are left out. After the current hardware is chosen, Swap and Upgrade suggest replacements of the same type with no references found. The replacement search stays available. It lists affected items and remapping needs, and can include the Home Assistant steps to replace or upgrade a physical device. It does not change Home Assistant.

When two HA device records are the same hardware, group them as a physical device. What breaks then shows the combined blast radius.

Purchase date, store, order number, price, warranty end and notes are optional and survive a refresh. Warranties that end within six months are highlighted. Export and import them as CSV. Inventory and Physical devices can print that list as a PDF, grouped by area. If printing does not open inside the Home Assistant Companion App, open Domino in Safari, Chrome, or Firefox to print or save as PDF.

**Share mode** masks IP addresses, MAC addresses and serial numbers in the page and in the CSV, including when they are written into a name or an entity id. A product code such as `M2-b7060e` or `03A52B` is left as written, and so is a `dynamic:` reference id. The database keeps the real values.

The configuration page sets the nightly time and the initial share-mode switch. After the first start, change those in the app.

To point the same program at a Home Assistant that is not running this app, set `HA_URL` and `HA_TOKEN` and run `python3 -m app`. It listens on `127.0.0.1:8099` and does not list installed apps. `python3 -m app refresh` prints a counts-only summary. See the repository README.
