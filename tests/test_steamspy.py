"""Tests for the SteamSpy client, using a saved response."""

import pytest

from collector import steamspy


def test_get_app(fake_http, fixture_json):
    http = fake_http(fixture_json("steamspy_646570.json"))
    app = steamspy.get_app(http, 646570)

    assert app.peak_players == 8820
    assert app.owners_low == 5_000_000
    assert app.owners_high == 10_000_000
    assert app.playtime_avg_minutes == 5513
    assert app.playtime_median_minutes == 1677
    assert app.reviews_positive == 188839
    assert app.reviews_negative == 4989
    assert http.calls[0][1] == {"request": "appdetails", "appid": 646570}


def test_get_app_unknown_returns_none(fake_http):
    # SteamSpy answers unknown apps with an empty record rather than an error.
    unknown = {"appid": 999, "name": None, "owners": "0 .. 20,000", "positive": 0}
    assert steamspy.get_app(fake_http(unknown), 999) is None


def test_get_app_tolerates_missing_numbers(fake_http):
    app = steamspy.get_app(fake_http({"name": "X", "owners": "", "average_forever": ""}), 1)
    assert (app.owners_low, app.owners_high, app.playtime_avg_minutes) == (None, None, None)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("5,000,000 .. 10,000,000", (5_000_000, 10_000_000)),
        ("0 .. 20,000", (0, 20_000)),
        ("lots", (None, None)),
        ("", (None, None)),
    ],
)
def test_parse_owners(text, expected):
    assert steamspy.parse_owners(text) == expected
