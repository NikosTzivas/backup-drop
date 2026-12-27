# Changelog

All notable changes are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project uses [semantic versioning](https://semver.org/).

## [Unreleased]

### Android join app
- A small Android app (`android/`) that joins downloaded parts, with the same checks as the Join tab.

### Upload speed limit
- Settings can cap the upload speed, so a backup leaves room for everyone else, with an option for no limit at night.

### Choosing several items
- Folders can be picked many at a time, like files.
- In the automatic backups form, several chosen items become one backup each, with the same options.

### Status on the icon
- The menu bar icon shows the percent and the time left while the window is closed; its menu shows what is uploading, the speed and the queue.
- The window says that the time left covers only the current backup when more are waiting.

### Disk space
- Settings shows how much disk the app uses, updated live, with a cleanup button.
- Temporary files and oversized logs are removed by themselves when the uploads finish.

### Upload speed
- Parts of a big file upload in parallel (3 at a time by default, 1 to 4 in Settings). Fewer if Telegram answers «too many requests».
- Live estimate of the time left and the upload speed, in the window and on the Telegram card.
- Parts may now arrive in the chat out of order; their names keep the numbering, so joining them works as before.

### Added
- Windows 10 and 11 support: installer (`scripts/install-windows.ps1`), tray icon, start at login, Explorer integration.
- CI runs the tests on Windows as well.

- Incremental mode for folder jobs: only added and modified files are sent, with a full backup every 7 days.

### Changed
- Telegram messages: one card per backup (number, type, date, size, previous backup, changes per folder, state) that is
  updated while it uploads. Parts arrive silently under it. Technical files (.git, node_modules) are only counted.
  The full list of changes is one text file instead of several long messages.
- A scheduled run walks the folder once instead of three times, and decides what was already backed up from a per-source
  database (`manifests/*.db`) written only after a successful upload. Older JSON records are imported automatically.
- Parts are uploaded as byte ranges of the archive; no second copy is written to disk.
- Photos, video and other compressed files are stored in the zip instead of being compressed again.
- One connection is reused for all parts of a task, and progress updates are limited to four per second.
- The window stops polling and painting while it is hidden in the menu bar or tray, which lowers memory use.
- Python 3.10 is the minimum version.
- File names inside zip archives always use `/`, whatever the system.
- `Thumbs.db` and `desktop.ini` are skipped when zipping folders.

## [0.1.0] - 2026-12-14

First public release.

### Added
- Send files and folders to a Telegram bot by drag and drop. Folders are zipped.
- Automatic splitting of large archives into 49 MiB parts with a `sha256` of the whole file in the last caption.
- Scheduled backups with an interval, an "only if changed" option and retry after a failure.
- Change notes in each caption (added, modified, removed since the previous backup of the same source).
- Telegram commands: `/backup`, `/backup <name>`, `/list`, `/status`, `/help`.
- Join tab to reassemble downloaded parts, with a completeness check and optional `sha256` verification.
- Background mode with a menu bar or tray icon, and start at login.
- macOS app bundle built by `scripts/build-mac.sh`.
- Linux installer for Debian based systems (`scripts/install-linux.sh`). Experimental.
- Light, dark and glass themes.
