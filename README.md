<p align="center">
  <img src="docs/images/logo.png" width="112" alt="Backup Drop logo">
</p>

<h1 align="center">Backup Drop</h1>

<p align="center">
  A small desktop app that sends files and folders to your own Telegram bot.<br>
  Drop something on the window, or point it at a path and let it run on a schedule.
</p>

<p align="center">
  <b>English</b> · <a href="README.el.md">Ελληνικά</a>
</p>

<p align="center">
  <a href="https://github.com/NikosTzivas/backup-drop/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/NikosTzivas/backup-drop/actions/workflows/ci.yml/badge.svg"></a>
  <img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-blue.svg">
  <img alt="Python 3.10+" src="https://img.shields.io/badge/python-3.10%2B-blue.svg">
  <img alt="Platforms" src="https://img.shields.io/badge/platform-macOS%20%7C%20Windows%20%7C%20Linux-lightgrey.svg">
</p>

<p align="center">
  <img src="docs/images/dashboard.png" alt="Backup Drop sending a folder to Telegram" width="860">
</p>

## Why

Telegram gives every account a large, free, always-available place to put files, and bots can write into it
without any server on your side. Backup Drop wraps that into an app you can actually live with: a drop target,
a scheduler, and a chat you can send commands to from your phone.

It is meant for personal files such as project folders, notes, configuration and exports.
It is not a replacement for a proper backup system, see [Limitations](#limitations).

## Features

- **Drag and drop.** Drop files or folders on the window. Folders are zipped automatically.
- **Large files.** Telegram bots can upload at most 50 MB per file, so bigger archives are cut into 49 MiB
  parts (`name.zip.001`, `name.zip.002`, ...). The last part carries a `sha256` of the whole file.
- **Parallel uploads and time left.** Parts upload three at a time (1 to 4 in Settings), and the window and the
  Telegram card show the speed and an estimate of the time left.
- **Speed limit.** Cap the upload so a backup does not take the whole line, optionally with no limit at night
  (01:00 to 08:00). With a limit on, parts go one at a time.
- **Pick many at once.** Choose several files or folders in one go. In the automatic backups form each becomes its
  own backup, with the same options.
- **Status without the window.** The menu bar icon shows the percent and the time left, and its menu shows what is
  uploading and how many are waiting (on Windows the tooltip and menu carry it).
- **Disk space.** Settings shows what the app occupies, live, and cleans temporary files by itself after the uploads.
- **Scheduled backups.** Add a file or folder, choose an interval (or none), and it runs by itself.
  With *only if changed* on, nothing is sent when nothing changed. The app keeps a record of what it already sent
  (a small database per source), so it also knows not to resend unchanged files after a failed attempt or an edit of the job.
- **Only the changes (optional).** Tick *Μόνο τα αρχεία που άλλαξαν* on a folder job and each run sends just the new and
  modified files in a `...-changes.zip`. The first backup, and one more every 7 days, is a full one. To restore, take the
  latest full backup and apply the `changes` zips after it, in order.
- **One card per backup.** Name, number, first or full or changes only, size, previous backup, what changed per
  folder, and a state that is updated while the upload runs. Parts arrive silently under the card. Technical files
  (`.git`, `node_modules`) are only counted, and the full list of changes is attached as one text file. Tap the
  card's hashtag to see everything that belongs to that backup.
- **Telegram commands.** Write `/backup`, `/backup <name>`, `/list` or `/status` to your bot.
  Only the chat you configured is listened to.
- **Join tab** (*Ένωση*). Put the downloaded parts back together. The app checks that no part is missing,
  shows progress, and can compare the result with the `sha256` from the caption.
- **Android companion.** A small app that does only the joining, for a tablet or phone, see [android/](android/README.md).
- **Runs in the background.** Optional start at login, with a menu bar (macOS) or tray (Windows, Linux) icon.
- **Local first.** The bot token is stored in a file only you can read and is never sent to the UI layer.
  There is no account, no telemetry and no server component.

<table>
  <tr>
    <td><img src="docs/images/schedules.png" alt="Automatic backups"></td>
    <td><img src="docs/images/join.png" alt="Join tab"></td>
  </tr>
  <tr>
    <td align="center"><sub>Automatic backups</sub></td>
    <td align="center"><sub>Joining downloaded parts</sub></td>
  </tr>
  <tr>
    <td><img src="docs/images/dashboard-dark.png" alt="Dark theme"></td>
    <td><img src="docs/images/glass.png" alt="Glass theme"></td>
  </tr>
  <tr>
    <td align="center"><sub>Dark theme</sub></td>
    <td align="center"><sub>Glass theme</sub></td>
  </tr>
</table>

> The interface text is currently in Greek. Translating it is the most useful contribution right now,
> see [CONTRIBUTING.md](CONTRIBUTING.md).

<details>
<summary>Interface glossary</summary>

| Greek | English |
| --- | --- |
| Επισκόπηση | Overview |
| Αυτόματα | Automatic (scheduled backups) |
| Ένωση | Join |
| Ρυθμίσεις | Settings |
| Backup όλων τώρα | Back up everything now |
| Αρχεία… / Φάκελος… | Files… / Folder… |
| Στείλε στο Telegram | Send to Telegram |
| Εντοπισμός chat | Detect chat |
| Αποθήκευση και δοκιμή | Save and test |
| Μόνο αν άλλαξε | Only if changed |
| Ένωση και αποθήκευση… | Join and save… |

</details>

## Requirements

- Python 3.10 or newer
- A Telegram bot token and your chat ID ([setup guide](docs/telegram-setup.md), about two minutes)
- macOS, Windows 10 or 11, or a Debian based Linux such as Ubuntu or Linux Mint
- On Windows, the Microsoft Edge WebView2 runtime (already part of Windows 11 and up to date Windows 10)

## Install

### macOS

```sh
git clone https://github.com/NikosTzivas/backup-drop.git
cd backup-drop
./scripts/build-mac.sh
cp -R "dist/Backup Drop.app" /Applications/
```

The first build creates a virtual environment and installs `pywebview` and PyObjC, which takes a few minutes.
The app launches the Python environment inside this folder, so keep the folder where it is.
If you move it, run `./scripts/build-mac.sh` again.

### Windows

In PowerShell:

```powershell
git clone https://github.com/NikosTzivas/backup-drop.git
cd backup-drop
powershell -ExecutionPolicy Bypass -File scripts\install-windows.ps1
```

The script creates a `.venv` inside the folder, installs the dependencies, and adds a **Backup Drop** shortcut
to the Start Menu (add `-Desktop` for a Desktop shortcut too). Keep the folder where it is: the shortcut points into it.
If you move it, run the script again. `-Uninstall` removes the shortcuts and the start at login entry.

Python 3.10 or newer is needed ([python.org](https://www.python.org/downloads/windows/), tick "Add python.exe to PATH").
Windows support is new and has seen less use than macOS. Bug reports are welcome.

### Linux (Debian, Ubuntu, Linux Mint)

```sh
git clone https://github.com/NikosTzivas/backup-drop.git
cd backup-drop
./scripts/install-linux.sh
```

The script installs GTK, WebKitGTK and an app indicator library with `apt`, copies the app to
`~/.local/share/backup-drop-app`, and adds a launcher to the application menu.
Run it again to update. `./scripts/install-linux.sh --uninstall` removes it.

Linux support is newer than macOS support and has seen less use. Bug reports are welcome.

### From source

```sh
./scripts/run.sh
```

This creates `.venv` on first use and starts the app from the terminal. On Linux, install the system packages
listed in `scripts/install-linux.sh` first and create the environment with `--system-site-packages`.

## First run

1. Create a bot with [@BotFather](https://t.me/BotFather) and copy the token.
2. Write any message to your new bot. Open **Settings** (*Ρυθμίσεις*), paste the token, press *Εντοπισμός chat* to fill in the chat ID, then *Αποθήκευση και δοκιμή* (save and test).
3. A confirmation message arrives in Telegram. Drop a file on the window to try it.

Details and troubleshooting: [docs/telegram-setup.md](docs/telegram-setup.md).

## Using it

**Manual.** Drop files or folders, or use the *Αρχεία…* and *Φάκελος…* buttons, then press *Στείλε στο Telegram*.
With several items selected you can choose to send them as one zip.

**Automatic.** In the *Αυτόματα* tab add a name, a path and an interval. Leave the interval empty to run
only on command. A job that fails is retried after ten minutes. If the computer was asleep, an overdue job runs once on wake-up.

**From your phone.** Write to the bot:

| Command | Effect |
| --- | --- |
| `/backup` | Run every automatic backup now |
| `/backup <name>` | Run one of them |
| `/list` | List the configured backups |
| `/status` | Show what is running |
| `/help` | Show this list |

Messages that were sent while the app was closed are ignored, so an old `/backup` never fires by surprise.

**Restoring.** Download the file from Telegram. If it came in parts, open the **Ένωση** tab, load the
parts (or the folder that holds them), paste the `sha256` from the last part's caption if you want a check, and save.
The same thing from a shell: `cat name.zip.0* > name.zip`. On Android use the [join app](android/README.md).

## Where things are stored

| | macOS | Windows | Linux |
| --- | --- | --- | --- |
| Settings, history | `~/Library/Application Support/BackupDrop/` | `%APPDATA%\BackupDrop\` | `~/.local/share/BackupDrop/` |
| Logs | `~/Library/Logs/BackupDrop/` | `%LOCALAPPDATA%\BackupDrop\Logs\` | `~/.local/state/BackupDrop/logs/` |
| Start at login | `~/Library/LaunchAgents/com.backupdrop.app.plist` | `HKCU\...\Run` registry value `BackupDrop` | `~/.config/autostart/backup-drop.desktop` |

`config.json` holds the bot token. On macOS and Linux it is created with mode `600`; on Windows it relies on the
permissions of your user profile folder, so do not put the data folder somewhere shared.
Temporary zip files live in the same data folder while an upload runs and are removed afterwards.

## How it works

```mermaid
flowchart LR
    W[Window<br/>HTML + JS] -->|pywebview bridge| A[Api]
    A --> Q[Engine<br/>one job at a time]
    S[Scheduler<br/>checks every 15 s] --> Q
    C[Command listener<br/>Telegram long poll] --> Q
    Q --> P[Packer<br/>zip, split, hash]
    P --> T[(Telegram Bot API)]
```

A longer description, including threading and failure handling, is in [docs/architecture.md](docs/architecture.md).

## Security and privacy

- Your files go to Telegram. Cloud chats are encrypted in transit, but Telegram can read them.
  **Backups are not encrypted by this app.** If that matters, encrypt first (for example with `age` or `gpg`) and drop the result.
- Anyone with the bot token can write as the bot, and anyone in the configured chat can read what it sent.
  Use a private chat and keep the token to yourself.
- The local control routes used by the macOS launcher and by a second app start are bound to `127.0.0.1`
  and need a random per-run token that is kept in a file readable only by you.
- Commands are accepted only from the configured chat ID.

To report a vulnerability, see [SECURITY.md](SECURITY.md).

## Limitations

- Not encrypted, see above.
- A Telegram bot can upload 50 MB per file, which is why large archives are split. Very large backups become many messages.
- Changes are detected from file size and modification time. The content is not read, so a file that changes without
  touching either is missed.
- The app has to be running for schedules and commands to work. It is not a system service.
- Packaged builds are not signed or notarized. The macOS app is built locally and ad hoc signed.
- Interface language: Greek only for now.

## Development

```sh
python3 -m unittest discover -s tests      # unit and API tests, no network and no GUI
ruff check app tests                       # lint
python3 tests/ui_preview.py out/           # browser run of the UI with a mock backend, writes screenshots
```

The UI preview and the end to end test need `playwright` and a Chrome or Chromium binary
(`CHROME_PATH` can point to it). Set `SCALE=2` for high resolution screenshots.

Layout:

```
app/
  main.py             window, JS bridge, local UI server
  engine.py           job queue, history, scheduler
  uploader.py         parallel part uploads, speed and time left
  throttle.py         upload speed limit
  report.py           the Telegram backup card
  ledger.py           what was already backed up, per source
  storage.py          disk usage and cleanup
  packer.py           zip, split, join, change detection
  telegram_client.py  Bot API client
  commands.py         /backup, /list, /status
  config.py           settings file
  autostart.py        start at login (LaunchAgent / XDG autostart)
  tray.py             menu bar and tray icon
  ui/                 index.html, app.js, style.css, assets
android/              the join app for Android
scripts/              build-mac.sh, install-linux.sh, install-windows.ps1, run.sh
tests/                unit tests, fake Telegram server, UI preview
docs/                 architecture, setup guide, images
```

## Contributing

Issues and pull requests are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) first.

## License

[MIT](LICENSE)
