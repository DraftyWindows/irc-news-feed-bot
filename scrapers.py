"""
scrapers.py — News headline fetchers for each supported source.

Each scraper is a class that knows how to reach one specific news source
and return a list of headlines in a standard format.

Think of each scraper like a specialist reporter:
  - APNewsScraper   knows how to read the AP News website
  - GoogleNewsScraper knows how to read Google News
  - RSSFeedScraper  knows how to read any RSS/Atom feed

They all return the same format so the bot doesn't need to care about
the differences:
    [
        {"title": "Headline text", "url": "https://..."},
        ...
    ]

Web scraping notes:
  - We use requests to download the HTML/XML
  - We use BeautifulSoup to navigate and extract data from HTML
  - We use feedparser for RSS/Atom (it handles many feed format variants)
  - We set a User-Agent header so sites don't block us as a bot
  - We handle errors gracefully so one broken source doesn't crash the bot
"""

import logging
import time
import re
from abc import ABC, abstractmethod
from urllib.parse import urljoin, urlparse

import feedparser
import requests
from bs4 import BeautifulSoup

logger = logging.getLogger("newsbot.scrapers")

# A realistic browser User-Agent helps avoid blocks from some sites.
# Think of it like wearing the right uniform to get into a building.
DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}

# How long to wait for a page to load (seconds).
# Like a timeout on a phone call — we don't wait forever.
REQUEST_TIMEOUT = 10


# ─── Base Scraper ──────────────────────────────────────────────────────────────

class BaseScraper(ABC):
    """
    Abstract base class for all scrapers.

    ABC (Abstract Base Class) is like a blueprint or contract. Any class
    that inherits from BaseScraper MUST implement the `fetch` method.
    This ensures all scrapers have the same interface, even if the
    internals are completely different.
    """

    @abstractmethod
    def fetch(self, max_results: int = 5) -> list[dict]:
        """
        Fetch headlines from the news source.

        Args:
            max_results: Maximum number of headlines to return.

        Returns:
            A list of dicts, each with at least:
                - "title" (str): The headline text
                - "url"   (str): Link to the full article (or "" if unavailable)
        """
        pass

    def _get(self, url: str) -> requests.Response | None:
        """
        Shared HTTP GET helper with error handling and logging.
        Returns None if the request fails, so callers can handle it gracefully.

        Args:
            url: The URL to fetch.

        Returns:
            A Response object, or None on failure.
        """
        try:
            logger.debug("GET %s", url)
            response = requests.get(url, headers=DEFAULT_HEADERS, timeout=REQUEST_TIMEOUT)
            response.raise_for_status()  # Raise an exception for 4xx/5xx status codes
            return response
        except requests.exceptions.Timeout:
            logger.warning("Timeout fetching %s", url)
        except requests.exceptions.HTTPError as e:
            logger.warning("HTTP error fetching %s: %s", url, e)
        except requests.exceptions.RequestException as e:
            logger.error("Request error fetching %s: %s", url, e)
        return None

    def _clean_text(self, text: str) -> str:
        """
        Strip extra whitespace from a string.
        BeautifulSoup can sometimes return text with lots of newlines and spaces.
        """
        return re.sub(r"\s+", " ", text).strip()


# ─── AP News Scraper ───────────────────────────────────────────────────────────

class APNewsScraper(BaseScraper):
    """
    Scrapes headline news from AP News (apnews.com).

    AP News publishes its homepage with article cards in a fairly
    consistent structure. We look for the article elements that contain
    headlines, then grab the title and link from each.

    Note: Website structures change over time. If this scraper stops
    working, inspect the AP News homepage HTML and update the CSS
    selectors below.
    """

    BASE_URL = "https://apnews.com"

    def fetch(self, max_results: int = 5) -> list[dict]:
        """Fetch top headlines from AP News homepage."""
        logger.info("Fetching from AP News (max=%d)", max_results)

        response = self._get(self.BASE_URL)
        if response is None:
            return []

        soup = BeautifulSoup(response.text, "html.parser")
        headlines = []

        # AP News uses article elements or anchor tags with specific class names.
        # We try a few different selectors in order of preference.
        # Selectors are like CSS rules — they describe which HTML elements to find.

        # Strategy 1: look for <h2> or <h3> tags inside article/card elements
        # that contain links to actual articles (not category pages)
        candidates = soup.select(
            "div.PagePromo h3 a, "          # main promo cards
            "div.PagePromo h2 a, "
            "div.FeedCard h3 a, "            # feed cards
            "div.FeedCard h2 a, "
            "article h2 a, "                 # generic article headings
            "article h3 a"
        )

        seen_titles = set()  # Deduplicate headlines with the same text

        for tag in candidates:
            if len(headlines) >= max_results:
                break

            title = self._clean_text(tag.get_text())
            href = tag.get("href", "")

            # Skip empty or very short titles, and skip nav/category links
            if not title or len(title) < 10:
                continue
            if title in seen_titles:
                continue

            # Build absolute URL (AP News uses relative paths like /article/...)
            url = urljoin(self.BASE_URL, href) if href else ""

            # Skip anything that's not an article path
            if url and not self._looks_like_article(url):
                continue

            seen_titles.add(title)
            headlines.append({"title": title, "url": url})

        # Fallback: if the targeted selectors found nothing, try a broader approach
        if not headlines:
            logger.warning("Primary selectors found nothing on AP News. Trying fallback.")
            headlines = self._fallback_scrape(soup, max_results)

        logger.info("AP News returned %d headlines", len(headlines))
        return headlines

    def _looks_like_article(self, url: str) -> bool:
        """
        Return True if the URL looks like an article page (not a category or tag page).
        Article URLs typically have the form: /article/some-slug-abc123
        """
        path = urlparse(url).path
        return "/article/" in path or "/video/" in path

    def _fallback_scrape(self, soup: BeautifulSoup, max_results: int) -> list[dict]:
        """
        Broad fallback: find all <a> tags that link to articles.
        Less precise but more resilient to layout changes.
        """
        headlines = []
        seen = set()

        for tag in soup.find_all("a", href=True):
            href = tag["href"]
            url = urljoin(self.BASE_URL, href)
            if not self._looks_like_article(url):
                continue
            title = self._clean_text(tag.get_text())
            if len(title) < 15 or title in seen:
                continue
            seen.add(title)
            headlines.append({"title": title, "url": url})
            if len(headlines) >= max_results:
                break

        return headlines


# ─── Google News Scraper ───────────────────────────────────────────────────────

class GoogleNewsScraper(BaseScraper):
    """
    Fetches top headlines from Google News RSS feed.

    Google News provides a public RSS feed that's much more reliable
    than scraping HTML, since RSS feeds have a stable, machine-readable
    format. Think of RSS like a standardized newspaper layout — the
    content changes, but the structure is always the same.

    We use feedparser to parse the feed, which handles all the RSS/Atom
    format variations for us.

    The Google News RSS URL supports a language/country parameter:
        https://news.google.com/rss?hl=en-US&gl=US&ceid=US:en
    """

    FEED_URL = "https://news.google.com/rss?hl=en-US&gl=US&ceid=US:en"

    def fetch(self, max_results: int = 5) -> list[dict]:
        """Fetch top headlines from Google News RSS feed."""
        logger.info("Fetching from Google News RSS (max=%d)", max_results)

        # feedparser handles the HTTP request internally
        # It returns a parsed feed object with .entries (list of articles)
        feed = feedparser.parse(self.FEED_URL)

        if feed.bozo:
            # feed.bozo is True when feedparser encountered a parsing error.
            # "bozo" is feedparser's quirky name for a malformed feed.
            logger.warning("Google News feed parse error (bozo): %s", feed.bozo_exception)

        headlines = []
        for entry in feed.entries[:max_results]:
            title = self._clean_text(entry.get("title", ""))
            url = entry.get("link", "")

            # Google News wraps article titles with the source name:
            # "Headline text - Publisher Name"
            # We strip the publisher suffix for cleaner IRC display.
            title = self._strip_publisher(title)

            if title:
                headlines.append({"title": title, "url": url})

        logger.info("Google News returned %d headlines", len(headlines))
        return headlines

    def _strip_publisher(self, title: str) -> str:
        """
        Remove the trailing ' - Publisher Name' that Google News appends.
        Example: 'Stocks fall sharply - Reuters' → 'Stocks fall sharply'
        """
        # Split on ' - ' and drop the last segment (the publisher name)
        parts = title.rsplit(" - ", 1)
        return parts[0].strip() if len(parts) > 1 else title


# ─── RSS Feed Scraper ──────────────────────────────────────────────────────────

class RSSFeedScraper(BaseScraper):
    """
    A generic scraper for any RSS or Atom feed URL.

    RSS (Really Simple Syndication) is like a standardized news ticker
    that websites publish. Many major news sites offer RSS feeds.
    feedparser handles the details of parsing them.

    This scraper is flexible — you can point it at any valid RSS/Atom URL:
        scraper = RSSFeedScraper("https://example.com/feed.rss")
        headlines = scraper.fetch(max_results=5)

    Args:
        feed_url: The URL of the RSS or Atom feed to read.
        name:     A friendly display name for logging (optional).
    """

    def __init__(self, feed_url: str, name: str = "rss"):
        self.feed_url = feed_url
        self.name = name

    def fetch(self, max_results: int = 5) -> list[dict]:
        """Parse and return entries from the configured RSS/Atom feed."""
        logger.info("Fetching RSS feed '%s' at %s (max=%d)", self.name, self.feed_url, max_results)

        feed = feedparser.parse(self.feed_url)

        if feed.bozo:
            logger.warning(
                "RSS feed '%s' parse warning: %s", self.name, feed.bozo_exception
            )

        if not feed.entries:
            logger.warning("RSS feed '%s' returned no entries", self.name)
            return []

        headlines = []
        for entry in feed.entries[:max_results]:
            title = self._clean_text(entry.get("title", ""))
            # RSS entries may have "link" or "links"; feedparser normalizes this
            url = entry.get("link", "")

            if title:
                headlines.append({"title": title, "url": url})

        logger.info("RSS '%s' returned %d headlines", self.name, len(headlines))
        return headlines
