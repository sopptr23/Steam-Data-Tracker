"""Tests for reading Community review pages, using saved pages with reviewer names removed."""

import re
from dataclasses import fields
from datetime import date

import pytest

from collector import community
from collector.community import Review, parse_posted_date, parse_review_page
from collector.http_client import HttpError

TODAY = date(2026, 11, 28)  # The fixture pages were saved on this day.
APP = 646570


def test_parse_page_one(fixture_text):
    page = parse_review_page(fixture_text("community_reviews_646570_p1.html"), APP, TODAY)

    assert len(page.reviews) == 10
    first = page.reviews[0]
    assert first.recommended is True
    assert first.hours_on_record == 104.0
    assert first.posted_on == TODAY
    assert first.text.startswith("The GOAT of Roguelike deckbuilders.")
    assert first.app_id == APP
    assert re.fullmatch(r"[0-9a-f]{64}", first.review_key)
    assert page.reviews[-1].posted_on == date(2026, 11, 27)
    assert len({r.review_key for r in page.reviews}) == 10
    assert page.next_cursor == "AoJ40+HIkKIDf6m7nAc="


def test_parse_page_two_has_a_negative_review(fixture_text):
    page = parse_review_page(fixture_text("community_reviews_646570_p2.html"), APP, TODAY)
    assert len(page.reviews) == 10
    assert sum(not r.recommended for r in page.reviews) == 1


def test_reviews_carry_no_reviewer_identity(fixture_text):
    page = parse_review_page(fixture_text("community_reviews_646570_p1.html"), APP, TODAY)
    assert {f.name for f in fields(Review)} == {
        "review_key",
        "app_id",
        "recommended",
        "hours_on_record",
        "posted_on",
        "text",
    }
    for review in page.reviews:
        assert "Reviewer " not in review.text  # Author names sit outside the review body.
        assert "steamcommunity.com" not in review.text


# A review card I wrote by hand, set up the same way as the real ones. It covers things the
# saved pages don't have: a thumbs down, a label before the text, line breaks, &amp;, and a
# date with a year.
EDGE_CARD = """
<div class="apphub_Card modalContentLink interactable" data-modal-content-url="https://steamcommunity.com/id/x/recommended/1/">
  <div class="apphub_CardContentMain"><div class="apphub_UserReviewCardContent">
    <div class="vote_header"><div class="reviewInfo">
      <div class="title">Not Recommended</div>
      <div class="hours">1,234.5 hrs on record (12.0 hrs at review time)</div>
    </div></div>
    <div class="apphub_CardTextContent">
      <div class="date_posted">Posted: March 3, 2024</div>
      <div class="early_access_review">Early Access Review</div>
      Too grindy &amp; repetitive.<br>Runs feel the same.
    </div>
  </div>
  <div class="UserReviewCardContent_Footer"><div class="gradient">&nbsp;</div></div></div>
</div>
"""


def test_parse_edge_case_card():
    page = parse_review_page(EDGE_CARD, 1, TODAY)
    (review,) = page.reviews
    assert review.recommended is False
    assert review.hours_on_record == 1234.5
    assert review.posted_on == date(2024, 3, 3)
    assert review.text == "Too grindy & repetitive.\nRuns feel the same."
    assert page.next_cursor is None


def test_unparseable_cards_are_skipped():
    broken = '<div class="apphub_Card x">no review here</div>'
    assert parse_review_page(broken, 1, TODAY).reviews == []


@pytest.mark.parametrize(
    ("text", "today", "expected"),
    [
        ("Posted: November 28", TODAY, date(2026, 11, 28)),
        ("Posted: December 30", date(2027, 1, 2), date(2026, 12, 30)),
        ("Posted: 5 June", TODAY, date(2026, 6, 5)),
        ("Posted: March 3, 2024", TODAY, date(2024, 3, 3)),
        ("Posted: sometime", TODAY, None),
    ],
)
def test_parse_posted_date(text, today, expected):
    assert parse_posted_date(text, today) == expected


def test_fetch_recent_reviews_pages_with_cursor(fake_http, fixture_text):
    http = fake_http(
        fixture_text("community_reviews_646570_p1.html"),
        fixture_text("community_reviews_646570_p2.html"),
    )
    reviews = community.fetch_recent_reviews(http, APP, max_reviews=15, today=TODAY)

    assert len(reviews) == 15
    assert http.calls[0][0] == "https://steamcommunity.com/app/646570/homecontent/"
    first_params, second_params = http.calls[0][1], http.calls[1][1]
    assert "userreviewscursor" not in first_params
    assert second_params["userreviewscursor"] == "AoJ40+HIkKIDf6m7nAc="
    assert (second_params["p"], second_params["userreviewsoffset"]) == (2, 10)
    assert first_params["browsefilter"] == "mostrecent"


def test_fetch_recent_reviews_stops_when_a_page_adds_nothing(fake_http, fixture_text):
    page_one = fixture_text("community_reviews_646570_p1.html")
    http = fake_http(page_one, page_one)
    reviews = community.fetch_recent_reviews(http, APP, max_reviews=100, today=TODAY)
    assert len(reviews) == 10
    assert len(http.calls) == 2


def test_fetch_recent_reviews_stops_without_cursor(fake_http):
    http = fake_http(EDGE_CARD)
    reviews = community.fetch_recent_reviews(http, 1, max_reviews=100, today=TODAY)
    assert len(reviews) == 1
    assert len(http.calls) == 1


def test_follower_count_uses_the_member_list_total(fixture_text):
    # The group details say 9,507 (cached); the member list itself has 9,877.
    assert community.parse_follower_count(fixture_text("community_members_4093320.xml")) == 9877
    assert community.parse_follower_count("<response><error>No group</error></response>") is None


def test_fetch_follower_count(fake_http, fixture_text):
    http = fake_http(fixture_text("community_members_4093320.xml"))
    assert community.fetch_follower_count(http, 4093320) == 9877
    url, params = http.calls[0]
    assert url.endswith("/games/4093320/memberslistxml/")
    assert params == {"xml": 1}


def test_fetch_follower_count_for_a_game_without_a_page(fake_http):
    missing = HttpError("steamcommunity.com/games/1/memberslistxml/ failed", 404)
    assert community.fetch_follower_count(fake_http(missing), 1) is None
    broken = HttpError("steamcommunity.com/games/1/memberslistxml/ failed", 503)
    with pytest.raises(HttpError):
        community.fetch_follower_count(fake_http(broken), 1)
