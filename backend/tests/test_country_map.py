"""The map, the name table and the registry must agree on country codes.

v1.0, 30DEC2026. France, Norway and Taiwan were blank because the map file
carried "-99" or "CN-TW" where the API said FR, NO and TW. Turkey was blank
because the registry's spelling wasn't in our table. Each side looked fine on
its own; the bug lived in the seam, so these tests stand in the seam.
"""

import json
import logging
from pathlib import Path

import pytest
from sqlalchemy import select

from app.etl.loader import backfill_country_codes, load_trial
from app.models import Location
from app.services import geo
from app.services.geo import to_iso2

ROOT = Path(__file__).resolve().parents[2]
GEOJSON = ROOT / "frontend" / "static" / "geo" / "countries.geojson"
NAMES = Path(__file__).parent / "fixtures" / "ctgov_country_names.json"

# Shapes with no ISO code of their own. They keep Natural Earth's -99.
NO_ISO_CODE = {"N. Cyprus", "Somaliland"}
# Dissolved states: no current code, and no honest single successor.
DISSOLVED = {
    "Serbia and Montenegro",
    "Federal Republic of Yugoslavia",
    "Netherlands Antilles",
}


@pytest.fixture(scope="module")
def shapes() -> dict[str, str]:
    features = json.loads(GEOJSON.read_text(encoding="utf-8"))["features"]
    return {f["properties"]["name"]: f["properties"]["iso_a2"] for f in features}


@pytest.mark.parametrize(
    "name,iso", [("France", "FR"), ("Norway", "NO"), ("Taiwan", "TW"), ("Turkey", "TR")]
)
def test_shape_matches_the_code_the_api_returns(shapes, name, iso):
    assert shapes[name] == iso == to_iso2(name)


def test_every_shape_has_a_unique_two_letter_code(shapes):
    codes = [c for n, c in shapes.items() if n not in NO_ISO_CODE]
    bad = [c for c in codes if not (len(c) == 2 and c.isascii() and c.isupper())]
    assert bad == []
    assert len(codes) == len(set(codes))


def test_every_registry_country_name_has_a_code():
    names = json.loads(NAMES.read_text(encoding="utf-8"))
    assert {n for n in names if to_iso2(n) is None} == DISSOLVED


@pytest.mark.parametrize("name", ["Turkey (Türkiye)", "Türkiye", "Turkey"])
def test_turkey_by_any_spelling(name):
    assert to_iso2(name) == "TR"


def test_unknown_name_warns_once(caplog):
    geo._warned_names.discard("Nowherestan")
    with caplog.at_level(logging.WARNING, logger="app.services.geo"):
        to_iso2("Nowherestan")
        to_iso2("Nowherestan")
    assert sum("Nowherestan" in r.getMessage() for r in caplog.records) == 1


def test_backfill_fills_only_missing_codes(db_session, samples_by_nct):
    load_trial(db_session, samples_by_nct["NCT00943072"])
    sites = db_session.scalars(select(Location)).all()
    ids = [s.id for s in sites[:4]]
    for site, (country, code) in zip(
        sites,
        [("Turkey (Türkiye)", None), ("Nowherestan", None), (None, None), ("Turkey (Türkiye)", "ZZ")],
    ):
        site.country, site.country_code = country, code
    db_session.commit()

    assert backfill_country_codes(db_session) == 1
    db_session.commit()
    db_session.expire_all()
    # The row that already had a code keeps it, even a strange one.
    assert [db_session.get(Location, i).country_code for i in ids] == ["TR", None, None, "ZZ"]
    assert backfill_country_codes(db_session) == 0
