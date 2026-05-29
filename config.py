"""
config.py — All bot settings live here.

Think of this file like a control panel for the bot. Instead of hunting
through the code to change server addresses or schedules, you edit values
in BotConfig below.

Settings can also be overridden via environment variables, which is useful
when deploying to a server where you don't want credentials in code files.

Usage:
    from config import BotConfig
    cfg = BotConfig()
    print(cfg.server)  # → "irc.libera.chat"
"""

import os
from dataclasses import dataclass, field

# Import the schedule types so config.py can build them directly.
# We import here (not at the top of announcer.py) to avoid circular imports.
from announcer import AnnounceMode, ChannelSchedule


@dataclass
class BotConfig:
    """
    All configuration for the NewsBot in one place.

    Dataclasses auto-generate __init__, __repr__, etc. — less boilerplate.

    Each field has a sensible default. Override with environment variables:
        export IRC_SERVER=irc.freenode.net
        python main.py
    """

    # ── IRC Connection ──────────────────────────────────────────────────────

    server: str = field(
        default_factory=lambda: os.getenv("IRC_SERVER", "irc.libera.chat")
    )
    """The IRC server hostname to connect to."""

    port: int = field(
        default_factory=lambda: int(os.getenv("IRC_PORT", "6697"))
    )
    """IRC port. 6697 = TLS (recommended). 6667 = plaintext."""

    use_ssl: bool = field(
        default_factory=lambda: os.getenv("IRC_SSL", "true").lower() == "true"
    )
    """Whether to use TLS encryption for the IRC connection."""

    nickname: str = field(
        default_factory=lambda: os.getenv("IRC_NICK", "NewsBot")
    )
    """The bot's IRC nickname."""

    realname: str = field(
        default_factory=lambda: os.getenv("IRC_REALNAME", "News Headline Bot")
    )
    """The 'real name' shown in /WHOIS responses."""

    nickserv_password: str = field(
        default_factory=lambda: os.getenv("IRC_NICKSERV_PASSWORD", "")
    )
    """Optional NickServ password. Leave empty if nick is unregistered."""

    channels: list = field(
        default_factory=lambda: os.getenv("IRC_CHANNELS", "#news,#bots").split(",")
    )
    """
    Channels to join. Set as comma-separated env var:
        export IRC_CHANNELS="#news,#python,#myserver"
    """

    # ── Bot Behavior ────────────────────────────────────────────────────────

    command_prefix: str = field(
        default_factory=lambda: os.getenv("BOT_PREFIX", "!")
    )
    """Prefix for bot commands. Default '!' means users type !news, !help."""

    announce_on_join: bool = field(
        default_factory=lambda: os.getenv("BOT_ANNOUNCE_JOIN", "true").lower() == "true"
    )
    """If True, greet the channel with available commands when joining."""

    default_source: str = field(
        default_factory=lambda: os.getenv("NEWS_DEFAULT_SOURCE", "apnews")
    )
    """
    Which news source to use when none is specified in !news.
    Must be a key in NewsBot.scrapers: "apnews", "google", or "rss:<name>".
    """

    default_headline_count: int = field(
        default_factory=lambda: int(os.getenv("NEWS_DEFAULT_COUNT", "5"))
    )
    """Headlines to show per !news command by default (1–10)."""

    # ── Admin Access Control ────────────────────────────────────────────────

    admin_nicks: list = field(
        default_factory=lambda: [
            n.strip()
            for n in os.getenv("BOT_ADMIN_NICKS", "").split(",")
            if n.strip()
        ]
    )
    """
    IRC nicks allowed to run privileged commands via private message.

    Set via environment variable (comma-separated):
        export BOT_ADMIN_NICKS="alice,bob"

    Or hard-code them here:
        admin_nicks = ["alice", "bob"]

    Admin commands are ONLY accepted via private message (not in channels),
    so they can't be accidentally triggered by other users watching.

    Matching is case-insensitive. The list can be changed at runtime
    with !admin add / !admin remove.
    """

    admin_require_nickserv: bool = field(
        default_factory=lambda: os.getenv("BOT_ADMIN_REQUIRE_NICKSERV", "true").lower() == "true"
    )
    """
    If True (default), admin identity is verified by checking the nick's
    NickServ account via WHOIS, not just their current nickname.

    WHY THIS MATTERS:
      On IRC, anyone can set their nick to "alice". If we only check the
      nickname, an impersonator could gain admin access the moment the real
      Alice disconnects.

      With NickServ verification, we check that the nick is *identified*
      to the matching registered account — meaning they had to supply the
      correct NickServ password to their IRC client.

      Analogy: nick-only is a name tag check; NickServ is a photo ID check.

    Set to False on servers without NickServ, or for quick local testing.
    """

    admin_password: str = field(
        default_factory=lambda: os.getenv("BOT_ADMIN_PASSWORD", "")
    )
    """
    Optional extra password admins must supply with !auth <password>
    before any privileged commands are accepted in a given session.

    Think of it as a PIN on top of the NickServ ID check.

    Leave empty to skip this step (NickServ auth alone is sufficient).

    IMPORTANT: Do not hard-code real passwords here. Use the env var:
        export BOT_ADMIN_PASSWORD="your-secret-passphrase"
    """

    admin_session_timeout: int = field(
        default_factory=lambda: int(os.getenv("BOT_ADMIN_SESSION_TIMEOUT", "3600"))
    )
    """
    Seconds before a password-authenticated admin session expires.
    Default is 3600 (1 hour). Ignored if admin_password is empty.
    After expiry the admin must run !auth again.
    """

    # ── Auto-Announce Schedules ──────────────────────────────────────────────

    auto_announce_schedules: dict = field(
        default_factory=lambda: {
            # ----------------------------------------------------------------
            # Pre-configured auto-announce schedules, one per channel.
            # These start automatically when the bot connects.
            #
            # You can also create/modify schedules at runtime via IRC:
            #   !announce set #channel fixed 3600
            #   !announce set #channel random 1800 7200
            #   !announce set #channel scheduled 08:00,18:00
            #
            # Leave this dict empty ({}) to start with no auto-announce.
            # ----------------------------------------------------------------

            # Example 1: Post to #news every hour (FIXED mode)
            # "#news": ChannelSchedule(
            #     mode=AnnounceMode.FIXED,
            #     interval_secs=3600,    # every 60 minutes
            #     source="apnews",
            #     count=5,
            # ),

            # Example 2: Post to #bots at a random time between 30–120 min (RANDOM mode)
            # "#bots": ChannelSchedule(
            #     mode=AnnounceMode.RANDOM,
            #     min_secs=1800,         # at least 30 minutes
            #     max_secs=7200,         # at most 2 hours
            #     source="google",
            #     count=3,
            # ),

            # Example 3: Post to #daily-news at specific times (SCHEDULED mode)
            # "#daily-news": ChannelSchedule(
            #     mode=AnnounceMode.SCHEDULED,
            #     times=["08:00", "12:00", "18:00"],  # morning, noon, evening
            #     source="apnews",
            #     count=5,
            # ),
        }
    )
    """
    Per-channel auto-announce schedules loaded at startup.

    Three modes are available (see announcer.py for full details):

      FIXED     — Post every N seconds on the dot.
                  Like a cuckoo clock: reliable, predictable.

      RANDOM    — Pick a random delay between min and max each time.
                  Like a surprise delivery: you know it's coming, not when.

      SCHEDULED — Post at specific HH:MM times each day.
                  Like morning/evening newspaper editions.

    All schedules can also be created or modified at runtime via IRC:
      !announce set #channel fixed 3600
      !announce set #channel random 1800 7200
      !announce set #channel scheduled 08:00,12:00,18:00

    Optional per-schedule overrides:
      source=<name>  — which news source to use (default: default_source)
      count=<n>      — how many headlines (1–10, default: default_headline_count)
    """

    # ── RSS Feeds ───────────────────────────────────────────────────────────

    rss_feeds: dict = field(
        default_factory=lambda: {
            # Named RSS feeds become sources accessible as rss:<name>.
            # e.g. !news rss:bbc  or  !announce set #news fixed 3600 source=rss:bbc
            "bbc":     "http://feeds.bbci.co.uk/news/rss.xml",
            "reuters": "https://feeds.reuters.com/reuters/topNews",
            "hn":      "https://news.ycombinator.com/rss",
        }
    )
    """
    Named RSS/Atom feeds.
    Format: { "display_name": "https://feed.url/rss.xml" }
    Add your own to make them available as sources.
    """
