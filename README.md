# Insteon Name Manager

[![Add repository to Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2Fjamesbeldock%2Fhome-assistant-insteon-name-manager)

A Home Assistant app (add-on) that reconciles Insteon device names across
three locations that never agree on their own:

- **Home Assistant** — the device registry. The Insteon integration reads the
  hub/PLM All-Link Database live, but that database holds addresses and link
  records only, no names, so devices arrive with generic names.
- **Inventory CSV file** — your own spreadsheet of devices, rooms, and the
  names you actually want (`Full Name` column).
- **Insteon web data** — the device export from connect.insteon.com, where
  names and rooms live in Insteon's cloud and never flow to Home Assistant.

The app shows one grid row per device address in the union of all three,
with **In HA / In File / In Web** columns showing presence and the name each
location holds, so conflicts sit side by side.

## Features

- Upload an inventory CSV; edit every cell in the grid; save and download
  the CSV back. Timestamped backups before every overwrite.
- Import the official Insteon web export CSV
  (`DeviceName, Rooms, Model, PartNumber, DeviceInsteonID, ...`).
- **Push names to HA**: dry-run preview with per-row opt-out, then renames
  the device (`name_by_user`) and entity friendly names. Keypads rename only
  the main entity, buttons keep Button B–H; outlets rename Top only.
  Entity IDs are never changed, so automations and dashboards survive.
- **Pull names from HA**: preview, then write current HA device names back
  into the grid and CSV.
- Rows present in HA or web data but missing from the file can be added to
  the file from the grid.

## Installation

1. Click the badge above, or in Home Assistant go to **Settings → Apps →
   Install app**, open the top-right menu, choose **Repositories**, and add:
   `https://github.com/jamesbeldock/home-assistant-insteon-name-manager`
2. Install **Insteon Name Manager** and start it.
3. Open **Insteon Names** in the sidebar.
4. Upload your inventory CSV (see `sample_inventory.csv` in the app folder
   for the expected columns) and optionally import your Insteon web export
   (`sample_web_export.csv` shows that format).
5. Review the grid, then use **Push names to HA…** and check the preview
   before applying.

Requires the Home Assistant Insteon integration with devices already linked
to your hub or PLM. A device that exists only in the CSV or web export
cannot be created in HA by this app; it must be linked to the modem first.

## License

MIT, Copyright (c) 2026 XECUTE Ventures LLC. See [LICENSE](LICENSE).
