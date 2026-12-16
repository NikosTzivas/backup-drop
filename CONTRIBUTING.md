# Contributing

Thanks for taking a look. Small, focused changes are the easiest to review.

## Setup

```sh
git clone https://github.com/NikosTzivas/backup-drop.git
cd backup-drop
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt ruff
```

On Windows use `py -3 -m venv .venv` and `.venv\Scripts\pip install -r requirements.txt ruff`.
On Linux the GUI also needs the system packages installed by `scripts/install-linux.sh`,
and the virtual environment has to be created with `--system-site-packages`.
The tests do not need a GUI.

## Before you open a pull request

```sh
python3 -m unittest discover -s tests
ruff check app tests
bash -n scripts/*.sh
```

If you changed the UI, also run `python3 tests/ui_preview.py out/` (needs `playwright` and Chrome) and look at the screenshots.

## Guidelines

- One change per pull request, with a clear description of the problem it solves.
- Add or update tests for behaviour changes. `tests/fake_telegram.py` is a local fake of the Bot API, so tests never touch the network.
- Keep it simple. The app has few dependencies on purpose (`pywebview`, `requests`).
- Do not add telemetry, remote services or anything that sends data anywhere except the user's own Telegram chat.
- Never commit tokens or real chat IDs. Use placeholders.

## Good first contributions

- **Translations.** UI text lives in `app/ui/index.html` and `app/ui/app.js`, user-facing messages in `app/*.py`.
  A small string table with an English and a Greek set would unlock the project for more people.
- Windows testing on different Windows versions and DPI settings.
- Linux testing on other desktops and distributions, with notes on what works.
- Windows support (the packer and Telegram client are portable, the window, tray and autostart are not).
- Optional encryption of archives before upload.

## Reporting bugs

Use the issue form. Include the operating system, the app version (Settings, About) and the relevant lines from the log
(`Log` tab). Remove any token from what you paste. The app already hides it, but check.
