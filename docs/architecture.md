# Architecture

Backup Drop is a small Python program. A web view shows the interface, plain Python modules do the work,
and the only network peer is the Telegram Bot API.

```mermaid
flowchart TB
    subgraph UI["Window (pywebview)"]
      H[index.html + app.js + style.css]
    end
    subgraph PY["Python process"]
      API[Api in main.py]
      ENG[Engine in engine.py]
      SCH[Scheduler in engine.py]
      CMD[CommandListener in commands.py]
      PK[packer.py]
      CFG[Store in config.py]
      TG[telegram_client.py]
    end
    H -- "window.pywebview.api.*" --> API
    API --> ENG
    API --> CFG
    SCH --> ENG
    CMD --> ENG
    ENG --> PK
    ENG --> TG
    CMD --> TG
    TG --> BOT[(Telegram Bot API)]
```

## Modules

| Module | Responsibility |
| --- | --- |
| `main.py` | Creates the window, exposes `Api` to JavaScript, serves the UI files from a local HTTP server, handles show/hide and quit |
| `engine.py` | A single worker thread takes tasks from a queue. Builds captions, records history. Also contains `Scheduler` |
| `packer.py` | Zips folders, splits files, joins parts, computes fingerprints and per-file manifests for change detection |
| `telegram_client.py` | Minimal Bot API client: `sendDocument` with progress, `sendMessage`, `getUpdates`, error mapping |
| `commands.py` | Long-polls the bot and turns `/backup`, `/list`, `/status` into engine calls |
| `config.py` | One JSON file with the token, settings and jobs. Written atomically with mode `600` |
| `autostart.py` | Start at login: LaunchAgent on macOS, `HKCU\...\Run` registry value on Windows, XDG autostart entry on Linux |
| `tray.py` | Menu bar item (AppKit), tray icon on Windows (pystray) or tray indicator on Linux (AppIndicator) and Dock handling |

## Life of a backup

```mermaid
sequenceDiagram
    participant U as Source (drop, schedule, command)
    participant E as Engine
    participant P as Packer
    participant T as Telegram
    U->>E: submit(paths)
    E->>P: manifest(paths), compare with last good manifest
    E->>P: zip folder (skip .DS_Store and similar)
    E->>P: split into 49 MiB parts if needed
    loop each part
        E->>T: sendDocument(part, caption)
    end
    E->>T: sendMessage(full change list) if it did not fit
    E->>E: save manifest, write history, delete temp files
```

Details worth knowing:

- **One at a time.** The engine runs one task at a time. Everything else waits in the queue, so uploads never compete for bandwidth or hit Telegram's rate limits together.
- **Only if changed.** For a scheduled job the engine computes a fingerprint (name, size and modification time of every file). If it equals the one stored after the last successful run, the job is skipped.
- **Change notes.** A manifest maps each archive path to its size and modification time. It is saved per source after a successful upload only, so a failed run does not hide changes from the next one.
- **Captions.** Telegram limits captions to 1024 characters. The change list is trimmed to fit and the full list follows as a message when needed. The `sha256` is always on the last part.
- **Retries.** Transient network errors and rate limits are retried with a delay. Fatal errors (bad token, unknown chat) stop the task and are shown in the history.
- **Temporary files.** Archives and parts are written under the data folder and removed when the task ends, successful or not. Free space is checked before zipping.

## Window and Python

The window loads `index.html` from a small HTTP server bound to `127.0.0.1`. The server starts on a fixed port and
falls back to a free one, and the app checks that the page that answers is its own before opening it.
JavaScript calls Python through `window.pywebview.api`. Every method returns `{ok, ...}` and never raises into the page.
Drag and drop uses pywebview's DOM events, which carry real file paths.

The same server answers two small control routes, `/__show` and `/__quit`. They require a random token that is written
to a file only the user can read. The macOS launcher uses them, and a second start of the app uses `/__show` to bring the first window forward.

## Background mode

With *keep running* on, closing the window hides it and the process stays alive, so schedules and commands keep working.
The menu bar or tray icon reopens the window or quits for good. On macOS the app bundle is a small stay-open AppleScript applet that
launches the Python program, so the Dock shows one icon with a running indicator.
If the tray library is missing on Linux or Windows, closing the window quits, because there would be no way back in.

## Testing approach

- `tests/fake_telegram.py` is a local HTTP server that speaks enough of the Bot API for the client and the engine.
- `tests/test_backup.py` covers the packer, the engine, the scheduler, commands and config.
- `tests/test_api.py` covers the `Api` surface, the UI server, start at login and the join flow.
- `tests/ui_preview.py` drives the real HTML and JavaScript in Chrome with a mock backend.
- `tests/test_e2e.py` runs the real window against the real `Api` and the fake Telegram server (needs Chrome).
