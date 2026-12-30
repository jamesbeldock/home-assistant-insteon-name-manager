# Changelog

## 1.1.0

- Union grid over HA registry, inventory CSV, and imported Insteon web
  export, with In HA / In File / In Web sync-status columns.
- Separate web CSV import (official connect.insteon.com export format).
- Push/pull previews state skip counts; pull writes file rows only.
- Add-to-file action for rows missing from the inventory.

## 1.0.0

- Initial release: CSV upload, editable grid, save/download, push device
  and entity friendly names to HA, pull HA names back, dry-run previews
  with per-row opt-out, timestamped backups.
