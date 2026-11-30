"""Gets recent English reviews from the Steam Community reviews page.

Steam's normal review feed (``store.steampowered.com/appreviews``) just sends us to the store
home page now, so we read the reviews off the Community page's HTML instead.

We only keep the review itself: thumbs up or down, hours played, the date, and the text. We
never save who wrote it. ``review_key`` is a hash of the review's link, and we only use it to
avoid saving the same review twice.

Typical usage example:

  reviews = fetch_recent_reviews(HttpClient(), 646570, max_reviews=100)
  negative = [r.text for r in reviews if not r.recommended]
"""

from __future__ import annotations

import hashlib
import html
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime

from collector.http_client import HttpClient, HttpError

logger = logging.getLogger(__name__)

COMMUNITY_URL = "https://steamcommunity.com"
REVIEWS_PER_PAGE = 10

_CARD_START = re.compile(r'<div[^>]*class="apphub_Card ')
_REVIEW_URL = re.compile(r'data-modal-content-url="([^"]+)"')
_TITLE = re.compile(r'<div class="title">([^<]*)</div>')
_HOURS = re.compile(r'<div class="hours">\s*([\d,]+(?:\.\d+)?) hrs')
# The review text goes from the date line to the end of the card's text box. The end is the
# only spot where three closing tags are followed by the card's footer.
_BODY = re.compile(
    r'<div class="date_posted">(.*?)</div>(.*?)</div>\s*</div>\s*'
    r'<div class="UserReviewCardContent_Footer"',
    re.DOTALL,
)
_CURSOR = re.compile(r'name="userreviewscursor" value="([^"]*)"')
_INNER_DIV = re.compile(r"<div[^>]*>.*?</div>", re.DOTALL)
_BREAK = re.compile(r"<br\s*/?>", re.IGNORECASE)
_TAG = re.compile(r"<[^>]+>")
_MEMBER_COUNT = re.compile(r"<memberCount>(\d+)</memberCount>")


@dataclass(frozen=True)
class Review:
    """One user review, without anything about who wrote it.

    Attributes:
        review_key: Hash of the review's Steam link, so we don't save it twice.
        app_id: The game the review is for.
        recommended: True if they recommended the game, False if they didn't.
        hours_on_record: How many hours the reviewer has played, if it's shown.
        posted_on: The day the review was posted, if we could read it.
        text: The review as plain text, with its line breaks kept.
    """

    review_key: str
    app_id: int
    recommended: bool
    hours_on_record: float | None
    posted_on: date | None
    text: str


@dataclass(frozen=True)
class ReviewPage:
    """The reviews we got from one page.

    Attributes:
        reviews: The reviews in the order they appear, newest first.
        next_cursor: What to send to get the next page, or None if this is the last page.
    """

    reviews: list[Review]
    next_cursor: str | None


def parse_posted_date(text: str, today: date) -> date | None:
    """Turns a date line like ``Posted: November 28`` or ``Posted: March 3, 2024`` into a date.

    Args:
        text: The review's date line.
        today: Today's date. If the line has no year, we assume this year, unless that would
            put the date in the future, in which case we use last year.

    Returns:
        The date, or None if we can't read it.
    """
    value = text.replace("Posted:", "").strip()
    for fmt in ("%B %d, %Y", "%d %B, %Y"):
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    for fmt in ("%B %d", "%d %B"):
        try:
            parsed = datetime.strptime(f"{value} {today.year}", f"{fmt} %Y").date()
        except ValueError:
            continue
        return parsed if parsed <= today else parsed.replace(year=today.year - 1)
    return None


def _clean_text(fragment: str) -> str:
    """Turns the HTML of a review into plain text.

    Args:
        fragment: The HTML between the date line and the end of the card's text box.

    Returns:
        The text, with labels like "Early Access Review" taken out, line breaks kept, things
        like ``&amp;`` turned back into normal characters, and empty lines removed.
    """
    fragment = _INNER_DIV.sub("", fragment)
    fragment = _BREAK.sub("\n", fragment)
    text = html.unescape(_TAG.sub("", fragment))
    lines = (line.strip() for line in text.splitlines())
    return "\n".join(line for line in lines if line)


def _parse_card(card: str, app_id: int, today: date) -> Review | None:
    """Reads one review card.

    Args:
        card: The HTML for one review card.
        app_id: The game the review is for.
        today: Today's date, for dates that don't show a year.

    Returns:
        The review, or None if the card is missing its link, its verdict, or its text.
    """
    url, title, body = _REVIEW_URL.search(card), _TITLE.search(card), _BODY.search(card)
    if not (url and title and body):
        return None
    text = _clean_text(body.group(2))
    if not text:
        return None
    hours = _HOURS.search(card)
    return Review(
        review_key=hashlib.sha256(url.group(1).encode("utf-8")).hexdigest(),
        app_id=app_id,
        recommended=title.group(1).strip() == "Recommended",
        hours_on_record=float(hours.group(1).replace(",", "")) if hours else None,
        posted_on=parse_posted_date(body.group(1), today),
        text=text,
    )


def parse_review_page(page_html: str, app_id: int, today: date) -> ReviewPage:
    """Reads all the review cards on one Community reviews page.

    Args:
        page_html: The HTML of the page.
        app_id: The game the reviews are for.
        today: Today's date, for dates that don't show a year.

    Returns:
        The reviews and the cursor for the next page. Cards we can't read are skipped.
    """
    reviews = []
    for card in _CARD_START.split(page_html)[1:]:
        review = _parse_card(card, app_id, today)
        if review is None:
            logger.debug("Skipped an unparseable review card for app %d", app_id)
        else:
            reviews.append(review)
    cursor = _CURSOR.search(page_html)
    return ReviewPage(reviews, cursor.group(1) if cursor and cursor.group(1) else None)


def _page_params(page: int, cursor: str | None) -> dict[str, str | int]:
    """Builds the query parameters for one page of the newest English reviews.

    Args:
        page: Which page to get, starting at 1.
        cursor: The cursor from the page before, or None for the first page.

    Returns:
        The query parameters.
    """
    params: dict[str, str | int] = {
        "userreviewsoffset": (page - 1) * REVIEWS_PER_PAGE,
        "p": page,
        "numperpage": REVIEWS_PER_PAGE,
        "browsefilter": "mostrecent",
        "appHubSubSection": 10,
        "l": "english",
        "filterLanguage": "default",
        "searchText": "",
        "maxInappropriateScore": 100,
        "forceanon": 1,
    }
    if cursor:
        params["userreviewscursor"] = cursor
    return params


def fetch_recent_reviews(
    http: HttpClient, app_id: int, max_reviews: int = 100, today: date | None = None
) -> list[Review]:
    """Gets the newest English reviews for a game, newest first.

    Stops early if a page doesn't have any new reviews or there's no next page.

    Args:
        http: The shared HttpClient.
        app_id: Steam app ID.
        max_reviews: The most reviews to return.
        today: Today's date, for dates that don't show a year. Uses the real date if not given.

    Returns:
        Up to ``max_reviews`` reviews, with no repeats.

    Raises:
        HttpError: If a request failed.
    """
    today = today or date.today()
    url = f"{COMMUNITY_URL}/app/{app_id}/homecontent/"
    reviews: dict[str, Review] = {}
    cursor: str | None = None
    page = 1
    while len(reviews) < max_reviews:
        parsed = parse_review_page(http.get_text(url, _page_params(page, cursor)), app_id, today)
        new = [r for r in parsed.reviews if r.review_key not in reviews]
        reviews.update((r.review_key, r) for r in new)
        if not new or not parsed.next_cursor:
            break
        cursor, page = parsed.next_cursor, page + 1
    logger.info("Fetched %d reviews for app %d", min(len(reviews), max_reviews), app_id)
    return list(reviews.values())[:max_reviews]


def parse_follower_count(xml: str) -> int | None:
    """Reads the follower count out of a game's community member list.

    The page has two counts: one inside the group details (which seems to be cached) and one
    for the member list itself. The second one matches the list's size, so that one is used.

    Args:
        xml: The member list page.

    Returns:
        The follower count, or None if the page doesn't have one.
    """
    counts = _MEMBER_COUNT.findall(xml)
    return int(counts[-1]) if counts else None


def fetch_follower_count(http: HttpClient, app_id: int) -> int | None:
    """Gets how many Steam users follow a game.

    Steam doesn't publish wishlist counts, but followers move closely with them. The page also
    lists member account IDs; those are ignored and never stored.

    Args:
        http: The shared HttpClient.
        app_id: Steam app ID.

    Returns:
        The follower count, or None if the game has no community page.

    Raises:
        HttpError: If the request failed for some reason other than a missing page.
    """
    try:
        xml = http.get_text(f"{COMMUNITY_URL}/games/{app_id}/memberslistxml/", {"xml": 1})
    except HttpError as exc:
        if exc.status == 404:
            return None
        raise
    return parse_follower_count(xml)
