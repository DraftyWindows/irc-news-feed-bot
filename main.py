#!/usr/bin/env python3
"""
main.py — Entry point for the NewsBot.

Run this to start the bot:
    python main.py

With environment variable overrides:
    IRC_SERVER=irc.libera.chat IRC_CHANNELS="#news" python main.py
"""

import logging
import ssl
import sys
import time
import irc.connection

from config import BotConfig
from newsbot import NewsBot

logger = logging.getLogger("newsbot.main")


def main():
    config = BotConfig()

    logger.info("Starting NewsBot...")
    logger.info("Server:   %s:%d (SSL=%s)", config.server, config.port, config.use_ssl)
    logger.info("Nick:     %s", config.nickname)
    logger.info("Channels: %s", config.channels)
    logger.info(
        "Sources:  apnews, google, %s",
        ", ".join(f"rss:{k}" for k in config.rss_feeds),
    )
    if config.auto_announce_schedules:
        logger.info(
            "Auto-announce schedules: %s",
            list(config.auto_announce_schedules.keys()),
        )

    bot = NewsBot(config)

    if config.use_ssl:
        # Wrap the connection in TLS (encrypted tunnel) so IRC traffic is private.
        ssl_factory = irc.connection.Factory(wrapper=ssl.wrap_socket)
        bot.connect(config.server, config.port, config.nickname, connect_factory=ssl_factory)
    else:
        bot.connect(config.server, config.port, config.nickname)

    try:
        bot.start()
    except KeyboardInterrupt:
        logger.info("Shutting down (Ctrl+C)...")
        bot.announcer.stop_all()
        bot.disconnect("Goodbye!")
        sys.exit(0)


if __name__ == "__main__":
    main()
