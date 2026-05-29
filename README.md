# NewsBot — IRC News Headline Bot

An IRC bot that fetches and announces news headlines from **AP News**,
**Google News**, and any **RSS/Atom feed** you configure. Written in Python 3,
using a virtual environment for clean dependency management.

---

## Quick Start

```bash
# 1. Clone or download the project
cd newsbot/

# 2. Run setup (creates virtualenv, installs packages)
chmod +x setup.sh && ./setup.sh

# 3. Edit config.py with your IRC server details
#    OR use environment variables (see Configuration below)

# 4. Start the bot
chmod +x start.sh && ./start.sh
```

---

## Project Structure

```
newsbot/
├── main.py          ← Entry point — run this to start the bot
├── newsbot.py       ← The IRC bot class (handles connections & commands)
├── scrapers.py      ← News fetchers (APNews, Google News, RSS)
├── config.py        ← All settings (edit this or use env vars)
├── requirements.txt ← Python dependencies
├── setup.sh         ← Creates virtualenv & installs packages
└── start.sh         ← Activates virtualenv & runs the bot
```

### How it fits together (the "newspaper delivery" analogy)

```
  You (IRC user)
       │
       │ !news apnews 5
       ▼
  NewsBot (newsbot.py)          ← Listens for commands in IRC channels
       │
       │ calls fetch()
       ▼
  APNewsScraper (scrapers.py)   ← Goes out and gets the news
       │
       │ HTTP GET
       ▼
  apnews.com                    ← The actual website
       │
       │ HTML response
       ▼
  BeautifulSoup                 ← Reads and parses the HTML
       │
       │ [{"title": "...", "url": "..."}, ...]
       ▼
  NewsBot                       ← Posts each headline to the IRC channel
```

---

## IRC Commands

All commands use the prefix defined in `config.py` (default: `!`).

| Command | Description | Example |
|---------|-------------|---------|
| `!news` | Fetch headlines from the default source | `!news` |
| `!news <source>` | Fetch from a specific source | `!news apnews` |
| `!news <source> <count>` | Fetch N headlines (1–10) | `!news google 3` |
| `!sources` | List all available news sources | `!sources` |
| `!help` | Show command help | `!help` |

### Available Sources

| Source Name | Description |
|-------------|-------------|
| `apnews` | AP News homepage headlines (web scraping) |
| `google` | Google News top stories (via RSS) |
| `rss:bbc` | BBC News RSS feed |
| `rss:reuters` | Reuters top news RSS |
| `rss:hn` | Hacker News RSS |

Add your own RSS feeds in `config.py` under `rss_feeds`.

---

## Configuration

Edit `config.py` directly, **or** set environment variables before running.
Environment variables take precedence over the defaults in the file.

### Key Settings

| Setting | Env Variable | Default | Description |
|---------|-------------|---------|-------------|
| IRC server | `IRC_SERVER` | `irc.libera.chat` | Hostname of the IRC server |
| Port | `IRC_PORT` | `6697` | 6697=TLS, 6667=plaintext |
| Use SSL | `IRC_SSL` | `true` | Encrypt the connection |
| Nickname | `IRC_NICK` | `NewsBot` | The bot's IRC username |
| Channels | `IRC_CHANNELS` | `#news,#bots` | Comma-separated channel list |
| NickServ password | `IRC_NICKSERV_PASSWORD` | *(empty)* | Register your nick on Libera |
| Command prefix | `BOT_PREFIX` | `!` | Character before commands |
| Default source | `NEWS_DEFAULT_SOURCE` | `apnews` | Used when source is omitted |
| Default count | `NEWS_DEFAULT_COUNT` | `5` | Headlines shown by default |
| Auto-announce interval | `NEWS_AUTO_INTERVAL` | `0` (off) | Seconds between auto-posts |

### Example with env vars

```bash
IRC_SERVER=irc.libera.chat \
IRC_CHANNELS="#mynews,#bots" \
IRC_NICK="HeadlineBot" \
NEWS_DEFAULT_SOURCE="google" \
NEWS_DEFAULT_COUNT=3 \
./start.sh
```

### Adding Custom RSS Feeds

In `config.py`, add entries to the `rss_feeds` dict:

```python
rss_feeds = {
    "bbc":      "http://feeds.bbci.co.uk/news/rss.xml",
    "reuters":  "https://feeds.reuters.com/reuters/topNews",
    "hn":       "https://news.ycombinator.com/rss",
    # Add your own:
    "nytimes":  "https://rss.nytimes.com/services/xml/rss/nyt/HomePage.xml",
    "techcrunch": "https://techcrunch.com/feed/",
}
```

Then access them as: `!news rss:nytimes`

---

## Auto-Announce Mode

Set `NEWS_AUTO_INTERVAL` to post headlines automatically at a fixed interval:

```bash
# Post headlines every hour (3600 seconds)
NEWS_AUTO_INTERVAL=3600 ./start.sh
```

The bot will post to all configured channels. Set to `0` to disable (default).

---

## Troubleshooting

**Bot connects but doesn't join channels:**
- Check that `IRC_CHANNELS` starts with `#`
- Make sure the channels exist on the server

**"No headlines found" from AP News:**
- AP News may have changed their HTML structure
- Try `!news google` or `!news rss:bbc` as alternatives
- Open `scrapers.py` → `APNewsScraper` and update the CSS selectors

**SSL connection errors:**
- Try `IRC_SSL=false IRC_PORT=6667` for plaintext (less secure)
- Or install: `pip install pyOpenSSL`

**Bot gets disconnected frequently:**
- The `irc` library has automatic reconnect built in; check server logs
- Some servers require SASL auth — add support if needed

---

## Dependencies

| Package | Purpose |
|---------|---------|
| `irc` | IRC protocol client (connect, send/receive messages) |
| `requests` | HTTP client (download web pages) |
| `beautifulsoup4` | HTML parser (extract data from web pages) |
| `lxml` | Fast HTML parser backend for BeautifulSoup |
| `feedparser` | RSS/Atom feed parser |
| `pyOpenSSL` | TLS/SSL support for encrypted IRC connections |

---

## Inspiration

Inspired by [feedie](https://github.com/meigrafd/feedie) by meigrafd —
a clean, minimal IRC RSS bot. This project extends the concept with
direct web scraping (not just RSS), a cleaner config system, and
more detailed documentation.

---

## Auto-Announce: Automatic Headline Posting

The bot can post headlines to channels automatically on three schedule types. Each channel gets its own independent schedule.

### The three modes

| Mode | Behaviour | Analogy |
|------|-----------|---------|
| `fixed` | Post every N seconds exactly | Cuckoo clock |
| `random` | Random delay between min and max each time | Surprise newspaper drop |
| `scheduled` | Post at specific clock times each day | Morning/evening editions |

### IRC commands (`!announce`)

```
!announce status                        — show all channel schedules
!announce start [#channel]             — start a configured schedule
!announce stop  [#channel]             — pause a running schedule
!announce set [#channel] fixed <secs>             — every N seconds
!announce set [#channel] random <min> <max>        — random interval
!announce set [#channel] scheduled <HH:MM,HH:MM>  — daily clock times
!announce help                          — show this reference
```

Optional flags that can follow any `set` command:

```
source=<name>   override the news source for this channel
count=<n>       override headline count (1–10)
```

### Examples

```irc
# Post every hour from AP News
!announce set #news fixed 3600 source=apnews count=5
!announce start #news

# Surprise post somewhere between 30 min and 2 hours from Google
!announce set #bots random 1800 7200 source=google count=3
!announce start #bots

# Morning and evening editions at 8am and 6pm
!announce set #daily-news scheduled 08:00,18:00 count=5
!announce start #daily-news

# Check everything
!announce status

# Pause without losing the schedule
!announce stop #news
```

### Pre-configuring schedules in `config.py`

Uncomment (and edit) examples in the `auto_announce_schedules` dict to have
schedules active from the moment the bot connects, without any IRC commands:

```python
auto_announce_schedules = {
    "#news": ChannelSchedule(
        mode=AnnounceMode.FIXED,
        interval_secs=3600,
        source="apnews",
        count=5,
    ),
    "#daily-news": ChannelSchedule(
        mode=AnnounceMode.SCHEDULED,
        times=["08:00", "12:00", "18:00"],
        source="apnews",
        count=5,
    ),
}
```

Runtime `!announce set` changes are not persisted across restarts — edit `config.py` to make them permanent.

---

## Admin Access Control

Privileged commands are only accepted via **private message** from nicks in the admin list. They are silently redirected in public channels so other users don't see them.

### Configuration

**In `config.py`** (or set environment variables):

```python
admin_nicks = ["yournick"]          # who can admin the bot
admin_require_nickserv = True       # verify identity via NickServ WHOIS (recommended)
admin_password = ""                 # optional extra passphrase (!auth <pw>)
admin_session_timeout = 3600        # seconds before password session expires
```

**Via environment variables:**
```bash
export BOT_ADMIN_NICKS="alice,bob"
export BOT_ADMIN_PASSWORD="my-secret-passphrase"   # optional
export BOT_ADMIN_REQUIRE_NICKSERV="true"
```

### How identity verification works

IRC nicks can be impersonated — anyone can set their nick to "alice". The bot uses a layered defence:

| Layer | What it checks | Analogy |
|-------|---------------|---------|
| Nick list | Is the nick in `admin_nicks`? | Name tag |
| NickServ WHOIS (default on) | Is the nick identified to a matching services account? | Photo ID |
| Session password (optional) | Did they run `!auth <password>` this session? | PIN code |

When NickServ auth is enabled, the bot sends a `/WHOIS` the first time an admin command arrives. The IRC server responds with the account name; if it doesn't match the nick, access is denied. Results are cached for 5 minutes and cleared on nick changes.

### Admin commands (private message only)

**Session management:**
```
!auth <password>    — start admin session (only needed if admin_password is set)
!deauth             — end your session
```

**Admin list:**
```
!admin list         — show all admin nicks
!admin add <nick>   — grant admin to a nick (runtime only; not saved to config)
!admin remove <nick>— revoke admin from a nick
!admin status       — show NickServ and session state for each admin
```

**Scheduling (same as !announce, but PM-only):**
```
!announce status
!announce start <#channel>
!announce stop  <#channel>
!announce set <#channel> fixed|random|scheduled ...
!announce help
```

**Bot control:**
```
!join <#channel>            — make the bot join a channel
!part <#channel> [message]  — make the bot leave a channel
!say  <#channel> <text>     — post a message to a channel
!quit [message]             — disconnect and shut down
```

### Example session

```
you → bot:  !auth mysecretpassphrase
bot → you:  Authenticated. Session valid for 60 minutes.

you → bot:  !announce set #news fixed 3600 source=apnews count=5
bot → you:  ✓ Schedule set for #news: [enabled] FIXED every 1h | source=apnews count=5
            Use !announce start #news to activate it.

you → bot:  !announce start #news
bot → you:  ✓ Started for #news: [enabled] FIXED every 1h | source=apnews count=5

you → bot:  !admin list
bot → you:  Admins (1): you

you → bot:  !quit Restarting for update.
bot → you:  Shutting down: Restarting for update.
```

### Security notes

- `!admin add` changes apply only at runtime; restart reverts to `config.py`. To make additions permanent, add the nick to `admin_nicks` in `config.py`.
- Never hard-code `admin_password` in `config.py`. Use the `BOT_ADMIN_PASSWORD` environment variable.
- NickServ verification requires that admins are registered and identified on the IRC network (standard on Libera.chat, Freenode etc.).
- Turn off `admin_require_nickserv` only for trusted private servers without NickServ.
