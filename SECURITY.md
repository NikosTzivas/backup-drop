# Security policy

## Supported versions

Only the latest release receives fixes.

## Reporting a vulnerability

Please do not open a public issue for a security problem.
Use GitHub's private reporting: **Security** tab of this repository, then **Report a vulnerability**.
Include what you found, how to reproduce it, and which version and operating system you used.

You can expect an acknowledgement within a week. Fixes are released as soon as they are ready and credited if you wish.

## What is in scope

- Exposure of the bot token (logs, files, network, the UI layer).
- The local control routes (`/__show`, `/__quit`) being usable without the per-run token or from a web page.
- Commands accepted from a chat other than the configured one.
- Files written outside the intended data, temporary or destination folders.

## Known design limits (not vulnerabilities)

- Backups are not encrypted by the app. Telegram receives them as they are.
- The token is kept in `config.json` with mode `600`, not in the system keychain.
