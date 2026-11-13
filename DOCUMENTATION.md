# 📖 Sakorl Telegram Notification Bot — Comprehensive Codebase Documentation

> **Project:** `Sakorl_Bot`  
> **Suite:** Sakorl Telegram Suite (Subscriber-Facing Component)  
> **Sibling Repositories:** `Sakorl_Admin` (Content Publishing), `Sakorl_Cron_Job` (Scheduled Jobs)  
> **Language / Framework:** Python 3.11+ / `python-telegram-bot` v22+ / `pydantic` v2+  
> **Repository Root:** `/Users/sivutra/Documents/Sakorl/Sakorl_Bot`

---

## 📑 Table of Contents

1. [Executive Summary & Purpose](#1-executive-summary--purpose)
2. [System Architecture & Core Patterns](#2-system-architecture--core-patterns)
3. [Repository File Map & Module Inventory](#3-repository-file-map--module-inventory)
4. [Domain Models & Data Specifications](#4-domain-models--data-specifications)
5. [Subsystems Deep Dive](#5-subsystems-deep-dive)
   - [5.1 Configuration & Environment (`config.py`)](#51-configuration--environment-configpy)
   - [5.2 Topic Registry & Slug Engine (`core/topics.py`)](#52-topic-registry--slug-engine-coretopicspy)
   - [5.3 Persistence & Atomic Storage (`core/storage.py`)](#53-persistence--atomic-storage-corestoragepy)
   - [5.4 Fan-Out Engine & Album Collector (`core/relay.py`)](#54-fan-out-engine--album-collector-corerelaypy)
   - [5.5 Lifecycle Controller & Auto-Sleep (`core/lifecycle.py`)](#55-lifecycle-controller--auto-sleep-corelifecyclepy)
   - [5.6 HTTP Control API & Dashboard (`core/control_api.py`)](#56-http-control-api--dashboard-corecontrol_apipy)
   - [5.7 UI, Keyboards & Deep Linking (`core/keyboards.py`, `core/links.py`, `core/subscription_ui.py`, `core/messages.py`)](#57-ui-keyboards--deep-linking)
   - [5.8 Event Handlers (`handlers/`)](#58-event-handlers-handlers)
6. [End-to-End Execution Flows](#6-end-to-end-execution-flows)
   - [Flow A: Member Onboarding & Topic Selection](#flow-a-member-onboarding--topic-selection)
   - [Flow B: Supergroup Message Fan-Out & Album Buffering](#flow-b-supergroup-message-fan-out--album-buffering)
   - [Flow C: On-Demand Wake / Sleep via HTTP API](#flow-c-on-demand-wake--sleep-via-http-api)
7. [Concurrency, Fault Tolerance & Rate Limiting](#7-concurrency-fault-tolerance--rate-limiting)
8. [Configuration & Environment Reference](#8-configuration--environment-reference)
9. [Test Suite Architecture](#9-test-suite-architecture)
10. [Deployment & Operations](#10-deployment--operations)

---

## 1. Executive Summary & Purpose

The **Sakorl Telegram Notification Bot** is an event-driven, subscriber-facing microservice designed for Telegram Supergroups operating as Forums (with Topics). 

### The Problem It Solves
High-volume community supergroups suffer from notification fatigue. Members miss crucial announcements (such as scholarship deadlines or hackathon registrations) because they mute the entire group, or they get distracted by unrelated chatter.

### The Solution
The bot establishes a personal, 1-on-1 notification channel with each community member:
1. Members start a private conversation with the bot and select topics matching their interests (e.g., *Scholarships*, *Internships*, *Hackathons*).
2. The bot listens for incoming posts across all topics in the monitored supergroup.
3. When a post appears in a registered topic, the bot executes a high-speed, rate-limited fan-out relay to delivering the post directly to each subscriber's direct messages.
4. Delivered messages feature interactive buttons to open the discussion in the original forum thread or instantly unsubscribe from that specific topic.

---

## 2. System Architecture & Core Patterns

The application operates as a dual-runtime process: an asynchronous `asyncio` event loop running the Telegram bot, paired with a daemonized multi-threaded HTTP server (`ThreadingHTTPServer`) for operational management.

```mermaid
flowchart TB
    subgraph Telegram Cloud
        TG_GROUP["Telegram Supergroup\n(Forum Topics)"]
        TG_USER["Community Subscriber\n(Private Chat)"]
        TG_API["Telegram Bot API\n(api.telegram.org)"]
    end

    subgraph Sakorl Notification Bot Process
        subgraph Main Thread - asyncio Event Loop
            BOT_APP["PTB Application Engine\n(AIORateLimiter, Handlers)"]
            GROUP_LISTENER["Supergroup Listener\n(handlers/group.py)"]
            ALBUM_COLLECTOR["MediaGroupCollector\n(Window Buffering)"]
            RELAY_ENGINE["Relay Engine\n(Semaphore, Retry, Fan-out)"]
            CONTROLLER["BotController\n(Lifecycle & Idle Timer)"]
            CMD_HANDLERS["Command & Callback Handlers\n(handlers/commands.py, callbacks.py)"]
        end

        subgraph Daemon Thread - HTTP Server
            CONTROL_API["ControlApiServer\n(ThreadingHTTPServer :8080)"]
            DASHBOARD["Admin Dashboard & Probes\n(/health, /wake, /sleep, /status)"]
        end

        subgraph In-Memory & Storage
            STORE["SubscriptionStore\n(Thread-Safe RLock)"]
            DATA_FILE[("data/subscriptions.json\nAtomic os.replace")]
            REGISTRY["TopicRegistry\n(Immutable Config)"]
        end
    end

    TG_GROUP -->|Post update| TG_API
    TG_USER <-->|/start, buttons| TG_API
    TG_API <-->|Long Polling getUpdates| BOT_APP

    BOT_APP --> GROUP_LISTENER
    BOT_APP --> CMD_HANDLERS
    GROUP_LISTENER -->|Album message| ALBUM_COLLECTOR
    GROUP_LISTENER -->|Single post| RELAY_ENGINE
    ALBUM_COLLECTOR -->|Flushed batch| RELAY_ENGINE

    RELAY_ENGINE -->|Fetch recipients| STORE
    RELAY_ENGINE -->|copyMessage / forwardMessage| TG_API

    CMD_HANDLERS <-->|Upsert / Toggle / Read| STORE
    STORE <-->|Atomic JSON write| DATA_FILE

    DASHBOARD -->|asyncio.run_coroutine_threadsafe| CONTROLLER
    DASHBOARD -->|Thread-safe read| STORE
```

### Key Architectural Patterns
- **Start-on-Demand / Zero-Cost Idle:** Designed for serverless/container hosts (Render, Railway, Fly.io). The HTTP daemon stays alive on free tiers; a single HTTP GET to `/wake?token=...` wakes the container and initiates Telegram polling. An configurable idle timer (`AUTO_SLEEP_MINUTES`) halts polling during inactivity.
- **Atomic State Persistence:** The state store maintains memory-first data structures guarded by `threading.RLock`, periodically persisting to disk via `subscriptions.json.tmp` and `os.replace` to guarantee POSIX atomic swaps without file corruption.
- **Album Buffering via Windowing:** Telegram dispatches multi-image albums as discrete messages sharing a `media_group_id`. The bot utilizes a sliding collection window (`MediaGroupCollector`) to aggregate images before fanning them out as cohesive albums (`copy_messages` / `forward_messages`).
- **Resilient Fan-Out with Self-Healing:** The broadcast engine bounds concurrent outgoing network tasks with an `asyncio.Semaphore`, integrates backoff on Telegram `RetryAfter` (429), and automatically marks subscribers as `blocked = True` upon detecting permanent delivery errors (`Forbidden`, `chat not found`, `user is deactivated`), eliminating dead weight from subsequent broadcasts.

---

## 3. Repository File Map & Module Inventory

```
Sakorl_Bot/
├── bot.py                  # Process bootstrap, handler wiring, error handling & teardown
├── config.py               # Pydantic-based environment parsing, validation & helper predicates
├── Dockerfile              # Python 3.12-slim production image with /health check
├── docker-compose.yml      # Container orchestration with volume mounts for persistent data
├── pytest.ini              # Pytest testpaths and asyncio configuration
├── requirements.txt        # Runtime dependencies (python-telegram-bot, pydantic, dotenv)
├── README.md               # User & operator setup guide
│
├── core/                   # Core business logic, engine components & storage
│   ├── control_api.py      # HTTP server, token auth, dashboard rendering & health endpoints
│   ├── keyboards.py        # Inline keyboard builders (picker, post controls, shortcuts)
│   ├── lifecycle.py        # BotController managing polling states, auto-sleep & statistics
│   ├── links.py            # Forum permalink builder and t.me deep-link generators
│   ├── messages.py         # HTML message templates, prompts, guides & stats copy
│   ├── relay.py            # Broadcast fan-out engine, album collector & delivery logic
│   ├── storage.py          # Subscriber models and atomic JSON persistence store
│   ├── subscription_ui.py  # Render/refresh utilities for the topic selection menu
│   └── topics.py           # Topic specification, slugification and TopicRegistry
│
├── handlers/               # Telegram event dispatchers
│   ├── callbacks.py        # Callback query handler (toggle, select all, clear, done, unsubscribe)
│   ├── commands.py         # Command handlers (/start, /topics, /mysubs, /stop, /id, /stats, /sleep)
│   └── group.py            # Supergroup message listener, topic resolution, deduplication & stale post filtering
│
└── tests/                  # 115 Unit & Integration tests
    ├── fakes.py            # Test doubles (FakeBot, StubUpdater, StubApplication, StubController)
    ├── test_config.py       # Configuration parser & validator tests
    ├── test_control_api.py  # HTTP endpoints, token authentication & dashboard tests
    ├── test_group.py        # Supergroup listener, deduplication & album flusher tests
    ├── test_handlers.py     # Command & callback logic tests
    ├── test_keyboards.py    # Inline keyboard layout & callback namespace tests
    ├── test_lifecycle.py    # Polling state transitions & auto-sleep timer tests
    ├── test_links.py        # Permalink generation for public/private supergroups
    ├── test_relay.py        # Fan-out engine, rate limit backoff & album relay tests
    ├── test_storage.py      # Atomic file writing, thread safety & subscriber CRUD tests
    └── test_topics.py       # Topic DSL parser, category grouping & slug collision tests
```

---

## 4. Domain Models & Data Specifications

The application relies on `pydantic.BaseModel` to provide validated, typed schemas across its subsystems.

### 4.1 Topic Model (`core/topics.py`)

Represents a single monitored forum topic or supergroup channel.

```python
class Topic(BaseModel):
    thread_id: int              # Telegram message_thread_id (0 for General / plain supergroup)
    name: str                   # Human-readable title (e.g. "Scholarships")
    category: str = "Interests" # Logical category for UI grouping (e.g. "Field", "Event Type")
    emoji: str = "📌"           # Visual icon displayed on buttons and lists
    key: str = ""               # URL-safe slug for deep links (e.g. "scholarships")
```

### 4.2 Subscriber Model (`core/storage.py`)

Represents a community member who has engaged with the bot.

```python
class Subscriber(BaseModel):
    user_id: int                # Telegram numeric user ID (primary identity)
    username: Optional[str]     # Telegram @handle (stored for reporting only)
    first_name: str = ""        # First name for personalized greetings
    topics: List[int] = []      # List of subscribed topic thread_ids
    blocked: bool = False       # Set to True if user blocked the bot or account deleted
    delivered_count: int = 0    # Total count of broadcast deliveries received
    created_at: float           # Unix timestamp of first contact
    updated_at: float           # Unix timestamp of last interaction
```

### 4.3 Relay Metrics Models (`core/relay.py`)

```python
class RelayResult(BaseModel):
    topic_name: str
    thread_id: int
    message_count: int = 1
    recipients: int = 0
    delivered: int = 0
    blocked: int = 0
    failed: int = 0
    post_link: Optional[str] = None
    duration: float = 0.0

class RelayStats(BaseModel):
    relayed_posts: int = 0
    delivered_messages: int = 0
    failed_messages: int = 0
    blocked_users: int = 0
    last_relay_at: Optional[float] = None
    last_topic: Optional[str] = None
    history: List[str] = []     # Rolling tail of last 20 relay summaries
```

### 4.4 Persistence Schema (`data/subscriptions.json`)

Subscriptions are stored on disk in a JSON dictionary keyed by the subscriber's stringified user ID:

```json
{
  "987654321": {
    "user_id": 987654321,
    "username": "sokha_dev",
    "first_name": "Sokha",
    "topics": [12, 21],
    "blocked": false,
    "delivered_count": 14,
    "created_at": 1731211200.0,
    "updated_at": 1731215400.0
  }
}
```

---

## 5. Subsystems Deep Dive

### 5.1 Configuration & Environment (`config.py`)

The configuration layer uses `pydantic` and `dotenv` to parse and validate runtime settings.

- **Defensive Type Parsing:** Dedicated helper functions (`parse_bool`, `parse_int`, `parse_float`, `parse_choice`, `parse_admin_ids`) sanitize inputs, apply minimum constraints, and fall back to safe defaults without crashing.
- **Chat Matching Logic (`BotConfig.watches_chat`):** Matches incoming group updates against `SOURCE_CHAT_ID`. If empty, any group containing the bot is accepted. If a username (`@groupname`) is specified, resolution is deferred to the group handler.
- **Control URL Builder (`BotConfig.control_url`):** Combines `PUBLIC_BASE_URL`, an endpoint path (e.g. `/wake`), and the `CONTROL_TOKEN` query parameter to generate ready-to-click administrator links.

### 5.2 Topic Registry & Slug Engine (`core/topics.py`)

Forum topics are declared in `.env` using a domain-specific format.

#### Topic DSL Format
```ini
# thread_id | Display Name | Category | Emoji
TELEGRAM_TOPICS=12|Scholarships|Field|🎓;13|Internships|Field|💼;20|Workshops|Event Type|🛠️
```
*Also supports compact notation: `12:Scholarships;13:Internships`.*

#### Parsing & Slug Collision Resolution
- `GENERAL_TOPIC_THREAD_ID = 0`: Normalizes messages without a thread ID (such as the forum General topic or regular non-forum groups).
- `slugify(value)`: Produces lowercase, alphanumeric-hyphenated slugs capped at 24 characters.
- **Collision Deduplication:** If two topics produce identical slugs (e.g. two topics named "Workshops"), the parser appends `-2`, `-3` to ensure deep links remain deterministic. Duplicate `thread_id` values are rejected with logged warnings.
- `TopicRegistry`: Provides $O(N)$ indexed lookup utilities (`by_thread_id`, `by_key`, `resolve`, `grouped`, `labels_for`).

### 5.3 Persistence & Atomic Storage (`core/storage.py`)

`SubscriptionStore` provides an in-memory database wrapped with a re-entrant thread lock (`threading.RLock`) for concurrent access from both Telegram handlers and the HTTP control thread.

#### Atomic Write Guarantee
To prevent corrupting subscription records during power cuts or container kills, saves are performed atomically:
1. Serialize the dictionary to `{persistence_file}.tmp`.
2. Flush to disk via `json.dump`.
3. Invoke `os.replace({persistence_file}.tmp, {persistence_file})`. Under POSIX and Windows NT, `os.replace` is an atomic filesystem operation.

#### Blocked User Handling
When a delivery fails because a user blocked the bot (`telegram.error.Forbidden`), `mark_blocked(user_id, True)` sets the `blocked` flag. The query method `newsletter_list(thread_id)` automatically filters out blocked users:
```python
def newsletter_list(self, thread_id: int) -> List[Subscriber]:
    with self._lock:
        return [
            sub for sub in self._subscribers.values()
            if thread_id in sub.topics and not sub.blocked
        ]
```
If that user later messages the bot (e.g. `/start`), `upsert_user` resets `blocked = False`, instantly restoring their subscription.

### 5.4 Fan-Out Engine & Album Collector (`core/relay.py`)

Handles high-throughput message broadcasts to subscribers.

#### Delivery Modes
1. `copy` (Default): Uses `bot.copy_message` (or `bot.copy_messages`). Re-sends the content under the bot's identity. Essential for private groups where forwarding is restricted, and enables inline keyboard attachment.
2. `forward`: Uses `bot.forward_message` (or `bot.forward_messages`). Retains Telegram's "Forwarded from [Group Name]" header. Does not support inline keyboards.

#### Bounded Concurrency Fan-Out
Broadcasting to hundreds of subscribers simultaneously could exhaust sockets or trigger Telegram 429 errors. The fan-out engine combines two rate-limiting tiers:
1. `ApplicationBuilder.rate_limiter(AIORateLimiter)`: Governs global Telegram API limits (30 msg/sec overall, 20 msg/min per group).
2. `asyncio.Semaphore(config.broadcast_concurrency)`: Restricts in-flight parallel coroutines within the bot process (default: 8), with an optional `broadcast_delay` (default: 0.05s).

#### Album Buffering (`MediaGroupCollector`)
Albums sent in Telegram arrive as discrete messages with identical `media_group_id` values.
- On first arrival, `MediaGroupCollector.add` creates a timer task waiting for `MEDIA_GROUP_WINDOW` seconds (default: 1.5s).
- Subsequent items append their message IDs to the bucket.
- Once the window elapses, the bucket triggers `flush_callback`, sorting message IDs and invoking `bot.copy_messages` / `bot.forward_messages`.

### 5.5 Lifecycle Controller & Auto-Sleep (`core/lifecycle.py`)

`BotController` isolates the polling lifecycle from process execution.

- **State Machine:** `idle` $\leftrightarrow$ `starting` $\rightarrow$ `running` $\leftrightarrow$ `stopping`.
- **Idempotent Transitions:** Calling `start_polling` while already running is a harmless no-op.
- **Activity Tracking (`touch()`):** Every group message, command, or relay updates `last_activity`.
- **Auto-Sleep Timer (`serve_forever`):** An internal watchdog periodically evaluates `time.time() - last_activity`. If the elapsed time exceeds `AUTO_SLEEP_MINUTES * 60`, polling is stopped cleanly with `stop_polling(actor="idle-timer")`.

### 5.6 HTTP Control API & Dashboard (`core/control_api.py`)

A lightweight HTTP server powered by Python's built-in `http.server.ThreadingHTTPServer`.

#### Endpoint Catalog
| Endpoint | Method | Auth Required | Purpose |
| :--- | :---: | :---: | :--- |
| `/health` | GET | None | Docker/Cloud container liveness probe (returns 200 `OK`). |
| `/` | GET | Optional | Landing page confirming server is online. With valid `token`, renders admin dashboard. |
| `/status` | GET | If token set | Returns JSON status snapshot or HTML view based on `Accept` header or `?format=json`. |
| `/wake` | GET / POST | If token set | Starts Telegram polling (`controller.start_polling`). Idempotent. |
| `/sleep` | GET / POST | **Always** | Stops Telegram polling (`controller.stop_polling`). Disabled if no `CONTROL_TOKEN` is set. |

#### Security & Authentication
- Authentication supports query parameter `?token=<secret>` or HTTP header `X-Control-Token: <secret>`.
- Token comparison uses constant-time string matching (`hmac.compare_digest`) to resist timing attacks.
- Asymmetric Policy: `/wake` and `/status` allow unauthenticated access when `CONTROL_TOKEN` is unset (facilitating local testing), whereas `/sleep` is strictly disabled unless `CONTROL_TOKEN` is configured.

#### Cross-Thread Async Scheduling
The HTTP request runs on a daemon thread. To execute controller methods on the main thread's event loop, it utilizes:
```python
future = asyncio.run_coroutine_threadsafe(coroutine_factory(), loop)
return future.result(timeout=45.0)
```

### 5.7 UI, Keyboards & Deep Linking

#### Interactive Interest Picker (`core/keyboards.py`, `core/subscription_ui.py`)
- Topics are rendered 2-per-row (`TOPICS_PER_ROW = 2`).
- Checkbox marks visually indicate state: `✅` (subscribed) or `☑️` (unsubscribed).
- Bulk actions: "✨ Select all" and "🧹 Clear all" buttons dynamically appear based on current selection state.
- Callback namespace is kept compact to stay well within Telegram's 64-byte limit:
  - `sub:tog:<thread_id>` (Toggle)
  - `sub:all` (Select All)
  - `sub:none` (Clear All)
  - `sub:done` (Save & Close)
  - `sub:off:<thread_id>` (Unsubscribe from Post)
  - `sub:open` (Re-open Picker)
  - `sub:noop` (Category Header Separator)

#### Post Controls
Every single-message broadcast in `copy` mode attaches an inline keyboard:
- `[🔗 Open in group]`: Direct permalink to the original post in the supergroup forum topic.
- `[🔕 Unsubscribe from <Topic>]`: Instant one-tap removal from that topic's Newsletter List.

#### Deep Linking Engine (`core/links.py`)
- Standard: `https://t.me/<bot>?start=subscribe` $\rightarrow$ Opens chat, renders welcome and picker.
- Topic Pre-Select: `https://t.me/<bot>?start=sub_<slug>` $\rightarrow$ Immediately subscribes user to the topic, then displays picker for further adjustments.
- Bulk Pre-Select: `https://t.me/<bot>?start=sub_all` $\rightarrow$ Subscribes user to every configured topic.

### 5.8 Event Handlers (`handlers/`)

- `handlers/commands.py`:
  - `/start`: Registers subscriber, parses deep-link argument, sends welcome copy and picker. Redirects to private chat if executed inside a group.
  - `/topics` & `/mysubs`: Opens the picker or prints current subscription list.
  - `/stop`: Clears all subscriptions for the calling user.
  - `/id`: Utility reporting chat ID, user ID, and topic thread ID. When invoked inside a topic, formats a ready-to-paste `TELEGRAM_TOPICS` line.
  - `/stats`: Admin-only command generating operational metrics, audience size, topic subscriber counts, and wake URL.
  - `/sleep`: Admin-only command stopping polling from inside Telegram.
  - `fallback_private_message`: Greets users who send text messages and guides them to `/topics`.
- `handlers/callbacks.py`:
  - Dispatches button presses, mutates `SubscriptionStore`, updates message text in place (`edit_message_text`), or strips the unsubscribe button after use (`_strip_unsubscribe_button`).
- `handlers/group.py`:
  - Intercepts supergroup messages.
  - Validates `_is_watched_chat`.
  - Filters out bot's own posts, stale posts older than `MAX_BACKLOG_MINUTES`, and unlisted topic IDs.
  - Deduplicates via `_already_relayed` LRU cache (500 items).
  - Routes albums to `MediaGroupCollector` and single posts to `relay_post`.

---

## 6. End-to-End Execution Flows

### Flow A: Member Onboarding & Topic Selection

```mermaid
sequenceDiagram
    autonumber
    actor Member as Community Member
    participant TG as Telegram App
    participant Bot as bot.py / Handlers
    participant Store as SubscriptionStore
    participant Disk as data/subscriptions.json

    Member->>TG: Clicks deep link (t.me/SakorlBot?start=sub_scholarships)
    TG->>Bot: Update: /start sub_scholarships (ChatType=Private)
    Bot->>Store: upsert_user(user_id, username, first_name)
    Store->>Disk: Atomic write (os.replace)
    Bot->>Store: subscribe(user_id, thread_id=12)
    Store->>Disk: Atomic write
    Bot->>TG: Send welcome message + confirmation
    Bot->>TG: Send Interest Picker Keyboard (Scholarships marked ✅)

    Member->>TG: Taps "☑️ Hackathons" (callback: sub:tog:21)
    TG->>Bot: CallbackQuery(data="sub:tog:21")
    Bot->>Store: toggle(user_id, 21) -> True
    Bot->>TG: answerCallbackQuery("🔔 Added: Hackathons")
    Bot->>TG: editMessageText (Picker refreshed, Hackathons now ✅)

    Member->>TG: Taps "💾 Save my interests" (callback: sub:done)
    TG->>Bot: CallbackQuery(data="sub:done")
    Bot->>Store: get_topics(user_id)
    Bot->>TG: editMessageText ("✅ All set! You are now subscribed...")
```

---

### Flow B: Supergroup Message Fan-Out & Album Buffering

```mermaid
sequenceDiagram
    autonumber
    actor Admin as Group Admin
    participant Supergroup as Sakorl Supergroup (Topic 12)
    participant GroupHandler as handlers/group.py
    participant Collector as MediaGroupCollector
    participant Relay as core/relay.py
    participant Store as SubscriptionStore
    participant Subscriber as Subscriber (Private Chat)

    Admin->>Supergroup: Posts announcement with 2 photos (Album)
    Supergroup->>GroupHandler: Update: Message 1 (media_group_id="mg_99", thread_id=12)
    GroupHandler->>GroupHandler: _is_watched_chat() == True
    GroupHandler->>GroupHandler: TopicRegistry.by_thread_id(12) -> "Scholarships"
    GroupHandler->>Collector: add("mg_99", topic, chat, message_1)
    Note over Collector: Starts 1.5s timer window

    Supergroup->>GroupHandler: Update: Message 2 (media_group_id="mg_99", thread_id=12)
    GroupHandler->>Collector: add("mg_99", topic, chat, message_2)

    Note over Collector: 1.5s window elapses -> Trigger flush callback
    Collector->>Relay: relay_post(topic, message_ids=[1, 2])
    Relay->>Store: newsletter_list(thread_id=12)
    Store-->>Relay: [Subscriber_A, Subscriber_B]

    par Deliver to Subscriber A
        Relay->>Subscriber: copy_messages(chat_id=A, message_ids=[1, 2])
        Subscriber-->>Relay: OK
    and Deliver to Subscriber B (Blocked)
        Relay->>Subscriber: copy_messages(chat_id=B, message_ids=[1, 2])
        Subscriber-->>Relay: 403 Forbidden (Bot was blocked)
        Relay->>Store: mark_blocked(user_id=B, True)
    end

    Relay->>Store: bump_delivered([Subscriber_A])
    Relay->>GroupHandler: RelayResult(delivered=1, blocked=1, failed=0)
```

---

### Flow C: On-Demand Wake / Sleep via HTTP API

```mermaid
sequenceDiagram
    autonumber
    actor Admin as Administrator
    participant Browser as Web Browser
    participant HTTP as ControlApiServer (:8080)
    participant Loop as Main asyncio Event Loop
    participant Controller as BotController
    participant Updater as PTB Application / Updater

    Admin->>Browser: Opens https://host/wake?token=SECRET
    Browser->>HTTP: GET /wake?token=SECRET
    HTTP->>HTTP: hmac.compare_digest(token, CONTROL_TOKEN) -> Valid
    HTTP->>Loop: asyncio.run_coroutine_threadsafe(start_polling)
    Loop->>Controller: start_polling(actor="control-link")
    Controller->>Updater: updater.start_polling()
    Controller-->>HTTP: {"ok": true, "state": "running"}
    HTTP->>Browser: 200 OK (Renders HTML Dashboard: Status RUNNING)

    Note over Controller,Updater: Bot is now listening to Telegram updates

    Admin->>Browser: Opens https://host/sleep?token=SECRET
    Browser->>HTTP: GET /sleep?token=SECRET
    HTTP->>Loop: asyncio.run_coroutine_threadsafe(stop_polling)
    Loop->>Controller: stop_polling(actor="control-link")
    Controller->>Updater: updater.stop()
    Controller-->>HTTP: {"ok": true, "state": "idle"}
    HTTP->>Browser: 200 OK (Renders HTML Dashboard: Status IDLE)
```

---

## 7. Concurrency, Fault Tolerance & Rate Limiting

| Threat / Operational Hazard | Mitigation Strategy | Implementation Point |
| :--- | :--- | :--- |
| **Telegram API 429 Flood Control** | Two-tiered rate limiting: `AIORateLimiter` handles global dispatch ceilings; retry loop catches `telegram.error.RetryAfter` and pauses execution before retrying. | `bot.py` (`create_bot_application`), `core/relay.py` (`deliver_to_subscriber`) |
| **Out-of-Memory / Connection Exhaustion** | Bounded `asyncio.Semaphore(config.broadcast_concurrency)` constrains parallel dispatch tasks per relay batch. | `core/relay.py` (`relay_post`) |
| **Dead Subscriber Bottlenecks** | Immediate error discrimination: `Forbidden` or `BadRequest` hints (`chat not found`, `deactivated`) mark the user as blocked, skipping them in future broadcasts. | `core/relay.py` (`PERMANENT_FAILURE_HINTS`), `core/storage.py` (`newsletter_list`) |
| **Data Corruption on Process Crash** | Zero in-place overwriting: JSON persistence writes to `.tmp` first, then executes atomic `os.replace`. | `core/storage.py` (`_save`) |
| **Race Conditions Across Threads** | `threading.RLock` protects all subscriber mutations and read queries against concurrent access by the HTTP thread and Telegram loop. | `core/storage.py` (`SubscriptionStore`) |
| **Stale Backlog Floods on Wake** | Posts older than `MAX_BACKLOG_MINUTES` are ignored on startup/wake, preventing notification blasts after downtime. | `handlers/group.py` (`_is_stale`) |
| **Duplicate Delivery Loops** | An LRU `OrderedDict` (`RELAYED_CACHE_SIZE = 500`) caches `(chat_id, message_id, revision)` triplets to prevent re-delivering posts. | `handlers/group.py` (`_already_relayed`) |

---

## 8. Configuration & Environment Reference

| Environment Variable | Type | Default | Description |
| :--- | :---: | :---: | :--- |
| **`BOT_TOKEN`** | `str` | *(Required)* | Telegram Bot API token obtained from [@BotFather](https://t.me/BotFather). |
| **`TELEGRAM_TOPICS`** | `str` | *(Required)* | Topic definitions in format `thread_id\|Name\|Category\|Emoji`, separated by `;` or newlines. |
| **`SOURCE_CHAT_ID`** | `str` | `""` | Source supergroup ID (`-100...`) or `@username`. Empty = relays from any group the bot belongs to. |
| **`ADMIN_IDS`** | `str` | `""` | Comma-separated list of Telegram user IDs permitted to access `/stats` and `/sleep`. |
| **`START_MODE`** | `str` | `"auto"` | `"auto"`: starts polling on boot; `"manual"`: keeps polling idle until `/wake` is requested. |
| **`CONTROL_TOKEN`** | `str` | `""` | Secret authorization token for HTTP `/wake`, `/sleep`, and `/status`. |
| **`PUBLIC_BASE_URL`** | `str` | `""` | External URL of the bot service (used to render wake links in logs and `/stats`). |
| **`CONTROL_PORT`** | `int` | `8080` | Port for the HTTP control server (`PORT` environment variable takes precedence on cloud hosts). |
| **`AUTO_SLEEP_MINUTES`** | `int` | `0` | Inactivity minutes before stopping polling to conserve resources (`0` = disabled). |
| **`DROP_PENDING_UPDATES`**| `bool`| `false`| Whether to drop queued Telegram updates received during downtime upon waking. |
| **`MAX_BACKLOG_MINUTES`** | `int` | `0` | Discards queued posts older than $N$ minutes on wake (`0` = process all). |
| **`DELIVERY_MODE`** | `str` | `"copy"` | `"copy"`: re-sends posts as bot (supports controls); `"forward"`: standard forward. |
| **`ATTACH_POST_CONTROLS`**| `bool`| `true` | Appends "Open in group" and "Unsubscribe" buttons to single delivered posts. |
| **`BROADCAST_CONCURRENCY`**| `int` | `8` | Maximum concurrent delivery coroutines during fan-out. |
| **`BROADCAST_DELAY`** | `float`| `0.05` | Artificial delay (in seconds) between individual user deliveries. |
| **`RELAY_EDITS`** | `bool`| `false`| If `true`, relays post edits as fresh deliveries. |
| **`MEDIA_GROUP_WINDOW`** | `float`| `1.5` | Album buffer duration (in seconds) before flushing grouped media. |
| **`COMMUNITY_NAME`** | `str` | `"our community"` | Community display name used across welcome messages and help copy. |
| **`WELCOME_EXTRA`** | `str` | `""` | Custom HTML paragraph appended to the `/start` welcome greeting. |
| **`PERSISTENCE_FILE`** | `str` | `"data/subscriptions.json"` | Filesystem path for JSON subscription persistence. |

---

## 9. Test Suite Architecture

The test suite contains **115 unit and integration tests** built on `pytest` and `pytest-asyncio`. It runs completely offline without network dependencies.

```bash
# Execute full test suite
.venv/bin/pytest -v
```

### Test Doubles (`tests/fakes.py`)
- `FakeBot`: Replaces Telegram's API client. Captures outgoing calls (`copied`, `copied_groups`, `forwarded`, `sent`), measures attempt counts, and simulates transient or permanent network exceptions (`Forbidden`, `RetryAfter`, `NetworkError`).
- `StubUpdater` & `StubApplication`: Lightweight substitutes for PTB application primitives to test lifecycle transitions (`start`, `stop`, `shutdown`) without event-loop overhead.
- `StubController`: Stand-in controller for testing handler interactions.

### Test Coverage Matrix
```text
tests/
├── test_config.py       (8 tests)   - Type coercion, defaults, chat watch matching, URL building
├── test_control_api.py  (9 tests)   - HTTP routing, token verification, JSON/HTML rendering, 403/404
├── test_group.py        (13 tests)  - Group message filtering, topic resolution, album buffering, deduplication
├── test_handlers.py     (23 tests)  - All commands (/start, /stop, /stats), deep-link payloads, button callbacks
├── test_keyboards.py    (8 tests)   - Grid chunking, headers, bulk actions, callback formatting
├── test_lifecycle.py    (9 tests)   - State machine, touch updates, auto-sleep idle timer, stats snapshots
├── test_links.py        (6 tests)   - Forum permalinks (public vs private supergroups), deep links
├── test_relay.py        (16 tests)  - Fan-out concurrency, RetryAfter backoff, Forbidden blocking, album relay
├── test_storage.py      (11 tests)  - Subscriber CRUD, atomic file swapping, lock concurrency, topic metrics
└── test_topics.py       (12 tests)  - DSL parsing, slug generation, duplicate key handling, thread lookups
```

---

## 10. Deployment & Operations

### Container Deployment (Docker & Compose)

The application includes a production-ready `Dockerfile` and `docker-compose.yml`.

```bash
# 1. Configure environment
cp .env.example .env
nano .env

# 2. Start container daemon
docker compose up -d --build

# 3. View streaming logs
docker compose logs -f
```

The data directory `./data` is mounted to `/app/data` to ensure persistent storage across container restarts. Port `8080` is exposed for the control dashboard and liveness health checks.

### Cloud Deployment (Render, Railway, Fly.io)
1. Deploy as a **Web Service** (not a worker) so HTTP traffic reaches port `8080`.
2. Configure environment variables in the cloud dashboard.
3. Attach a persistent volume at `/app/data` to preserve `subscriptions.json`.
4. Point the platform health check probe to `GET /health`.
5. Provide administrators with the `/wake` URL to resume the container on demand.

