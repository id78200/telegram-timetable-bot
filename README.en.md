# Universal Telegram timetable bot

[Русская версия](README.md)

A standalone template for universities, colleges, schools and courses. The bot displays timetables in private Telegram chats and posts them to student groups explicitly configured by administrators, with a standard-library core and optional feature dependencies. The chat interface is currently in Russian.

**Features:** group search by name, partial name or faculty (including transliteration and wrong keyboard layout), a list of all groups, today/tomorrow, individual days, the current and next week, exams and consultations, and opt-in daily/weekly timetables in groups or separate topics. Dates come from the source rather than being inferred. An authorized timetable source is required for each institution.

## New in 1.2.0

- Compact schedule, calendar/photo, instructor and group navigation; existing opt-in group subscriptions remain compatible.
- `/teacher Surname` searches every available group; browse current and next weeks. Plain text also falls back to instructor search if no group is found. Initials merge with a full name only when exactly one match exists.
- Timed ICS events use UTC instants derived from `BOT_TIMEZONE`; weekly PNG uses horizontal columns and excludes empty days. The bot sends exports as chat documents.
- Mini App with campus and group filters, instructor search, day/week/exam views and light/dark theme. It reads the same public JSON source as the bot.

### Optional dependencies

```sh
python3 -m pip install -r requirements.txt
python3 -B -m unittest -v
```

`openpyxl` reads XLSX, `xlrd` reads XLS, `Pillow` creates PNG. For Cyrillic PNG text, install DejaVu Sans (`fonts-dejavu-core` on Debian/Ubuntu) or set `TIMETABLE_FONT` to a local TrueType font. Text schedules, the web UI and ICS work without optional packages; Excel and PNG require their corresponding libraries.

### Mini App

```sh
export SCHEDULE_FILE=local-schedule.json
python3 webapp.py --port 8080
```

Open `http://127.0.0.1:8080`. To use Telegram, place your own HTTPS reverse proxy/domain in front of this server (with request and response size/rate limits) and set `MINI_APP_URL=https://example.org/` in the bot environment. Optionally configure a menu button through BotFather. The code does not automatically configure HTTPS or BotFather. This is a public read-only app, not an authenticated timetable portal: expose **only** authorized public timetables, never user IDs, secrets, or private student files. The bot and web process independently reload the same JSON source on TTL; they do not share user records. `/calendar.ics?group=it-101` provides a stable URL for full published group schedule subscriptions; the calendar client controls refresh cadence. Web export links depend on client support for downloads inside Telegram; direct bot documents provide an alternative.

### Excel import

```sh
python3 spreadsheet_import.py input.xlsx local-schedule.json
```

Supports `.xlsx` and `.xls`, Russian or English headers in arbitrary order in the first 30 rows of each sheet. Required columns: group, date, start, end, subject. Optional columns: faculty, campus, kind, room, teacher, pair. Dates: YYYY-MM-DD or DD.MM.YYYY; time: HH:MM. One row per dated lesson. Invalid data rows reject the import and leave the previous JSON untouched. Merged timetable grids, diagonal parity charts, non-evaluated formula cells, and undated schedules must be normalized beforehand. Arbitrary Excel layouts are not guaranteed. The sample and test workbooks are synthetic.

See [CHANGELOG](CHANGELOG.md). Original project: [id78200/telegram-timetable-bot](https://github.com/id78200/telegram-timetable-bot). MIT, Copyright © 2026 id78200. MIT permits commercial use provided the license and copyright notice are retained.

## 1. Run the demonstration

You need Python **3.10+**, internet access for Telegram and an installed IANA timezone database (Linux: the `tzdata` package; Windows: if absent, the official Python `tzdata` package). No other Python dependencies are required for the core bot. Create a separate test bot using the official [@BotFather](https://t.me/BotFather): `/newbot`, select a name and username. Do not use a production bot. Never share the token.

Open a terminal **in the repository directory** and run (Linux/macOS):

```sh
python3 -B -m unittest -v
python3 schedule.py --demo --output local-schedule.json
export SCHEDULE_FILE=local-schedule.json
export BOT_TIMEZONE=Europe/Moscow
python3 -B bot.py --private-test
```

Windows PowerShell (with Python installed):

```powershell
py -3 -B -m unittest -v
py -3 schedule.py --demo --output local-schedule.json
$env:SCHEDULE_FILE = 'local-schedule.json'
$env:BOT_TIMEZONE = 'Europe/Moscow'
py -3 -B bot.py --private-test
```

In `--private-test` mode, enter the token in the hidden prompt if it is not already set in the environment. Open the printed single-use start link, press Start, and search for `ИТ-101`. Only that chat can use the bot until it restarts. Do not share the link. Alternatively, set `OWNER_CHAT_ID` to your own Telegram user ID. Select Today, Week and Exams. The events are fictional; dates are fixed when the demo file is generated. Generate it again to refresh the dates. `--today 2030-01-07` selects a fixed date for testing. Stop with `Ctrl+C`.

## 2. Connect your own timetable

There are two source modes (`schedule.py`):

* `SCHEDULE_FILE=/path/to/timetable.json`: reload the local JSON after the cache expires. An external updater can replace it atomically (write a new file, then rename it).
* `SCHEDULE_URL=https://your-authorized-site/timetable.json`: fetch JSON from a fixed HTTPS endpoint; redirects are rejected. Unset `SCHEDULE_FILE` when using a URL. Never embed secrets in the URL.

Both modes use the same schema. `example.json` contains fictional data illustrating the format, not a real or current timetable. Minimal example:

```json
{
  "version": 1,
  "groups": [
    {
      "id": "it-101",
      "name": "IT-101",
      "faculty": "Computer science",
      "lessons": [
        {
          "date": "2030-01-07",
          "pair": 1,
          "start": "09:00",
          "end": "10:30",
          "subject": "Mathematics",
          "kind": "Lecture",
          "room": "101"
        }
      ],
      "exams": [
        {
          "date": "2030-01-21",
          "start": "10:00",
          "end": "11:30",
          "subject": "Mathematics",
          "kind": "Exam"
        }
      ]
    }
  ]
}
```

- `groups`: array of groups; `id` is a unique, stable ASCII identifier up to 24 characters (letters, digits, `_`, `-`); `name` is its display name; `faculty` is optional. `lessons` and `exams` are arrays, empty by default.
- Events require `date` (`YYYY-MM-DD`), `start`, `end` (`HH:MM`), and `subject`. `pair` (0–99), `kind`, `room`, and `teacher` are optional. The end time must follow the start; split events crossing midnight into two. Times are local to `BOT_TIMEZONE`.
- Include the current week, the next week and future exams; keep the contents in sync with the academic calendar. The maximum source response size is 2 MiB. For larger sources, consider partitioning through a custom adapter.
- If your institution provides an official JSON API, CSV, ICS or HTML, first obtain authorization to access it. Create an independent adapter translating it into this schema. The simplest approach is to generate a normalized local file from the official source. Alternatively, replace `ScheduleSource.load()` in `schedule.py`: it must return `dict[str, Group]` keyed by group ID, with each `Group` holding tuples of `Event` records with actual dates and times. Use `parse_timetable()` to validate your converter output. Preserve bounded caching, request limits, timeouts and secret-free logs. On errors, the bot reports unavailability instead of fabricating schedule entries.

Validate transformed data without Telegram:

```sh
python3 -c 'from schedule import parse_timetable; print(len(parse_timetable(open("local-schedule.json", "rb").read())))'
```

## 3. Configuration

All settings are environment variables; review `.env.example`. The bot **does not automatically load `.env`**: the shell or service manager supplies these variables. For permanent Linux/macOS use, copy `.env.example` to `.env`, edit it locally, and restrict permissions with `chmod 600 .env`. Replace placeholders with your values; comment out `SCHEDULE_FILE` when using a URL. Quote paths containing spaces. Then run:

```sh
set -a
. ./.env
set +a
python3 -B bot.py --public
```

On Windows, set configuration values in the PowerShell or service environment; do not keep the token in a public script or command history. Start with `--private-test` and the hidden input prompt. Public mode **requires** `EXPECTED_BOT_USERNAME` without `@`, and the token supplied in a secure environment. The bot checks the token against the expected identity and refuses to start if a webhook already exists. Run only one polling process per token.

| Variable | Purpose |
|---|---|
| `TELEGRAM_BOT_TOKEN` | Your own BotFather bot token; a secret |
| `EXPECTED_BOT_USERNAME` | Expected username, required for `--public` |
| `BOT_TIMEZONE` | IANA timezone, defaults to `Europe/Moscow` |
| `SCHEDULE_FILE` | Local JSON, defaults to `example.json` if no URL |
| `SCHEDULE_URL` | Alternative HTTPS JSON URL |
| `CACHE_SECONDS` | Cache TTL of 30–86400 seconds, default 300 |
| `OWNER_CHAT_ID` | Optional owner user ID for `--private-test` |
| `GROUP_SCHEDULE_DB` | Private SQLite subscription file, `--public` only |

## 4. Add the bot to a student group

**For students.** Find the running bot by username in Telegram, open its profile and select Add to group (or open your group's member list and add it). Choose only your student group where adding bots is permitted. The bot normally does not need administrator rights; it needs membership and permission to send text messages. If members cannot send messages, the group's administrator should grant only the needed sending permissions. Do not grant unrelated powers like deleting messages or inviting users. Adding the bot alone does not activate recurring posts.

A group administrator can issue the following command in the desired group or forum topic from their own non-anonymous account. Replace `ExampleBot` with your actual bot username and `ИТ-101` with your timetable group's exact display name or stable ID (quote names containing spaces). Examples:

```text
/schedule@ExampleBot it-101 daily today 08:00
/schedule@ExampleBot it-101 daily tomorrow 20:00
/schedule@ExampleBot it-101 daily current 08:00
/schedule@ExampleBot it-101 weekly current mon 08:00
/schedule@ExampleBot it-101 weekly next sun 18:00
```

- `daily` posts every day; `weekly` posts once a week. Both support `today`, `tomorrow`, `current` (current week) and `next` (next week).
- For `weekly`, add `mon`, `tue`, `wed`, `thu`, `fri`, `sat` or `sun` before the time. Times use 24-hour `HH:MM`, in **BOT_TIMEZONE** (Europe/Moscow by default). A new subscription applies from the next eligible time; missed days are not backfilled.
- `/schedule@ExampleBot`: help/settings; `/schedule_status@ExampleBot`: status; `/schedule_off@ExampleBot`: turn off (administrator). To change settings, repeat the configuration command. Ordinary group members can request `/today@ExampleBot`, `/tomorrow@ExampleBot`, `/week@ExampleBot` or `/nextweek@ExampleBot` after a timetable group is configured. These commands do not change the subscription. Forum topic commands and automatic messages stay in that topic; configure each topic independently.
- If commands fail, check that joining groups is enabled for the bot in [BotFather](https://t.me/BotFather) (`/setjoingroups`), it is not blocked, its sending permissions and username are correct, and the configuring user is a non-anonymous administrator. The bot verifies administrator status via `getChatAdministrators`.

**For bot operators.** Use `--public`, enable joining groups via BotFather `/setjoingroups`, and leave Group Privacy (`/setprivacy`) **enabled**; the bot ignores ordinary group conversation. In BotFather `/setcommands`, optionally register `schedule`, `schedule_status`, `schedule_off`, `today`, `tomorrow`, `week`, `nextweek` alongside `start`, `group`. Group subscriptions exist only in `--public`; `--private-test` ignores all groups. To test group delivery, use a separate test bot, your own closed group and separate database. Verify opt-in, delivery, restart, non-admin denial and opt-out before making that bot public. Never share a bot token.

The SQLite database stores only destination chat/topic IDs, timetable group ID, schedule mode/time and technical attempt dates. It stores no user IDs or conversation text. Default `.private/group-schedules.sqlite3`; configure `GROUP_SCHEDULE_DB` in a private directory (`0700` directory, `0600` file on Unix). Never publish or commit the database. Restarting with the same database preserves subscriptions. Bot removal and group-to-supergroup migration clear settings; an administrator must configure the new group explicitly. Delivery runs within five minutes of the target time while the process is available. The bot reserves delivery before sending; uncertain failures or partial multi-part sends are not blindly repeated. When the source fails, the occurrence is skipped, never fabricated. Larger deployments must respect Telegram limits: at most 1,000 subscriptions, eight topics per chat, up to 20 due deliveries per pass, and long schedules are split into up to eight messages with an explicit truncation notice when necessary.

## 5. Persistent Linux deployment

The template uses long polling; no inbound port or public IP is needed. Permit outbound HTTPS to `api.telegram.org` and the authorized schedule source. Test with a separate bot first.

Example for Linux administrators using systemd (`timetable-bot.service`):

1. Create a dedicated, unprivileged user and group `timetable-bot`, without interactive login. Install Python 3.10+ and `tzdata` using the distribution's official package manager.
2. Place `bot.py`, `schedule.py`, `group_schedule.py` and normalized JSON (if needed) in `/opt/timetable-bot`. Use verified files only; grant the service read access but not permission to change source code.
3. Create `/etc/timetable-bot.env` based on `.env.example`, with the real token and source settings, without placeholders. Owner root, mode `0600`; systemd reads it and passes the variables to the process. Do not commit the configuration file.
4. Install and start the service. These commands require authorized administrator access to **your** server:

```sh
sudo install -m 0644 timetable-bot.service /etc/systemd/system/timetable-bot.service
sudo systemctl daemon-reload
sudo systemctl enable --now timetable-bot.service
sudo systemctl status timetable-bot.service
sudo journalctl -u timetable-bot.service -n 50
```

Stop the previous bot instance before switching. Check Telegram replies, compare them against the official timetable, and monitor errors. Update the source code after tests, then `sudo systemctl restart timetable-bot.service`. For local schedule files, prefer atomic replacement by a separate authorized updater. The service creates its private `StateDirectory=timetable-bot` for SQLite, using `/var/lib/timetable-bot/group-schedules.sqlite3` by default. `ProtectSystem=strict` keeps the other code read-only; do not override the database path to an inaccessible directory.

## 6. Security and limitations

- The bot verifies personal-message senders and administrator permissions for group subscriptions, and limits each chat to 8 operations per 10 seconds, with a bound of 4096 active keys in memory. It keeps no stored message history. Public access must be explicitly enabled using `--public`.
- Use official data in accordance with its terms. Do not publish restricted timetables or students' private information. Never log URLs with secrets, commit tokens to GitHub or use somebody else's token. Revoke a compromised token in BotFather.
- This project does not support webhooks, personal reminders, change notifications or multiple simultaneous polling instances. When a source fails, stale data is not shown as fresh; verify real delivery in your infrastructure.
- Run tests with `python3 -B -m unittest -v` / `py -3 -B -m unittest -v`. Telegram calls are mocked; no HTTP source is contacted by tests. A live test using your own test bot is required before publication. Add tests for date changes, source failures and matching official timetables whenever you add an adapter.

## License

This project is released under the [MIT License](LICENSE). Retain the copyright notice and license text when reusing the software. The template includes no personal data, tokens or institution-specific branding.
