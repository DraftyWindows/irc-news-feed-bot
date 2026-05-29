"""
announcer.py — Auto-announce engine for NewsBot.

This module handles all the logic for automatically posting news headlines
to IRC channels at configurable intervals.

Three interval modes are supported, all configurable independently:

  1. FIXED   — Post every N seconds, like clockwork.
               Analogy: a cuckoo clock that goes off every hour on the dot.

  2. RANDOM  — Post after a random delay between min and max seconds.
               Analogy: a surprise newspaper delivery — you know it'll come
               sometime in the morning, but not exactly when.

  3. SCHEDULED — Post at specific clock times each day (e.g. 08:00, 17:00).
               Analogy: the morning and evening editions of a newspaper.

Each channel can have its own independent schedule, or they can all share
one global schedule — whatever you configure.

The AutoAnnouncer is designed so the bot can start/stop/reconfigure it
at runtime via IRC commands (!announce start/stop/set/status), without
restarting the process.

Internal design (the "alarm clock" analogy):
  - Each channel gets its own "alarm clock" thread.
  - The thread wakes up, posts headlines, then sets the next alarm
    based on whatever mode is configured for that channel.
  - If you reconfigure or stop, the thread is told to exit cleanly
    via a threading.Event (the "stop flag").

          ┌─────────────────────────────────────────────────────────┐
          │                   AutoAnnouncer                         │
          │                                                         │
          │  channel_schedules = {                                  │
          │    "#news":  ChannelSchedule(mode=FIXED, interval=3600) │
          │    "#bots":  ChannelSchedule(mode=RANDOM, min=1800,     │
          │                              max=7200)                  │
          │  }                                                       │
          │                                                         │
          │  _threads = {                                           │
          │    "#news": Thread(target=_run_channel_loop)            │
          │    "#bots": Thread(target=_run_channel_loop)            │
          │  }                                                       │
          └─────────────────────────────────────────────────────────┘
"""

import logging
import random
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum
from typing import Callable

logger = logging.getLogger("newsbot.announcer")


# ─── Mode Enum ────────────────────────────────────────────────────────────────

class AnnounceMode(Enum):
    """
    The three ways the announcer can decide when to post next.

    Using an Enum instead of plain strings means typos become errors
    immediately ("FIXD" would fail, "fixed" would silently do nothing).
    """
    FIXED     = "fixed"      # Every N seconds exactly
    RANDOM    = "random"     # Random delay between min_secs and max_secs
    SCHEDULED = "scheduled"  # At specific clock times each day


# ─── Per-Channel Schedule Config ──────────────────────────────────────────────

@dataclass
class ChannelSchedule:
    """
    Configuration for how often one channel receives auto-headlines.

    Think of this as a personalised schedule card for each channel.
    You can configure #news differently from #bots.

    Fields used depend on `mode`:

      FIXED:
        interval_secs  — seconds between each post (e.g. 3600 = hourly)

      RANDOM:
        min_secs       — shortest possible gap (e.g. 1800 = 30 min minimum)
        max_secs       — longest possible gap  (e.g. 7200 = 2 hour maximum)

      SCHEDULED:
        times          — list of "HH:MM" strings for daily posting times
                         e.g. ["08:00", "12:00", "18:00"]

    Common to all modes:
        source         — which news source to use (overrides bot default)
        count          — how many headlines to post
        enabled        — whether this schedule is currently active
    """

    mode: AnnounceMode = AnnounceMode.FIXED

    # FIXED mode
    interval_secs: int = 3600          # Default: every hour

    # RANDOM mode
    min_secs: int = 1800               # Default: minimum 30 minutes
    max_secs: int = 7200               # Default: maximum 2 hours

    # SCHEDULED mode
    times: list = field(default_factory=lambda: ["08:00", "18:00"])

    # Shared settings
    source: str = ""                   # "" means use the bot's default_source
    count: int = 5
    enabled: bool = True

    def next_delay(self) -> float:
        """
        Calculate how many seconds to wait before the next announcement.

        This is the core of the scheduling logic. Each mode computes
        a different wait time:

          FIXED:     always returns interval_secs
          RANDOM:    returns a random number between min and max
          SCHEDULED: returns seconds until the next scheduled clock time

        Returns:
            Number of seconds to sleep before posting next.
        """
        if self.mode == AnnounceMode.FIXED:
            return float(self.interval_secs)

        elif self.mode == AnnounceMode.RANDOM:
            # random.uniform picks any float between min and max,
            # giving an even distribution — like rolling a weighted die.
            delay = random.uniform(self.min_secs, self.max_secs)
            logger.debug("Random delay chosen: %.0f seconds", delay)
            return delay

        elif self.mode == AnnounceMode.SCHEDULED:
            return self._secs_until_next_scheduled_time()

        # Fallback — should never reach here
        return float(self.interval_secs)

    def _secs_until_next_scheduled_time(self) -> float:
        """
        Calculate seconds until the next scheduled HH:MM time today or tomorrow.

        For example, if times=["08:00","18:00"] and it's currently 10:30,
        the next firing time is 18:00 today → 7.5 hours = 27000 seconds.
        If it's 20:00, the next firing time is 08:00 tomorrow → 12 hours.

        The algorithm works like this:
          1. Get all today's scheduled times as datetime objects.
          2. Find the first one that's still in the future.
          3. If none are left today, use the first one tomorrow.
        """
        now = datetime.now()
        today = now.date()

        # Parse each "HH:MM" string into a datetime for today
        todays_times = []
        for t in self.times:
            try:
                hour, minute = map(int, t.split(":"))
                dt = datetime(today.year, today.month, today.day, hour, minute)
                todays_times.append(dt)
            except (ValueError, AttributeError):
                logger.warning("Invalid scheduled time format '%s' (expected HH:MM)", t)

        if not todays_times:
            # No valid times configured; fall back to hourly
            logger.warning("No valid scheduled times found; defaulting to 1-hour interval")
            return 3600.0

        todays_times.sort()

        # Find the next future time
        for dt in todays_times:
            if dt > now:
                delay = (dt - now).total_seconds()
                logger.debug(
                    "Next scheduled post at %s (in %.0f seconds)", dt.strftime("%H:%M"), delay
                )
                return delay

        # All of today's times have passed — use the first time tomorrow
        tomorrow_first = todays_times[0] + timedelta(days=1)
        delay = (tomorrow_first - now).total_seconds()
        logger.debug(
            "All today's times passed. Next post at %s tomorrow (in %.0f seconds)",
            tomorrow_first.strftime("%H:%M"),
            delay,
        )
        return delay

    def describe(self) -> str:
        """
        Return a human-readable description of this schedule.
        Used in !announce status output.
        """
        status = "enabled" if self.enabled else "disabled"
        source_desc = self.source or "(default source)"

        if self.mode == AnnounceMode.FIXED:
            interval_desc = _format_duration(self.interval_secs)
            return (
                f"[{status}] FIXED every {interval_desc} | "
                f"source={source_desc} count={self.count}"
            )
        elif self.mode == AnnounceMode.RANDOM:
            return (
                f"[{status}] RANDOM {_format_duration(self.min_secs)}–"
                f"{_format_duration(self.max_secs)} | "
                f"source={source_desc} count={self.count}"
            )
        elif self.mode == AnnounceMode.SCHEDULED:
            times_str = ", ".join(self.times)
            return (
                f"[{status}] SCHEDULED at {times_str} | "
                f"source={source_desc} count={self.count}"
            )
        return f"[{status}] unknown mode"


# ─── AutoAnnouncer ────────────────────────────────────────────────────────────

class AutoAnnouncer:
    """
    Manages per-channel announcement threads.

    Think of this class as a newspaper delivery dispatcher — it tracks
    which channels get deliveries, when, and coordinates the delivery
    threads (the "carriers").

    Usage:
        # Create with a callback the bot uses to post messages
        announcer = AutoAnnouncer(post_fn=bot.say, scrapers=bot.scrapers)

        # Configure a channel
        announcer.set_schedule("#news", ChannelSchedule(
            mode=AnnounceMode.FIXED, interval_secs=3600
        ))

        # Start all configured channels
        announcer.start_all()

        # Stop a specific channel
        announcer.stop_channel("#news")

        # Check status
        for line in announcer.status_lines():
            print(line)

    Args:
        post_fn:        A callable(target, message) that sends IRC messages.
                        The bot's `say()` method works perfectly here.
        scrapers:       Dict of {name: scraper_instance} from the bot.
        default_source: Fallback source name when a schedule has source="".
        default_count:  Fallback headline count.
    """

    def __init__(
        self,
        post_fn: Callable[[str, str], None],
        scrapers: dict,
        default_source: str = "apnews",
        default_count: int = 5,
    ):
        self._post = post_fn
        self._scrapers = scrapers
        self._default_source = default_source
        self._default_count = default_count

        # Map of channel → ChannelSchedule
        self._schedules: dict[str, ChannelSchedule] = {}

        # Map of channel → threading.Event (used to signal threads to stop)
        # The stop event is like a "closed" sign on the delivery route —
        # the thread checks it and exits when it sees it set.
        self._stop_events: dict[str, threading.Event] = {}

        # Map of channel → Thread object
        self._threads: dict[str, threading.Thread] = {}

    # ── Public API ─────────────────────────────────────────────────────────

    def set_schedule(self, channel: str, schedule: ChannelSchedule):
        """
        Configure (or reconfigure) the announcement schedule for a channel.
        If the channel already has a running thread, it is restarted with
        the new schedule.

        Args:
            channel:  IRC channel name, e.g. "#news"
            schedule: A ChannelSchedule describing when and what to post.
        """
        channel = channel.lower()
        was_running = self._is_running(channel)

        # Stop the existing thread if there is one
        if was_running:
            self.stop_channel(channel)

        self._schedules[channel] = schedule
        logger.info("Schedule set for %s: %s", channel, schedule.describe())

        # Restart the thread if it was running and the new schedule is enabled
        if was_running and schedule.enabled:
            self.start_channel(channel)

    def start_channel(self, channel: str) -> bool:
        """
        Start the announcement thread for a single channel.

        Returns True if started successfully, False if already running
        or no schedule is configured.
        """
        channel = channel.lower()
        schedule = self._schedules.get(channel)
        if schedule is None:
            logger.warning("No schedule configured for %s", channel)
            return False

        if self._is_running(channel):
            logger.info("Channel %s already has a running announcer", channel)
            return False

        if not schedule.enabled:
            logger.info("Schedule for %s is disabled; not starting", channel)
            return False

        stop_event = threading.Event()
        self._stop_events[channel] = stop_event

        thread = threading.Thread(
            target=self._run_channel_loop,
            args=(channel, stop_event),
            name=f"announcer-{channel}",
            daemon=True,
        )
        self._threads[channel] = thread
        thread.start()
        logger.info("Announcer started for %s", channel)
        return True

    def stop_channel(self, channel: str) -> bool:
        """
        Stop the announcement thread for a channel.

        We signal the thread via its stop_event (setting it to "closed"),
        then wait up to 2 seconds for it to exit cleanly.

        Returns True if a thread was stopped, False if nothing was running.
        """
        channel = channel.lower()
        stop_event = self._stop_events.get(channel)
        if stop_event is None:
            return False

        stop_event.set()  # Signal the thread to exit its sleep loop

        thread = self._threads.get(channel)
        if thread and thread.is_alive():
            thread.join(timeout=2.0)

        self._stop_events.pop(channel, None)
        self._threads.pop(channel, None)
        logger.info("Announcer stopped for %s", channel)
        return True

    def start_all(self):
        """Start announcement threads for all configured channels."""
        for channel in list(self._schedules.keys()):
            self.start_channel(channel)

    def stop_all(self):
        """Stop all running announcement threads."""
        for channel in list(self._threads.keys()):
            self.stop_channel(channel)

    def status_lines(self) -> list[str]:
        """
        Return human-readable status lines for all configured channels.
        Used by the !announce status IRC command.

        Returns:
            List of strings, one per configured channel.
        """
        if not self._schedules:
            return ["No auto-announce schedules configured."]

        lines = []
        for channel, schedule in sorted(self._schedules.items()):
            running = "▶ running" if self._is_running(channel) else "■ stopped"
            lines.append(f"  {channel} [{running}] — {schedule.describe()}")
        return lines

    def get_schedule(self, channel: str) -> ChannelSchedule | None:
        """Return the schedule for a channel, or None if not configured."""
        return self._schedules.get(channel.lower())

    # ── Internal ───────────────────────────────────────────────────────────

    def _is_running(self, channel: str) -> bool:
        """Return True if there's a live thread for this channel."""
        thread = self._threads.get(channel)
        return thread is not None and thread.is_alive()

    def _run_channel_loop(self, channel: str, stop_event: threading.Event):
        """
        The main loop for one channel's announcement thread.

        This function runs in a background thread. It:
          1. Calculates how long to wait before the next post.
          2. Sleeps in short chunks, checking the stop_event frequently.
             (This is the key pattern for interruptible sleeps — like
             checking your watch every minute during a long wait, rather
             than setting a single 1-hour alarm that can't be cancelled.)
          3. When the wait is over (or stop requested), posts headlines.
          4. Repeats from step 1.

        The "chunked sleep" pattern:
          Instead of time.sleep(3600) — which would ignore the stop signal
          for up to an hour — we sleep in 5-second chunks:

            remaining = 3600
            while remaining > 0 and not stop_event.is_set():
                time.sleep(min(5, remaining))
                remaining -= 5

          The stop_event acts like an emergency exit — the thread checks
          it every 5 seconds and can exit within 5 seconds of being told.
        """
        # Brief startup delay so the bot finishes joining channels first
        self._interruptible_sleep(10, stop_event)
        if stop_event.is_set():
            return

        logger.info("Announcement loop started for %s", channel)

        while not stop_event.is_set():
            schedule = self._schedules.get(channel)
            if schedule is None or not schedule.enabled:
                logger.info("Schedule removed or disabled for %s; exiting loop", channel)
                break

            # Calculate when to post next
            delay = schedule.next_delay()
            logger.info(
                "[%s] Next announcement in %s",
                channel,
                _format_duration(int(delay)),
            )

            # Sleep until it's time (interruptibly)
            self._interruptible_sleep(delay, stop_event)

            if stop_event.is_set():
                break

            # Re-fetch the schedule (it may have changed while we slept)
            schedule = self._schedules.get(channel)
            if schedule is None or not schedule.enabled:
                break

            # Post the headlines
            self._post_headlines(channel, schedule)

        logger.info("Announcement loop exited for %s", channel)

    def _post_headlines(self, channel: str, schedule: ChannelSchedule):
        """
        Fetch and post headlines to a channel.

        Args:
            channel:  The IRC channel to post to.
            schedule: The schedule config (determines source and count).
        """
        source_name = schedule.source or self._default_source
        count = schedule.count or self._default_count

        scraper = self._scrapers.get(source_name)
        if scraper is None:
            logger.error(
                "Auto-announce: unknown source '%s' for %s", source_name, channel
            )
            return

        try:
            headlines = scraper.fetch(max_results=count)
        except Exception as exc:
            logger.error("Auto-announce fetch error for %s: %s", channel, exc, exc_info=True)
            return

        if not headlines:
            logger.warning("Auto-announce: no headlines returned for %s", channel)
            return

        mode_label = schedule.mode.value.upper()
        self._post(channel, f"── [{mode_label}] Auto-headlines from {source_name.upper()} ──")
        for i, h in enumerate(headlines, 1):
            line = f"{i}. {h['title']}"
            if h.get("url"):
                line += f" — {h['url']}"
            self._post(channel, line)
            time.sleep(0.5)  # Pace the output to avoid IRC flood kicks

    def _interruptible_sleep(self, seconds: float, stop_event: threading.Event):
        """
        Sleep for `seconds` total, but wake up early if stop_event is set.

        Checks the stop signal every CHUNK_SIZE seconds.
        Like setting an alarm but checking your phone every few minutes.
        """
        CHUNK_SIZE = 5.0
        remaining = float(seconds)
        while remaining > 0 and not stop_event.is_set():
            sleep_time = min(CHUNK_SIZE, remaining)
            time.sleep(sleep_time)
            remaining -= sleep_time


# ─── Helpers ──────────────────────────────────────────────────────────────────

def _format_duration(seconds: int) -> str:
    """
    Convert a number of seconds into a human-readable string.

    Examples:
        3600   → "1h"
        5400   → "1h 30m"
        90     → "1m 30s"
        45     → "45s"
    """
    parts = []
    hours, remainder = divmod(int(seconds), 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}m")
    if secs or not parts:
        parts.append(f"{secs}s")
    return " ".join(parts)


def parse_schedule_from_args(args: list[str], existing: ChannelSchedule | None = None) -> tuple[ChannelSchedule | None, str]:
    """
    Parse a ChannelSchedule from IRC command arguments.

    This lets users configure schedules via IRC commands like:
      !announce set #news fixed 3600
      !announce set #news random 1800 7200
      !announce set #news scheduled 08:00,12:00,18:00
      !announce set #news fixed 3600 source=google count=3

    Args:
        args:     The argument list (after "set <channel>").
        existing: The current schedule, used as a base to apply changes to.

    Returns:
        (ChannelSchedule, "") on success
        (None, "error message") on bad input
    """
    if not args:
        return None, "Usage: set <channel> fixed <secs> | random <min> <max> | scheduled <HH:MM,...>"

    # Start from a copy of the existing schedule (or a fresh default)
    base = existing or ChannelSchedule()
    mode_str = args[0].lower()

    try:
        if mode_str == "fixed":
            if len(args) < 2:
                return None, "fixed mode requires: fixed <interval_seconds>"
            interval = int(args[1])
            if interval < 60:
                return None, "Interval must be at least 60 seconds."
            base.mode = AnnounceMode.FIXED
            base.interval_secs = interval
            remaining_args = args[2:]

        elif mode_str == "random":
            if len(args) < 3:
                return None, "random mode requires: random <min_seconds> <max_seconds>"
            min_s, max_s = int(args[1]), int(args[2])
            if min_s < 60:
                return None, "Minimum interval must be at least 60 seconds."
            if max_s <= min_s:
                return None, "max_seconds must be greater than min_seconds."
            base.mode = AnnounceMode.RANDOM
            base.min_secs = min_s
            base.max_secs = max_s
            remaining_args = args[3:]

        elif mode_str == "scheduled":
            if len(args) < 2:
                return None, "scheduled mode requires: scheduled <HH:MM,HH:MM,...>"
            raw_times = [t.strip() for t in args[1].split(",")]
            # Validate each time string
            for t in raw_times:
                parts = t.split(":")
                if len(parts) != 2 or not all(p.isdigit() for p in parts):
                    return None, f"Invalid time format '{t}'. Use HH:MM (e.g. 08:00,18:00)."
            base.mode = AnnounceMode.SCHEDULED
            base.times = raw_times
            remaining_args = args[2:]

        else:
            return None, f"Unknown mode '{mode_str}'. Use: fixed, random, or scheduled."

    except ValueError as e:
        return None, f"Invalid number in arguments: {e}"

    # Parse optional key=value flags that can follow any mode:
    #   source=google   count=3
    for kv in remaining_args:
        if "=" not in kv:
            continue
        key, _, val = kv.partition("=")
        if key == "source":
            base.source = val.lower()
        elif key == "count":
            try:
                base.count = max(1, min(int(val), 10))
            except ValueError:
                return None, f"Invalid count value '{val}'."

    return base, ""
