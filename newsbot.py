#!/usr/bin/env python3
"""
newsbot.py — An IRC bot that fetches and announces news headlines.

Think of this bot like a newspaper delivery person for IRC channels.
It connects to an IRC server, watches for commands, and when asked,
goes out to fetch the latest headlines and brings them back.

It also supports automatic delivery on fixed, random, or scheduled
intervals — configurable per-channel, even while the bot is running.

ADMIN ACCESS:
  Privileged commands (scheduling, joining/parting channels, shutdown)
  are only accepted via *private message* from a nick in the admin list.
  Identity is verified via NickServ WHOIS by default (see admin.py).

Architecture:
  ┌─────────────┐     ┌──────────────┐     ┌──────────────────┐
  │  IRC Server │◄───►│  NewsBot     │────►│  News Sources    │
  │  (channel)  │     │  (this file) │     │  APNews / GNews  │
  └─────────────┘     └──────────────┘     │  / RSS Feeds     │
                             │             └──────────────────┘
                    ┌────────┴────────┐
             ┌──────▼──────┐  ┌──────▼──────┐
             │AutoAnnouncer│  │AdminManager │
             │(scheduling) │  │(access ctrl)│
             └─────────────┘  └─────────────┘
"""

import irc.bot
import irc.strings
import logging
import time
import threading

from config import BotConfig
from scrapers import APNewsScraper, GoogleNewsScraper, RSSFeedScraper
from announcer import AutoAnnouncer, AnnounceMode, ChannelSchedule, parse_schedule_from_args
from admin import AdminManager

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("newsbot")


class NewsBot(irc.bot.SingleServerIRCBot):
    """
    The main IRC bot class.

    Public commands (usable by anyone in a channel):
      !news [source] [count]   — fetch headlines on demand
      !sources                 — list available sources
      !help                    — show help

    Admin commands (private message only, must be in admin list):
      !auth <password>         — authenticate session (if password configured)
      !deauth                  — end admin session
      !admin list              — show current admin nicks
      !admin add <nick>        — add an admin nick at runtime
      !admin remove <nick>     — remove an admin nick at runtime
      !admin status            — show each admin's session state
      !announce <subcommand>   — control auto-announcement schedules
      !join <#channel>         — make the bot join a channel
      !part [#channel] [msg]   — make the bot leave a channel
      !quit [message]          — disconnect and shut down
      !say <#channel> <text>   — make the bot say something in a channel
    """

    def __init__(self, config: BotConfig):
        self.config = config
        server_list = [(config.server, config.port)]
        super().__init__(server_list, config.nickname, config.realname)

        # ── News scrapers ──────────────────────────────────────────────────
        self.scrapers = {
            "apnews": APNewsScraper(),
            "google": GoogleNewsScraper(),
        }
        for name, url in config.rss_feeds.items():
            self.scrapers[f"rss:{name}"] = RSSFeedScraper(url)

        # ── Auto-announcer ─────────────────────────────────────────────────
        self.announcer = AutoAnnouncer(
            post_fn=self.say,
            scrapers=self.scrapers,
            default_source=config.default_source,
            default_count=config.default_headline_count,
        )
        for channel, sched in config.auto_announce_schedules.items():
            self.announcer.set_schedule(channel, sched)

        # ── Admin manager ──────────────────────────────────────────────────
        self.admin = AdminManager(
            admin_nicks=config.admin_nicks,
            require_nickserv_auth=config.admin_require_nickserv,
            session_password=config.admin_password,
            session_timeout_secs=config.admin_session_timeout,
        )

        # Pending WHOIS lookups: { nick_lower → True }
        # We track which nicks we've sent a WHOIS for so we don't spam
        # the server with duplicate requests.
        self._pending_whois: set[str] = set()

        logger.info(
            "NewsBot initialized. Server=%s:%d Nick=%s Channels=%s Admins=%s",
            config.server, config.port, config.nickname,
            config.channels, config.admin_nicks,
        )

    # ─── IRC Event Handlers ────────────────────────────────────────────────

    def on_welcome(self, connection, event):
        """Connected — identify with NickServ and join channels."""
        logger.info("Connected. Joining channels...")
        if self.config.nickserv_password:
            connection.privmsg("NickServ", f"IDENTIFY {self.config.nickserv_password}")
            time.sleep(1)
        for channel in self.config.channels:
            connection.join(channel)
        self.announcer.start_all()

    def on_join(self, connection, event):
        """Bot (or someone else) joined a channel."""
        nick = event.source.nick
        channel = event.target
        if nick == self.connection.get_nickname():
            logger.info("Joined %s", channel)
            if self.config.announce_on_join:
                p = self.config.command_prefix
                self.say(
                    channel,
                    f"Hello! I'm {self.config.nickname}. "
                    f"Use {p}news <source> for headlines | {p}help for commands.",
                )

    def on_nick(self, connection, event):
        """
        Someone changed their nick. Invalidate their WHOIS cache entry
        so stale account info isn't used for the new nick.

        Analogy: if someone swaps name tags, we need to re-check their ID.
        """
        old_nick = event.source.nick
        self.admin.invalidate_whois(old_nick)
        logger.debug("Nick change: %s → %s (WHOIS cache cleared)", old_nick, event.target)

    def on_quit(self, connection, event):
        """Someone disconnected. Clear their WHOIS cache and session."""
        nick = event.source.nick
        self.admin.invalidate_whois(nick)
        self.admin.deauth(nick)

    def on_pubmsg(self, connection, event):
        """
        Public channel message. Only non-privileged commands are handled here.
        Admin commands are intentionally ignored in public channels to prevent
        accidental exposure or execution.
        """
        message = event.arguments[0].strip()
        channel = event.target
        sender_nick = event.source.nick

        if not message.startswith(self.config.command_prefix):
            return

        parts = message[len(self.config.command_prefix):].split()
        if not parts:
            return

        command = parts[0].lower()
        args = parts[1:]

        # Public commands — anyone can use these
        if command == "news":
            self._handle_news_command(channel, sender_nick, args)
        elif command == "sources":
            self.say(channel, f"Sources: {', '.join(self.scrapers.keys())}")
        elif command == "help":
            self._handle_public_help(channel)
        elif command in ("announce", "join", "part", "quit", "say", "admin", "auth"):
            # Quietly redirect admin commands to DM rather than explaining in public.
            # This avoids advertising that the bot has admin features to channel onlookers.
            self.say(sender_nick, f"Admin commands must be sent as a private message.")

    def on_privmsg(self, connection, event):
        """
        Private message to the bot. Both public and admin commands are
        handled here. Admin commands are checked against AdminManager.
        """
        message = event.arguments[0].strip()
        sender_nick = event.source.nick
        sender_host = event.source.host

        if not message.startswith(self.config.command_prefix):
            return

        parts = message[len(self.config.command_prefix):].split()
        if not parts:
            return

        command = parts[0].lower()
        args = parts[1:]

        logger.info("PM command from %s: %s %s", sender_nick, command, args)

        # ── Public commands (no auth required) ────────────────────────────
        if command == "news":
            self._handle_news_command(sender_nick, sender_nick, args)
            return
        elif command == "sources":
            self.say(sender_nick, f"Sources: {', '.join(self.scrapers.keys())}")
            return
        elif command == "help":
            self._handle_public_help(sender_nick)
            return

        # ── Auth commands (special — handled before the admin gate) ───────
        if command == "auth":
            self._handle_auth_command(sender_nick, sender_host, args)
            return
        elif command == "deauth":
            if self.admin.deauth(sender_nick):
                self.say(sender_nick, "Session ended.")
            else:
                self.say(sender_nick, "No active session to end.")
            return

        # ── Admin gate ────────────────────────────────────────────────────
        # All remaining commands require admin access.
        # If the nick needs a WHOIS check, trigger one and ask them to retry.
        if not self._check_admin_access(sender_nick, sender_host):
            return

        # ── Admin-only commands ───────────────────────────────────────────
        if command == "announce":
            self._handle_announce_command(sender_nick, sender_nick, args)
        elif command == "admin":
            self._handle_admin_mgmt_command(sender_nick, args)
        elif command == "join":
            self._handle_join_command(sender_nick, args)
        elif command == "part":
            self._handle_part_command(sender_nick, args)
        elif command == "quit":
            self._handle_quit_command(sender_nick, args)
        elif command == "say":
            self._handle_say_command(sender_nick, args)
        else:
            self.say(sender_nick, f"Unknown command '{command}'. Try {self.config.command_prefix}help")

    def on_disconnect(self, connection, event):
        """Connection dropped — stop all announcer threads."""
        logger.warning("Disconnected. Stopping announcer threads...")
        self.announcer.stop_all()

    # ─── WHOIS reply handlers ──────────────────────────────────────────────
    # IRC servers reply to WHOIS with a series of numeric messages.
    # We intercept the account number (330) to verify NickServ identity.
    #
    # The numeric handler naming convention in the irc library is:
    #   on_<numeric_name>  where name comes from RFC 1459 / IRC numerics list.
    #
    # 330 = RPL_WHOISACCOUNT  → "nick is logged in as account"
    # 318 = RPL_ENDOFWHOIS    → "end of WHOIS"

    def on_330(self, connection, event):
        """
        RPL_WHOISACCOUNT — the nick is identified to a NickServ account.

        Event arguments: [our_nick, queried_nick, account_name, "is logged in as"]
        """
        args = event.arguments
        # args[0] = queried nick, args[1] = account name (server-dependent order)
        if len(args) >= 2:
            queried_nick = args[0]
            account_name = args[1]
            self.admin.record_whois_account(queried_nick, account_name)
            self._pending_whois.discard(queried_nick.lower())

    def on_318(self, connection, event):
        """
        RPL_ENDOFWHOIS — WHOIS reply complete for this nick.

        If we get here without having seen a 330, the nick is not identified.
        """
        args = event.arguments
        if args:
            queried_nick = args[0]
            nick_lower = queried_nick.lower()
            self._pending_whois.discard(nick_lower)
            # If no account was recorded by on_330, mark as unidentified (None)
            # by checking if the cache was set; if not, record None explicitly.
            # (record_whois_account with None means "not identified")
            if self.admin.needs_whois(queried_nick):
                self.admin.record_whois_account(queried_nick, None)

    # ─── Admin gate helper ─────────────────────────────────────────────────

    def _check_admin_access(self, nick: str, host: str) -> bool:
        """
        Check if a nick has admin access. If a WHOIS is needed, trigger
        one and send a "please retry" message. Returns True if access granted.

        This centralises the access-denied path so every admin command
        handler doesn't need to duplicate the WHOIS-trigger logic.
        """
        # If we need a WHOIS for this nick and haven't sent one yet, send it.
        if self.admin.needs_whois(nick):
            nick_lower = nick.lower()
            if nick_lower not in self._pending_whois:
                self._pending_whois.add(nick_lower)
                self.connection.whois(nick)
                logger.info("Sent WHOIS for '%s'", nick)
            self.say(
                nick,
                "Verifying your identity (WHOIS)... please try your command again in a moment.",
            )
            return False

        if not self.admin.is_admin(nick, host):
            self.say(nick, "Access denied. You are not authorised to use this command.")
            logger.warning("Unauthorised admin attempt from '%s'@%s", nick, host)
            return False

        return True

    # ─── Command Handlers — Public ─────────────────────────────────────────

    def _handle_news_command(self, target: str, sender_nick: str, args: list):
        """
        !news [source] [count] — fetch and post headlines.

        Args:
            target:      Where to send the response (channel or nick).
            sender_nick: Who asked.
            args:        [source?, count?]
        """
        source_name = args[0].lower() if args else self.config.default_source
        count = self.config.default_headline_count
        if len(args) >= 2:
            try:
                count = max(1, min(int(args[1]), 10))
            except ValueError:
                self.say(target, f"'{args[1]}' isn't a valid number. Using {count}.")

        scraper = self.scrapers.get(source_name)
        if scraper is None:
            self.say(target, f"Unknown source '{source_name}'. Try: !sources")
            return

        self.say(target, f"Fetching {count} headlines from {source_name}...")

        def fetch_and_post():
            try:
                headlines = scraper.fetch(max_results=count)
                if not headlines:
                    self.say(target, "No headlines found. Source may be unavailable.")
                    return
                self.say(target, f"── {source_name.upper()} Headlines ──")
                for i, h in enumerate(headlines, 1):
                    line = f"{i}. {h['title']}"
                    if h.get("url"):
                        line += f" — {h['url']}"
                    self.say(target, line)
                    time.sleep(0.5)
            except Exception as exc:
                logger.error("Fetch error: %s", exc, exc_info=True)
                self.say(target, f"Error: {exc}")

        threading.Thread(target=fetch_and_post, daemon=True).start()

    def _handle_public_help(self, target: str):
        """!help — show commands available to everyone."""
        p = self.config.command_prefix
        lines = [
            f"NewsBot — {p}news [source] [count]  fetch headlines",
            f"          {p}sources                list news sources",
            f"          {p}help                   this message",
            f"Admin commands are available via private message to authorised users.",
        ]
        for line in lines:
            self.say(target, line)

    # ─── Command Handlers — Auth ───────────────────────────────────────────

    def _handle_auth_command(self, nick: str, host: str, args: list):
        """
        !auth <password> — start an admin session with the session password.

        This is only needed when admin_password is set in config. It's the
        optional "PIN on top of the ID check" layer.
        """
        if not args:
            self.say(nick, f"Usage: {self.config.command_prefix}auth <password>")
            return
        password = args[0]
        success, message = self.admin.try_password_auth(nick, host, password)
        self.say(nick, message)

    # ─── Command Handlers — Admin ──────────────────────────────────────────

    def _handle_admin_mgmt_command(self, nick: str, args: list):
        """
        !admin <subcommand> — manage the admin list.

        Subcommands:
          !admin list           — show all admin nicks
          !admin add <nick>     — add a nick to the admin list
          !admin remove <nick>  — remove a nick from the admin list
          !admin status         — show session/auth state for each admin
        """
        subcmd = args[0].lower() if args else "list"
        rest = args[1:]

        if subcmd == "list":
            admins = self.admin.list_admins()
            if admins:
                self.say(nick, f"Admins ({len(admins)}): {', '.join(admins)}")
            else:
                self.say(nick, "No admins configured.")

        elif subcmd == "add":
            if not rest:
                self.say(nick, "Usage: !admin add <nick>")
                return
            target_nick = rest[0]
            if self.admin.add_admin(target_nick):
                self.say(nick, f"✓ '{target_nick}' added to admin list.")
            else:
                self.say(nick, f"'{target_nick}' is already an admin.")

        elif subcmd == "remove":
            if not rest:
                self.say(nick, "Usage: !admin remove <nick>")
                return
            target_nick = rest[0]
            if self.admin.remove_admin(target_nick):
                self.say(nick, f"✓ '{target_nick}' removed from admin list.")
            else:
                self.say(nick, f"'{target_nick}' is not in the admin list.")

        elif subcmd == "status":
            admins = self.admin.list_admins()
            if not admins:
                self.say(nick, "No admins configured.")
                return
            self.say(nick, "── Admin Status ──")
            for admin_nick in admins:
                info = self.admin.session_info(admin_nick)
                self.say(nick, f"  {admin_nick}: {info}")
                time.sleep(0.1)

        else:
            self.say(nick, f"Unknown subcommand '{subcmd}'. Try: list, add, remove, status")

    def _handle_announce_command(self, target: str, sender_nick: str, args: list):
        """
        !announce <subcommand> — control auto-announcement schedules.
        (Admin-only via PM; same logic as before but gated by admin check.)

        Subcommands: status, start, stop, set, help
        """
        p = self.config.command_prefix
        subcmd = args[0].lower() if args else "help"
        rest = args[1:]

        if subcmd == "status":
            self.say(target, "── Auto-Announce Status ──")
            for line in self.announcer.status_lines():
                self.say(target, line)
                time.sleep(0.15)

        elif subcmd == "start":
            channel = rest[0] if rest and rest[0].startswith("#") else None
            if not channel:
                self.say(target, "Usage: !announce start <#channel>")
                return
            channel = channel.lower()
            if self.announcer.get_schedule(channel) is None:
                self.say(target, f"No schedule for {channel}. Use !announce set first.")
                return
            started = self.announcer.start_channel(channel)
            if started:
                sched = self.announcer.get_schedule(channel)
                self.say(target, f"✓ Started for {channel}: {sched.describe()}")
            else:
                self.say(target, f"{channel} announcer is already running.")

        elif subcmd == "stop":
            channel = rest[0] if rest and rest[0].startswith("#") else None
            if not channel:
                self.say(target, "Usage: !announce stop <#channel>")
                return
            stopped = self.announcer.stop_channel(channel.lower())
            if stopped:
                self.say(target, f"✓ Stopped for {channel}.")
            else:
                self.say(target, f"No running announcer for {channel}.")

        elif subcmd == "set":
            if not rest or not rest[0].startswith("#"):
                self.say(target, f"Usage: {p}announce set <#channel> fixed|random|scheduled ...")
                return
            channel = rest[0].lower()
            mode_args = rest[1:]
            existing = self.announcer.get_schedule(channel)
            schedule, error = parse_schedule_from_args(mode_args, existing)
            if error:
                self.say(target, f"Error: {error}")
                return
            was_running = self.announcer._is_running(channel)
            self.announcer.set_schedule(channel, schedule)
            if was_running:
                self.announcer.start_channel(channel)
                self.say(target, f"✓ Updated and restarted {channel}: {schedule.describe()}")
            else:
                self.say(target, f"✓ Schedule set for {channel}: {schedule.describe()}")
                self.say(target, f"  Use {p}announce start {channel} to activate it.")

        elif subcmd == "help":
            self._handle_announce_help(target)

        else:
            self.say(target, f"Unknown subcommand '{subcmd}'. Try {p}announce help")

    def _handle_announce_help(self, target: str):
        """Post !announce help text."""
        p = self.config.command_prefix
        lines = [
            f"── Auto-Announce (admin PM only) ──",
            f"  {p}announce status                        — show all schedules",
            f"  {p}announce start <#channel>              — start a schedule",
            f"  {p}announce stop  <#channel>              — stop a schedule",
            f"  {p}announce set <#ch> fixed <secs>        — every N seconds",
            f"  {p}announce set <#ch> random <min> <max>  — random interval",
            f"  {p}announce set <#ch> scheduled <HH:MM,…> — daily clock times",
            f"  Optional flags: source=<name> count=<n>",
        ]
        for line in lines:
            self.say(target, line)
            time.sleep(0.15)

    def _handle_join_command(self, sender_nick: str, args: list):
        """
        !join <#channel> — make the bot join a channel.

        Only works via admin PM. The bot will not join a channel it's
        already in (the irc library prevents that gracefully).
        """
        if not args or not args[0].startswith("#"):
            self.say(sender_nick, "Usage: !join <#channel>")
            return
        channel = args[0]
        self.connection.join(channel)
        self.say(sender_nick, f"✓ Joining {channel}...")
        logger.info("Admin '%s' triggered join: %s", sender_nick, channel)

    def _handle_part_command(self, sender_nick: str, args: list):
        """
        !part [#channel] [message] — make the bot leave a channel.

        If #channel is omitted... there's no current channel in a PM context,
        so the channel argument is required here.
        """
        if not args or not args[0].startswith("#"):
            self.say(sender_nick, "Usage: !part <#channel> [farewell message]")
            return
        channel = args[0]
        message = " ".join(args[1:]) if len(args) > 1 else "Goodbye!"
        self.connection.part(channel, message)
        self.announcer.stop_channel(channel.lower())
        self.say(sender_nick, f"✓ Left {channel}.")
        logger.info("Admin '%s' triggered part: %s ('%s')", sender_nick, channel, message)

    def _handle_quit_command(self, sender_nick: str, args: list):
        """
        !quit [message] — disconnect the bot from IRC and shut down.

        Stops all announcer threads first for a clean shutdown.
        """
        quit_message = " ".join(args) if args else "Shutting down."
        self.say(sender_nick, f"Shutting down: {quit_message}")
        logger.info("Admin '%s' triggered quit: '%s'", sender_nick, quit_message)
        self.announcer.stop_all()
        self.connection.quit(quit_message)

    def _handle_say_command(self, sender_nick: str, args: list):
        """
        !say <#channel> <message> — make the bot send a message to a channel.

        Useful for making announcements or testing without being in the channel.
        """
        if len(args) < 2 or not args[0].startswith("#"):
            self.say(sender_nick, "Usage: !say <#channel> <message text>")
            return
        channel = args[0]
        message = " ".join(args[1:])
        self.say(channel, message)
        self.say(sender_nick, f"✓ Sent to {channel}.")
        logger.info("Admin '%s' say to %s: %s", sender_nick, channel, message)

    # ─── Utilities ─────────────────────────────────────────────────────────

    def say(self, target: str, message: str):
        """Send a message to a channel or user."""
        try:
            self.connection.privmsg(target, message)
            logger.debug("→ %s: %s", target, message)
        except Exception as exc:
            logger.error("Failed to send to %s: %s", target, exc)
