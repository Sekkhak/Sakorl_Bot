# 🔔 Sakorl Telegram Notification Bot

A private notification bot for the Sakorl community supergroup. Members start a
private chat with the bot, pick the topics they care about — fields such as
*Scholarships* or *Internships*, and event types such as *Workshops* or
*Hackathons* — and from then on every new post in those topics is delivered
straight to them. Nobody has to scroll a busy group to avoid missing an
opportunity, and nobody is notified about things they did not ask for.

This is the **subscriber-facing** bot of the Sakorl suite. It is a sibling of
`Sakorl_Admin` (which administrators use to compose and publish posts) and
`Sakorl_Cron_Job`.

---

## 📋 Features

- 👋 **Welcome message & interest prompt:** the first `/start` greets the user, explains what the bot does, and immediately asks which topics they want to follow.
- 🎯 **Multi-select interest picker:** topics are grouped by category (*Field*, *Event Type*, …) and toggled with one tap; "Select all" and "Clear all" are there for the impatient.
- 📬 **Per-topic Newsletter Lists:** every topic of the Telegram Topic List owns its own list of subscribed users, and a post only ever reaches the list of the topic it was posted in.
- 🔗 **One-tap onboarding links:** `https://t.me/<bot>?start=sub_<topic>` opens the private chat and subscribes the user in a single step — ideal for pinning inside the group.
- 🖼️ **Faithful relay:** text, photos, videos, documents, GIFs and whole albums are delivered with their formatting intact, with an *Open in group* button and a one-tap unsubscribe.
- 🚦 **Self-healing delivery list:** a user who blocks the bot is flagged automatically and skipped by later broadcasts, so one blocked user never slows the fan-out.
- 🛡️ **Rate-limit aware:** built on `AIORateLimiter` with bounded concurrency and automatic flood-control backoff, well inside Telegram's 30 messages/second ceiling.
- 🔌 **Start-on-demand server:** the host does not need to run 24/7. Administrators open one link to wake the server and start the bot; an optional idle timer puts it back to sleep.
- 📊 **Operational visibility:** a private status dashboard and an admin-only `/stats` command report subscriber counts per topic, delivery totals and uptime.

---

## 🏗️ Architecture & Workflow

### Subscribing

```text
[ Community member (private chat) ]
          │
          │ 1. /start  (or a ?start=sub_<topic> deep link)
          ▼
[ Sakorl Notification Bot ]
          │
          │ 2. Welcome message + interest picker built from the
          │    Telegram Topic List in the environment file
          ▼
[ Member taps the topics they want ]
          │
          │ 3. Their Telegram user id (and username, for display)
          │    is saved to the Newsletter List of each chosen topic
          ▼
[ data/subscriptions.json ]
```

### Delivering

```text
[ Sakorl Community Supergroup ]
          │
          │ 1. A new post appears in a forum topic
          ▼
[ Sakorl Notification Bot ]
          │
          │ 2. Check the topic of origin (message_thread_id)
          │ 3. Unlisted topic?  →  ignore
          │ 4. Look up that topic's Newsletter List
          ▼
[ Private chat of every subscriber ]
          └─► The post, plus "🔗 Open in group" and "🔕 Unsubscribe"
```

### Project layout

```text
Sakorl_Bot/
├── bot.py                   Entry point: wiring, handler registration, lifecycle
├── config.py                Environment parsing and validation
├── core/
│   ├── topics.py            Telegram Topic List model, parsing and lookups
│   ├── storage.py           Newsletter Lists with atomic JSON persistence
│   ├── relay.py             Fan-out engine, album buffering, delivery errors
│   ├── keyboards.py         Interest picker and post controls
│   ├── messages.py          All user-facing copy (HTML)
│   ├── subscription_ui.py   Rendering and refreshing the picker
│   ├── links.py             Topic permalinks and subscribe deep links
│   ├── lifecycle.py         Start/stop polling, status snapshots, idle timer
│   └── control_api.py       HTTP wake/sleep/status API and dashboard
├── handlers/
│   ├── commands.py          /start, /topics, /mysubs, /stop, /help, /id, /stats, /sleep
│   ├── callbacks.py         Interest picker and unsubscribe buttons
│   └── group.py             Supergroup listener → relay
└── tests/                   115 unit tests
```

---

## ⚠️ Operating Requirements

These constraints come from Telegram itself or from how the project is hosted.
They are not bugs, and the first one cannot be worked around.

### 1. Members must contact the bot first

**Telegram forbids a bot from sending the first message to a user.** A member
must open the private chat and press *Start* before the bot can deliver
anything to them. There is no API, permission or workaround that bypasses this.

Practically, this means onboarding has to pull people to the bot. Pin a message
in the group with a subscribe link (`https://t.me/<your_bot>?start=subscribe`),
or a per-topic link in each topic — one tap opens the chat, starts it, and
subscribes.

### 2. The supergroup's topics must be clearly defined

Every topic the bot should watch needs an entry in `TELEGRAM_TOPICS` with a
stable thread id and a clear name. A post in a topic that is not listed is
ignored, which is what makes the list the single source of truth.

Group privacy must also be **disabled** for the bot (`@BotFather` →
`/setprivacy` → *Disable*), or the bot will only see commands and will never
see the posts it is meant to relay.

### 3. The server does not run 24/7

The Telegram Bot *server* (the host) is separate from the Telegram *bot* (this
code). The server only needs to be online while the bot is in use, which keeps
the project free to run.

To start a session, every administrator opens the control link given to them by
the technical team:

```text
https://<your-host>/wake?token=<CONTROL_TOKEN>
```

That single request both wakes a suspended host and starts the bot listening.
`https://<your-host>/sleep?token=...` stops it again, and
`AUTO_SLEEP_MINUTES` can stop it automatically after a quiet period.

> **While the bot is asleep, posts are not lost.** Telegram queues updates for
> roughly 24 hours, so posts made during the downtime are delivered on the next
> wake. Set `MAX_BACKLOG_MINUTES` if you would rather drop stale ones, or
> `DROP_PENDING_UPDATES=true` to ignore the backlog entirely.

---

## ⚙️ Configuration Reference

Create a `.env` file from the example:

```bash
cp .env.example .env
```

### Required

| Variable | Description | Example |
| :--- | :--- | :--- |
| `BOT_TOKEN` | Bot API token from [@BotFather](https://t.me/BotFather) | `123456789:ABCdef…` |
| `TELEGRAM_TOPICS` | The Telegram Topic List (see below) | `12\|Scholarships\|Field\|🎓;20\|Hackathons\|Event Type\|🏆` |
| `SOURCE_CHAT_ID` | Supergroup to watch. Empty = any group the bot is in | `-1001234567890` |
| `ADMIN_IDS` | Comma-separated admin user ids, for `/stats` and `/sleep` | `123456789,987654321` |

### Server lifecycle

| Variable | Default | Description |
| :--- | :---: | :--- |
| `START_MODE` | `auto` | `auto` starts listening at boot; `manual` waits for `/wake` |
| `CONTROL_TOKEN` | — | Secret for the control API. **Without it `/sleep` is disabled and `/wake` is public** |
| `PUBLIC_BASE_URL` | — | Public URL of the host; used to print the wake link in logs and `/stats` |
| `CONTROL_PORT` | `8080` | Local port for the control API (`PORT` wins on cloud hosts; `0` disables it) |
| `AUTO_SLEEP_MINUTES` | `0` | Stop listening after this many idle minutes (`0` = never) |
| `DROP_PENDING_UPDATES` | `false` | Discard posts made while the server was down |
| `MAX_BACKLOG_MINUTES` | `0` | Ignore queued posts older than this on wake (`0` = deliver all) |

### Delivery

| Variable | Default | Description |
| :--- | :---: | :--- |
| `DELIVERY_MODE` | `copy` | `copy` re-sends the post as the bot (works for private groups, allows buttons); `forward` keeps the "Forwarded from" header |
| `ATTACH_POST_CONTROLS` | `true` | Attach *Open in group* and *Unsubscribe* buttons |
| `BROADCAST_CONCURRENCY` | `8` | Subscribers messaged in parallel |
| `BROADCAST_DELAY` | `0.05` | Pause in seconds between sends |
| `RELAY_EDITS` | `false` | Also deliver edited posts |
| `MEDIA_GROUP_WINDOW` | `1.5` | Seconds spent collecting an album before sending it |

### Presentation & storage

| Variable | Default | Description |
| :--- | :---: | :--- |
| `COMMUNITY_NAME` | `our community` | Used in the welcome message and help guide |
| `WELCOME_EXTRA` | — | Extra paragraph appended to the welcome message (HTML) |
| `PERSISTENCE_FILE` | `data/subscriptions.json` | Where the Newsletter Lists are stored |

### The Telegram Topic List format

One entry per topic, separated by `;` or a newline:

```text
thread_id | Display Name | Category | Emoji
```

Only `thread_id` and `Display Name` are required. `Category` groups topics in
the interest picker; `Emoji` decorates the button.

```ini
TELEGRAM_TOPICS=12|Scholarships|Field|🎓;13|Internships|Field|💼;20|Workshops|Event Type|🛠️;21|Hackathons|Event Type|🏆
```

A compact `thread_id:Name` form is also accepted. `thread_id` `0` means the
forum's **General** topic — and is the only valid id for a non-forum group,
which lets the bot work as a simple single-channel newsletter too.

Invalid entries are skipped with a warning at startup rather than crashing the
bot, so one typo cannot take the whole service down.

---

## 🚀 Setup

### 1. Create the bot

1. Message [@BotFather](https://t.me/BotFather) → `/newbot` → copy the `BOT_TOKEN`.
2. **Disable privacy mode** → `/setprivacy` → select your bot → **Disable**.
   Without this the bot cannot read posts in the group.
3. Optional: `/setdescription` and `/setuserpic` so the private chat looks trustworthy.

### 2. Add the bot to the supergroup

Add it as a member (administrator is not required, but harmless). If the group
restricts who may read history, make it an administrator.

### 3. Find the chat id and the topic thread ids

Run `/id` **inside each topic** of the group. The bot replies with the chat id,
the topic's thread id, and a ready-to-paste `TELEGRAM_TOPICS` line:

```text
🆔 Telegram Identifier Information
• Chat ID: -1001234567890
• Topic Thread ID: 20

Topic List entry for your .env:
20|Topic Name|Field|📌
```

(Telegram does not hand the bot the topic's title, so replace `Topic Name`
with the real one before pasting.)

Alternatively, long-press a topic → *Copy Link* → the number after
`/c/<chat>/` is the thread id.

### 4. Configure and run

```bash
cp .env.example .env
nano .env          # BOT_TOKEN, TELEGRAM_TOPICS, SOURCE_CHAT_ID, ADMIN_IDS, CONTROL_TOKEN
```

---

## 📦 Deployment

### Method 1: Local / VPS (Python 3.11+ recommended)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python bot.py
```

The startup log reports the loaded topic list, the admin ids and the wake link,
and flags anything suspicious:

```text
INFO - Telegram Topic List loaded with 4 topic(s):
INFO -   • thread 12    Scholarships    category=Field        key=scholarships
INFO -   • thread 20    Hackathons      category=Event Type   key=hackathons
INFO - Watching source supergroup: -1001234567890
INFO - Control API listening on 0.0.0.0:8080
INFO - Administrators can start the bot at: https://…/wake?token=…
```

### Method 2: Docker Compose

```bash
cp .env.example .env
docker compose up -d --build
docker compose logs -f
```

The control dashboard is then at <http://localhost:8080/>. The `./data`
directory is mounted as a volume, so subscriptions survive rebuilds.

### Method 3: Free cloud host (Render, Railway, Fly.io …)

Deploy as a **Web Service** (not a background worker) so the platform routes
HTTP to the control API:

1. Point the service at this repository; the `Dockerfile` is picked up automatically.
2. Set the environment variables from your `.env`, and set `PUBLIC_BASE_URL` to the service URL.
3. Mount a persistent disk at `/app/data` so the Newsletter Lists are not lost on redeploy.
4. Share `https://<service>.onrender.com/wake?token=<CONTROL_TOKEN>` with the administrators.

Free tiers suspend idle services; opening the wake link resumes the host and
starts the bot in one step. Keep `START_MODE=auto` for that behaviour.

> 🔐 **The wake link contains a secret.** Treat it like a password: share it in
> a private admin channel, never in the public group. Rotate `CONTROL_TOKEN` if
> it leaks.

---

## 🔌 Control API

| Endpoint | Token required | Purpose |
| :--- | :---: | :--- |
| `GET /` | No | Public landing page confirming the server is online (no subscriber data) |
| `GET /?token=…` | — | Full status dashboard: per-topic subscriber counts, delivery totals, controls |
| `GET /health` | No | Plain-text liveness probe for the host's health checks |
| `GET /wake?token=…` | If configured | **Start the bot.** This is the link administrators open |
| `GET /sleep?token=…` | **Always** | Stop the bot, keeping the web process alive |
| `GET /status?token=…&format=json` | If configured | Machine-readable status snapshot |

Stopping is the only action a stranger could misuse, so `/sleep` always
requires `CONTROL_TOKEN` and is disabled when none is set. `/wake` is
idempotent: several administrators can open the link at once and the bot starts
exactly once.

---

## 📝 Using the Bot

### For community members

| Command | What it does |
| :--- | :--- |
| `/start` | Welcome message and the interest picker |
| `/topics` (or `/interests`) | Change the selected topics |
| `/mysubs` (or `/subscriptions`) | Show the current notification list |
| `/stop` (or `/unsubscribe`) | Leave every Newsletter List |
| `/help` | What the bot does, the available topics, and the commands |
| `/id` | Show your Telegram id and this chat's id |

Each delivered post also carries a **🔕 Unsubscribe from \<topic\>** button, so
leaving a single list never requires finding a command.

### For administrators

| Command | What it does |
| :--- | :--- |
| `/stats` | Subscriber count per topic, audience totals, uptime, session delivery figures, and the wake link |
| `/sleep` | Stop the bot from inside Telegram (only the control link can wake it again) |
| `/id` | Inside a topic: print its thread id and a ready-made `TELEGRAM_TOPICS` entry |

### Onboarding links to pin in the group

| Link | Effect |
| :--- | :--- |
| `https://t.me/<bot>?start=subscribe` | Opens the chat and shows the picker |
| `https://t.me/<bot>?start=sub_scholarships` | Subscribes to one topic, then shows the picker |
| `https://t.me/<bot>?start=sub_all` | Subscribes to every topic |

The topic key is the slug printed in the startup log (`key=scholarships`).

---

## 🗄️ Data & Privacy

Subscriptions live in a single JSON file (`PERSISTENCE_FILE`), written
atomically via a temporary file and `os.replace`, and loaded back into memory at
startup. Each record holds the user id, username and first name, the subscribed
thread ids, a delivery counter and a `blocked` flag.

A subscriber is keyed by **user id**, not username: Telegram only accepts a
numeric chat id when sending a private message, and usernames can change at any
time. The username is kept for display in `/stats` only.

Members can erase themselves at any time with `/stop`, which empties their
subscription list. The bot stores no message content and no contact details
beyond what Telegram attaches to their updates.

---

## 🧪 Running Unit Tests

```bash
pytest -v
```

The suite covers topic-list parsing, Newsletter List storage and persistence,
permalink building, keyboard rendering, the fan-out engine (including blocked
users, flood-control retries and album batching), the command and callback
handlers, the group listener, the server lifecycle and the control API pages —
all without touching the network.

```text
115 passed
```

---

## 🧯 Troubleshooting

| Symptom | Cause and fix |
| :--- | :--- |
| Posts are never relayed | Group privacy is still enabled. `@BotFather` → `/setprivacy` → **Disable**, then remove and re-add the bot to the group. |
| Only some topics are relayed | The topic's thread id is missing from `TELEGRAM_TOPICS`. Run `/id` in that topic and add the printed line. |
| `Ignoring message from unwatched chat` in the log | `SOURCE_CHAT_ID` does not match the group. Compare it with the id `/id` prints. |
| A member gets nothing | They never pressed *Start*, or they blocked the bot (`/stats` counts them under "Blocked / unreachable"). They must send `/start` again. |
| `Bot is not running` on the dashboard | Open `/wake?token=…`. If it was `START_MODE=manual`, this is expected after every boot. |
| `/sleep` returns 403 | `CONTROL_TOKEN` is not set on the server; set one and redeploy. |
| Albums arrive as separate photos | Increase `MEDIA_GROUP_WINDOW` (slow networks can spread album updates over more than 1.5 s). |

---

## 📄 License
MIT License. Free for personal and commercial use.
