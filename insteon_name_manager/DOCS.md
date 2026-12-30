# Insteon Name Manager

## The three locations

| Location | What it knows | Where names come from |
|---|---|---|
| Home Assistant | Every device in the hub/PLM All-Link Database | Generic names; the ALDB has no names |
| Inventory CSV | Whatever you put in your spreadsheet | Your `Full Name` column |
| Insteon web export | Devices named in the Insteon app/cloud | `DeviceName` from connect.insteon.com |

The grid is the union of all three, keyed by Insteon address. The
**In HA / In File / In Web** columns show a check plus the name that
location holds, or a dash when the device is absent there.

## Workflow

1. **Upload CSV** — your inventory file. Required columns: `Address`
   (dotted form, e.g. `1a.2b.3c`) and `Full Name`. The full expected header
   is `#,Room,Name,Address,Type,Full Name,Note,PLM DB`; see
   `sample_inventory.csv`.
2. **Import web CSV** — the official export from connect.insteon.com
   (Home Configuration → export devices). See `sample_web_export.csv`.
3. Edit any cell. **Save** writes the stored CSV; **Download CSV** gives
   you the file. A timestamped backup is kept in `/data/backups` before
   every overwrite (save, upload, import, pull, push).
4. **Push names to HA…** — preview every rename with per-row checkboxes and
   skip counts, then apply. Renames the device and entity friendly names;
   entity IDs never change. Keypads: main entity only. Outlets: Top only.
5. **Pull names from HA…** — preview, then overwrite `Full Name` in the
   grid and CSV with current HA device names. File rows only.

Rows in HA or web data but not in the file get an **Add to file** button.
Rows in the file but not in HA cannot be pushed; link the device to your
hub/PLM first so the Insteon integration discovers it.

## Data

Stored in the app data directory: `insteon_inventory.csv`,
`insteon_web.csv`, and `backups/`. Nothing leaves your Home Assistant
instance; the app talks only to the Supervisor core websocket.
