# Changelog

All notable changes are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project uses [semantic versioning](https://semver.org/).

## [Unreleased]

### Added
- Windows 10 and 11 support: installer (`scripts/install-windows.ps1`), tray icon, start at login, Explorer integration.
- CI runs the tests on Windows as well.

### Changed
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
