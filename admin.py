"""
admin.py — Administrative access control for NewsBot.

This module decides who is allowed to run privileged bot commands like
!announce set, !join, !part, and !quit.

WHY A SEPARATE MODULE?
  Security logic is easy to accidentally break when it's buried inside
  the main bot file. Keeping it here makes it easier to audit, test,
  and reason about in isolation. Think of it like a bouncer at a club
  entrance — all access decisions flow through one dedicated person.

HOW IRC IDENTITY WORKS (and why it's tricky):
  On IRC, anyone can set their nickname to anything. So checking
  "is the sender's nick == 'Alice'?" is like checking someone's name
  tag — easy to fake.

  The secure approach is to verify the nick's *NickServ account* (also
  called the "services account" or "logged-in account"). When a user
  identifies with NickServ, the IRC server records their account name.
  We can query this via WHOIS:

    You → server:  WHOIS Alice
    server → You:  ...
                   :server 330 YourNick Alice Alice :is logged in as
                   ...

  Numeric 330 (RPL_WHOISACCOUNT) tells us Alice's registered account name.
  If it matches the name we expect, we can trust the identity.

  Analogy: checking the name tag (nick) is like ID by face; checking the
  NickServ account is like checking a government-issued ID. We support both
  modes — the more secure account-based check, and a simpler nick-only mode
  for servers that don't use NickServ.

TWO AUTHENTICATION MODES:
  1. nick-only (admin_require_auth=False):
     Trust anyone whose current IRC nick matches an admin nick in the list.
     Simple but spoofable. Fine for private/trusted servers.

  2. NickServ account (admin_require_auth=True, default):
     Also verify the nick is logged in to a matching NickServ account.
     Requires a WHOIS lookup, which is asynchronous — we cache results.

OPTIONAL PASSWORD (admin_password):
  Admins can be required to run !auth <password> once per session before
  any privileged commands are accepted. Think of it like a PIN on top of
  the badge scan. The session is cleared on disconnect or !deauth.

ADMIN COMMANDS (all via private message to the bot):
  !auth <password>    — authenticate for this session (if password is set)
  !deauth             — end admin session
  !admin list         — show current admin nicks
  !admin add <nick>   — add an admin nick at runtime
  !admin remove <nick>— remove an admin nick at runtime
  ... plus all existing !announce, !join, !part, !quit commands

AUDIT LOGGING:
  Every admin action (granted, denied, auth attempt) is logged with the
  nick, host, and action. This creates a record you can review if the bot
  behaves unexpectedly.
"""

import logging
import time
from dataclasses import dataclass, field

logger = logging.getLogger("newsbot.admin")


@dataclass
class AdminSession:
    """
    Tracks a single admin's current session state.

    Think of this like a visitor badge at an office building:
      - issued_at: when the badge was printed
      - password_verified: whether they passed the front-desk check
      - whois_verified: whether their ID was validated by security

    Fields:
        nick:              The IRC nickname for this session.
        host:              The user@host mask (extra context for logging).
        password_verified: True once they've run !auth <password> correctly.
        whois_account:     The NickServ account name from a WHOIS lookup,
                           or None if not yet checked.
        issued_at:         Unix timestamp when this session was created.
    """
    nick: str
    host: str = ""
    password_verified: bool = False
    whois_account: str | None = None
    issued_at: float = field(default_factory=time.time)

    def age_seconds(self) -> float:
        """How long ago this session was created (seconds)."""
        return time.time() - self.issued_at


class AdminManager:
    """
    Central authority for all admin access decisions.

    Usage in the bot:
        # Check if someone is an admin before running a privileged command
        if not self.admin.is_admin(nick, host):
            self.say(nick, "You don't have permission for that.")
            return
        # ... proceed with command

    For password-protected setups, the flow is:
        User DMs bot: !auth secretpassword
        Bot calls:    admin_manager.try_password_auth(nick, host, password)
        Bot replies:  "Authenticated. Session valid for 1 hour."
        User DMs bot: !announce stop #news
        Bot calls:    admin_manager.is_admin(nick, host)  → True
    """

    def __init__(
        self,
        admin_nicks: list[str],
        require_nickserv_auth: bool = True,
        session_password: str = "",
        session_timeout_secs: int = 3600,
    ):
        """
        Args:
            admin_nicks:           List of IRC nicks allowed admin access.
            require_nickserv_auth: If True, also verify NickServ login via WHOIS.
            session_password:      If non-empty, users must !auth <password> before
                                   privileged commands are accepted.
            session_timeout_secs:  How long a session stays valid (default 1 hour).
                                   Sessions older than this require re-authentication.
        """
        # Normalise to lowercase for case-insensitive comparison.
        # IRC nick matching is conventionally case-insensitive.
        self._admin_nicks: set[str] = {n.lower() for n in admin_nicks}

        self._require_nickserv = require_nickserv_auth
        self._session_password = session_password
        self._session_timeout = session_timeout_secs

        # Active sessions: { nick_lower → AdminSession }
        # A session is created when a user first passes all checks.
        self._sessions: dict[str, AdminSession] = {}

        # WHOIS result cache: { nick_lower → account_name_or_None }
        # We cache WHOIS lookups to avoid flooding the server with repeated
        # queries. Cache entries are evicted after WHOIS_CACHE_TTL seconds.
        self._whois_cache: dict[str, tuple[str | None, float]] = {}
        self.WHOIS_CACHE_TTL = 300  # 5 minutes

        logger.info(
            "AdminManager initialised. Admins=%s require_nickserv=%s password_set=%s",
            sorted(self._admin_nicks),
            require_nickserv_auth,
            bool(session_password),
        )

    # ── Public API ──────────────────────────────────────────────────────────

    def is_admin(self, nick: str, host: str = "") -> bool:
        """
        Return True if this nick currently has admin privileges.

        The check hierarchy (all must pass):
          1. Nick is in the admin list.
          2. If NickServ auth required: WHOIS account matches the nick.
          3. If a session password is set: they've authenticated this session.

        This is the main method called before every privileged command.

        Args:
            nick: The sender's IRC nickname.
            host: The sender's user@host (used for logging; not checked).

        Returns:
            True if all applicable checks pass, False otherwise.
        """
        nick_lower = nick.lower()

        # ── Check 1: Is the nick in the admin list? ──────────────────────
        if nick_lower not in self._admin_nicks:
            logger.info("Access denied: '%s' not in admin list", nick)
            return False

        # ── Check 2: NickServ account verification ───────────────────────
        if self._require_nickserv:
            account = self._get_cached_whois_account(nick_lower)
            if account is None:
                # No cached WHOIS result yet. The bot must do a WHOIS lookup
                # and call record_whois_account() when the server responds.
                # We return False here; the bot should trigger a WHOIS and
                # tell the user to retry in a moment.
                logger.info(
                    "Access pending WHOIS for '%s' — no cached account", nick
                )
                return False

            if account.lower() != nick_lower:
                logger.warning(
                    "Access denied: '%s' WHOIS account is '%s', expected '%s'",
                    nick, account, nick_lower,
                )
                return False

        # ── Check 3: Session password ─────────────────────────────────────
        if self._session_password:
            session = self._sessions.get(nick_lower)
            if session is None:
                logger.info("Access denied: '%s' has no active session (need !auth)", nick)
                return False
            if session.age_seconds() > self._session_timeout:
                # Session expired — remove it and require re-auth
                del self._sessions[nick_lower]
                logger.info("Session expired for '%s'", nick)
                return False
            if not session.password_verified:
                logger.info("Access denied: '%s' session not password-verified", nick)
                return False

        logger.debug("Access granted to '%s'", nick)
        return True

    def needs_whois(self, nick: str) -> bool:
        """
        Return True if we should send a WHOIS query for this nick.

        We need a WHOIS when:
          - NickServ auth is required, AND
          - We have no cached (or fresh) WHOIS result for this nick.
        """
        if not self._require_nickserv:
            return False
        nick_lower = nick.lower()
        cached = self._whois_cache.get(nick_lower)
        if cached is None:
            return True
        _, timestamp = cached
        return (time.time() - timestamp) > self.WHOIS_CACHE_TTL

    def record_whois_account(self, nick: str, account: str | None):
        """
        Store the result of a WHOIS account lookup (IRC numeric 330).

        Called by the bot when the server replies to a WHOIS query.

        Args:
            nick:    The nick that was looked up.
            account: The NickServ account name from the 330 reply,
                     or None if the nick is not identified.
        """
        nick_lower = nick.lower()
        self._whois_cache[nick_lower] = (account, time.time())
        logger.info("WHOIS account for '%s': %s", nick, account or "(not identified)")

    def try_password_auth(self, nick: str, host: str, password: str) -> tuple[bool, str]:
        """
        Attempt to authenticate a nick with the session password.

        Returns (success, message) so the bot can reply appropriately.

        Args:
            nick:     The nick trying to authenticate.
            host:     Their user@host (for logging).
            password: The password they provided.

        Returns:
            (True, "Authenticated…")  on success
            (False, "reason")         on failure
        """
        nick_lower = nick.lower()

        if nick_lower not in self._admin_nicks:
            logger.warning("!auth attempt from non-admin '%s'@%s", nick, host)
            return False, "You are not in the admin list."

        if not self._session_password:
            return False, "No session password is configured. Auth not required."

        if password != self._session_password:
            logger.warning("!auth failed (wrong password) from '%s'@%s", nick, host)
            return False, "Incorrect password."

        # Create or update the session
        session = AdminSession(nick=nick, host=host, password_verified=True)
        self._sessions[nick_lower] = session
        timeout_mins = self._session_timeout // 60
        logger.info("!auth succeeded for '%s'@%s (session valid %dm)", nick, host, timeout_mins)
        return True, f"Authenticated. Session valid for {timeout_mins} minutes."

    def deauth(self, nick: str) -> bool:
        """
        End an admin session for a nick (!deauth command).

        Returns True if a session existed and was removed, False otherwise.
        """
        nick_lower = nick.lower()
        if nick_lower in self._sessions:
            del self._sessions[nick_lower]
            logger.info("Session ended for '%s'", nick)
            return True
        return False

    def invalidate_whois(self, nick: str):
        """
        Remove a cached WHOIS result for a nick.

        Called when a nick changes or disconnects, since their WHOIS
        account may now be different.
        """
        self._whois_cache.pop(nick.lower(), None)

    def _get_cached_whois_account(self, nick_lower: str):
        """
        Return the cached NickServ account for a nick, or None if not cached
        or if the cache entry has expired.
        """
        cached = self._whois_cache.get(nick_lower)
        if cached is None:
            return None
        account, timestamp = cached
        if (time.time() - timestamp) > self.WHOIS_CACHE_TTL:
            del self._whois_cache[nick_lower]
            return None
        return account

    # ── Admin list management ───────────────────────────────────────────────

    def add_admin(self, nick: str) -> bool:
        """Add a nick to the admin list at runtime. Returns True if newly added."""
        nick_lower = nick.lower()
        if nick_lower in self._admin_nicks:
            return False
        self._admin_nicks.add(nick_lower)
        logger.info("Admin added: '%s'", nick)
        return True

    def remove_admin(self, nick: str) -> bool:
        """Remove a nick from the admin list at runtime. Returns True if removed."""
        nick_lower = nick.lower()
        if nick_lower not in self._admin_nicks:
            return False
        self._admin_nicks.discard(nick_lower)
        self._sessions.pop(nick_lower, None)  # also end any active session
        logger.info("Admin removed: '%s'", nick)
        return True

    def list_admins(self) -> list[str]:
        """Return the current admin nick list (sorted, original case not preserved)."""
        return sorted(self._admin_nicks)

    def session_info(self, nick: str) -> str:
        """
        Return a one-line description of a nick's current session state.
        Used in !admin status output.
        """
        nick_lower = nick.lower()
        parts = []

        if nick_lower not in self._admin_nicks:
            return "not in admin list"

        if self._require_nickserv:
            cached = self._whois_cache.get(nick_lower)
            if cached:
                account, ts = cached
                age = int(time.time() - ts)
                parts.append(f"NickServ={account or 'unidentified'} (cached {age}s ago)")
            else:
                parts.append("NickServ=unknown (no WHOIS yet)")

        if self._session_password:
            session = self._sessions.get(nick_lower)
            if session and session.password_verified:
                age_mins = int(session.age_seconds() // 60)
                remaining = self._session_timeout // 60 - age_mins
                parts.append(f"session active ({remaining}m remaining)")
            else:
                parts.append("session=none (needs !auth)")

        return ", ".join(parts) if parts else "admin (no extra checks)"
