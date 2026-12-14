# Telegram setup

Backup Drop needs two values: the **token** of a bot you own, and the **chat ID** the bot should write to.
Both stay on your computer.

## 1. Create the bot

1. In Telegram, open [@BotFather](https://t.me/BotFather).
2. Send `/newbot`, choose a name and a username (it must end in `bot`).
3. BotFather replies with a token that looks like `123456789:AA...`. Copy it.

## 2. Start a conversation with the bot

Open your new bot in Telegram and send it any message, for example `hi`.
A bot cannot write to someone who has never written to it first.

## 3. Fill in the app

1. Open **Settings** (*Ρυθμίσεις*).
2. Paste the token.
3. Press *Εντοπισμός chat*. The app reads the bot's recent messages and offers the chats it found.
   Pick yours and the chat ID is filled in.
4. Press *Αποθήκευση και δοκιμή* (save and test). A confirmation message appears in the chat.

If you prefer to enter the chat ID yourself, any bot that echoes your ID (search for "userinfobot") will tell you.

The token is saved in `config.json` inside the app's data folder (see the README for the path), with permissions `600`.
The window never receives the full token back, only the last four characters.

## Commands

Leave *Δέχεται εντολές από το Telegram* (accept commands) on to control the app from Telegram.
The app long-polls the bot for messages and answers only the chat ID you saved.

| Command | Effect |
| --- | --- |
| `/backup` | Run every automatic backup now |
| `/backup <name>` | Run one |
| `/list` | List them |
| `/status` | What is running |

## Troubleshooting

| Message | Cause and fix |
| --- | --- |
| Token rejected (401) | The token is wrong or was revoked. Copy it again from BotFather, or use `/token` there. |
| Chat not found (400) | The bot has never received a message from this chat. Write to it first, then try again. |
| Forbidden (403) | You blocked the bot, or removed it from the group. Unblock or add it again. |
| 409 conflict | Another program is reading the same bot's messages (another copy of the app, or a script). Stop it, or turn commands off here. |
| Too many requests (429) | Telegram asked the app to slow down. It waits and retries by itself. |
| Nothing arrives, no error | Check the *Log* tab. Failed uploads are retried; a scheduled job that failed waits ten minutes. |

## Good to know

- Telegram bots can upload files up to 50 MB each. Larger archives are cut into 49 MiB parts.
- Messages and files sent by a bot are not end-to-end encrypted. Encrypt sensitive files before dropping them.
- One bot token can belong to one running app at a time for commands. Two computers should use two bots.
