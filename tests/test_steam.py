"""Tests for SteamClient, using saved Steam responses from tests/fixtures/steam/."""

import json
from datetime import date

import pytest

from collector.http_client import HttpError
from collector.steam import Price, SteamClient, parse_release_date

SLAY_THE_SPIRE = 646570
BALATRO = 2379780
ROGUELIKE_DECKBUILDER = 1091588


def test_search_games_parses_hits(fake_http, fixture_json):
    http = fake_http(fixture_json("storesearch_slay_the_spire.json"))
    hits = SteamClient(http).search_games("slay the spire")

    assert [h.app_id for h in hits][:2] == [2868840, SLAY_THE_SPIRE]
    original = hits[1]
    assert original.name == "Slay the Spire"
    assert original.price == Price(2499, 2499, 0, "USD")
    assert original.image_url.startswith("https://")
    assert http.calls[0][1]["term"] == "slay the spire"


def test_search_games_handles_missing_price_and_limit(fake_http, fixture_json):
    hits = SteamClient(fake_http(fixture_json("storesearch_slay_the_spire.json"))).search_games(
        "slay", limit=10
    )
    assert hits[-1].price is None  # A free fan expansion.
    limited = SteamClient(fake_http(fixture_json("storesearch_slay_the_spire.json"))).search_games(
        "slay", limit=1
    )
    assert len(limited) == 1


def test_search_games_computes_discount(fake_http):
    response = {
        "items": [
            {
                "type": "app",
                "id": 1,
                "name": "Sale",
                "price": {"currency": "USD", "initial": 2000, "final": 500},
            }
        ]
    }
    assert SteamClient(fake_http(response)).search_games("x")[0].price.discount_pct == 75


def test_get_app_details_paid_game(fake_http, fixture_json):
    details = SteamClient(fake_http(fixture_json("appdetails_646570.json"))).get_app_details(
        SLAY_THE_SPIRE
    )
    assert details.name == "Slay the Spire"
    assert details.app_type == "game"
    assert details.is_free is False
    assert details.release_date == date(2019, 1, 23)
    assert details.coming_soon is False
    assert details.genres == ("Indie", "Strategy")
    assert details.developers == ("Mega Crit",)
    assert details.price == Price(2499, 2499, 0, "USD")


def test_get_app_details_free_game_has_no_price(fake_http, fixture_json):
    details = SteamClient(fake_http(fixture_json("appdetails_570_free.json"))).get_app_details(570)
    assert details.is_free is True
    assert details.price is None
    assert details.release_date == date(2013, 7, 9)


def test_get_app_details_unknown_app_returns_none(fake_http, fixture_json):
    client = SteamClient(fake_http(fixture_json("appdetails_missing.json")))
    assert client.get_app_details(999999999) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Jan 23, 2019", date(2019, 1, 23)),
        ("23 Jan, 2019", date(2019, 1, 23)),
        ("January 23, 2019", date(2019, 1, 23)),
        ("Coming soon", None),
        ("Q1 2027", None),
        ("", None),
    ],
)
def test_parse_release_date(text, expected):
    assert parse_release_date(text) == expected


def test_get_store_items_tags_reviews_and_release(fake_http, fixture_json):
    http = fake_http(fixture_json("getitems_646570_2379780.json"))
    items = SteamClient(http).get_store_items([SLAY_THE_SPIRE, BALATRO])

    assert set(items) == {SLAY_THE_SPIRE, BALATRO}
    spire = items[SLAY_THE_SPIRE]
    assert next(iter(spire.tag_weights)) == ROGUELIKE_DECKBUILDER  # Strongest tag first.
    assert spire.tag_weights[ROGUELIKE_DECKBUILDER] == 1259
    assert len(spire.tag_weights) == 20
    assert spire.reviews.pct_positive == 97
    assert spire.reviews.review_count == 193720
    assert spire.reviews.score_label == "Overwhelmingly Positive"
    assert spire.release_date == date(2019, 1, 23)

    request = json.loads(http.calls[0][1]["input_json"])
    assert request["ids"] == [{"appid": SLAY_THE_SPIRE}, {"appid": BALATRO}]
    assert request["data_request"]["include_tag_count"] == 20


def test_get_prices_in_one_batch(fake_http, fixture_json):
    http = fake_http(fixture_json("appdetails_prices.json"))
    prices = SteamClient(http).get_prices([SLAY_THE_SPIRE, BALATRO, 570, 2868840, 999999999])

    assert prices[SLAY_THE_SPIRE] == Price(2499, 2499, 0, "USD")
    assert prices[BALATRO].final_cents == 1499
    assert prices[570] is None  # Free game.
    assert 999999999 not in prices  # Unknown app.
    assert len(http.calls) == 1
    assert http.calls[0][1]["filters"] == "price_overview"
    assert http.calls[0][1]["appids"] == "646570,2379780,570,2868840,999999999"


def test_get_prices_batches_by_100(fake_http):
    http = fake_http({}, {}, {})
    SteamClient(http).get_prices(range(1, 251))
    assert [len(params["appids"].split(",")) for _, params in http.calls] == [100, 100, 50]


def test_get_store_items_knows_games_from_soundtracks(fake_http, fixture_json):
    items = SteamClient(fake_http(fixture_json("getitems_646570_2379780.json"))).get_store_items(
        [SLAY_THE_SPIRE]
    )
    assert items[SLAY_THE_SPIRE].item_type == 0
    assert items[SLAY_THE_SPIRE].is_game is True
    soundtrack = {"response": {"store_items": [{"appid": 1, "success": 1, "type": 11}]}}
    assert SteamClient(fake_http(soundtrack)).get_store_items([1])[1].is_game is False


def test_get_store_items_batches_and_dedupes(fake_http):
    empty = {"response": {"store_items": []}}
    http = fake_http(empty, empty, empty)
    SteamClient(http).get_store_items([*range(1, 121), 1, 2])
    batch_sizes = [len(json.loads(params["input_json"])["ids"]) for _, params in http.calls]
    assert batch_sizes == [50, 50, 20]


def test_get_store_items_skips_failed_entries(fake_http):
    response = {"response": {"store_items": [{"id": 5, "success": 2}]}}
    assert SteamClient(fake_http(response)).get_store_items([5]) == {}


def test_get_current_players(fake_http, fixture_json):
    client = SteamClient(fake_http(fixture_json("players_646570.json")))
    assert client.get_current_players(SLAY_THE_SPIRE) == 6757


def test_get_current_players_404_means_no_data(fake_http):
    client = SteamClient(fake_http(HttpError("not found", status=404)))
    assert client.get_current_players(999999999) is None


def test_get_current_players_result_not_ok(fake_http, fixture_json):
    client = SteamClient(fake_http(fixture_json("players_missing.json")))
    assert client.get_current_players(999999999) is None


def test_get_current_players_other_errors_propagate(fake_http):
    client = SteamClient(fake_http(HttpError("down", status=503)))
    with pytest.raises(HttpError):
        client.get_current_players(SLAY_THE_SPIRE)


def test_get_tag_names(fake_http, fixture_json):
    names = SteamClient(fake_http(fixture_json("taglist.json"))).get_tag_names()
    assert names[ROGUELIKE_DECKBUILDER] == "Roguelike Deckbuilder"
    assert names[9] == "Strategy"
    assert len(names) > 400


def test_search_by_tags(fake_http, fixture_json):
    http = fake_http(fixture_json("tagsearch_1091588.json"))
    page = SteamClient(http).search_by_tags([ROGUELIKE_DECKBUILDER, 1666], start=25)

    assert page.total_count == 2399
    assert len(page.app_ids) == 25
    assert page.app_ids[0] == 2868840
    assert SLAY_THE_SPIRE in page.app_ids
    params = http.calls[0][1]
    assert params["tags"] == "1091588,1666"
    assert params["start"] == 25
    assert params["category1"] == "998"


def test_search_by_tags_ignores_bundles(fake_http):
    html = '<a data-ds-appid="1,2,3"></a><a data-ds-appid="7"></a><a data-ds-appid="7"></a>'
    page = SteamClient(fake_http({"results_html": html, "total_count": 2})).search_by_tags([1])
    assert page.app_ids == [7]


def test_store_items_know_the_early_access_launch(fake_http, fixture_json):
    items = SteamClient(fake_http(fixture_json("getitems_646570_2379780.json"))).get_store_items(
        [SLAY_THE_SPIRE, BALATRO]
    )
    spire, balatro = items[SLAY_THE_SPIRE], items[BALATRO]
    assert spire.early_access_date == date(2017, 11, 15)
    assert spire.launch_date == date(2017, 11, 15)  # Early Access counts as the launch.
    assert balatro.early_access_date is None
    assert balatro.launch_date == balatro.release_date


def test_review_histogram_in_months(fake_http, fixture_json):
    http = fake_http(fixture_json("appreviewhistogram_646570_monthly.json"))
    histogram = SteamClient(http).get_review_histogram(SLAY_THE_SPIRE)

    assert http.calls[0][0].endswith(f"/appreviewhistogram/{SLAY_THE_SPIRE}")
    assert histogram.rollup_type == "month"
    assert histogram.start_date == date(2017, 11, 15)
    first = histogram.rollups[0]
    assert (first.start, first.up, first.down) == (date(2017, 11, 1), 88, 1)
    assert [r.start for r in histogram.rollups] == sorted(r.start for r in histogram.rollups)


def test_review_histogram_in_weeks(fake_http, fixture_json):
    histogram = SteamClient(
        fake_http(fixture_json("appreviewhistogram_3978710_weekly.json"))
    ).get_review_histogram(3978710)
    assert histogram.rollup_type == "week"
    assert histogram.start_date == date(2025, 10, 27)
    assert histogram.rollups[0].start == date(2025, 10, 27)
    assert (histogram.rollups[0].up, histogram.rollups[0].down) == (21, 1)


def test_review_histogram_with_no_reviews_yet(fake_http, fixture_json):
    # Steam sends the dates as text here and leaves out the rollups.
    histogram = SteamClient(
        fake_http(fixture_json("appreviewhistogram_5547610_empty.json"))
    ).get_review_histogram(5547610)
    assert histogram.rollups == ()
    assert histogram.start_date is not None


def test_review_histogram_missing(fake_http):
    assert SteamClient(fake_http({"success": 2})).get_review_histogram(1) is None
    assert SteamClient(fake_http([])).get_review_histogram(1) is None


def test_list_by_release_reads_every_game_newest_first(fake_http):
    html = '<a data-ds-appid="7"></a><a data-ds-appid="8"></a>'
    http = fake_http({"results_html": html, "total_count": 131911})
    page = SteamClient(http).list_by_release(start=100)
    assert (page.app_ids, page.total_count) == ([7, 8], 131911)
    params = http.calls[0][1]
    assert (params["sort_by"], params["start"], params["count"]) == ("Released_DESC", 100, 50)
    assert params["category1"] == "998"


def test_most_wishlisted(fake_http):
    http = fake_http({"results_html": '<a data-ds-appid="4093320"></a>', "total_count": 5377})
    page = SteamClient(http).most_wishlisted(start=200)
    assert page.app_ids == [4093320]
    assert http.calls[0][1]["filter"] == "popularwishlist"
    assert "tags" not in http.calls[0][1]
