"""Offline geography tests: bundled world outlines and mule-account attribution.

The console promises to run with no internet connection, so both halves of the map are
checked here: the basemap geometry exists in the repository and carries real country
outlines, and :func:`src.utils.geography.mule_locations` folds alert network evidence,
correlated packets and graph edges into one country row per flagged entity.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src import config  # noqa: E402
from src.utils import geography  # noqa: E402


def _contains(geometry, longitude: float, latitude: float) -> bool:
    """Pure-Python point-in-polygon test for a GeoJSON Polygon / MultiPolygon."""
    polygons = [geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"]

    def in_ring(ring) -> bool:
        inside = False
        x, y = longitude, latitude
        previous = len(ring) - 1
        for index, point in enumerate(ring):
            xi, yi = point[0], point[1]
            xj, yj = ring[previous][0], ring[previous][1]
            if ((yi > y) != (yj > y)) and (x < (xj - xi) * (y - yi) / (yj - yi) + xi):
                inside = not inside
            previous = index
        return inside

    for polygon in polygons:
        outer, holes = polygon[0], polygon[1:]
        if in_ring(outer) and not any(in_ring(hole) for hole in holes):
            return True
    return False


def test_bundled_world_map_is_complete_and_offline():
    """The map geometry ships in the repo (no tile server) and covers the real world."""
    path = config.WORLD_COUNTRIES_PATH
    assert path.exists() and path.stat().st_size > 100_000, "bundled Natural Earth outlines missing"
    collection = geography.world_geojson()
    assert collection["type"] == "FeatureCollection"
    features = {feature["properties"]["ISO_A2"]: feature["geometry"] for feature in collection["features"]}
    assert len(features) > 150
    # large countries are polygons; small ones the dataset can mention are known separately
    for code in ("IN", "BR", "GB", "SE", "PA", "US", "DE", "PK", "CN"):
        assert code in features, code
    for code in ("IN", "BR", "GB", "SE", "PA", "SC", "HK"):
        centroid = geography.country_centroid(code)
        assert centroid is not None
        latitude, longitude = centroid
        assert -90 <= latitude <= 90 and -180 <= longitude <= 180
    assert geography.flag_emoji("IN") == "🇮🇳"
    assert geography.country_name("SC") == "Seychelles"

    # The full map of India: Pakistan-administered Kashmir (Gilgit-Baltistan and Azad
    # Kashmir) and Aksai Chin must sit inside India, not inside Pakistan or China.
    for name, longitude, latitude in (
        ("Gilgit-Baltistan", 74.31, 35.92),
        ("Skardu", 75.63, 35.30),
        ("Muzaffarabad", 73.47, 34.37),
        ("Mirpur", 73.75, 33.15),
        ("Kargil", 76.13, 34.56),
        ("Siachen", 77.00, 35.45),
        ("Aksai Chin", 79.50, 35.00),
        ("Tawang", 91.86, 27.59),
    ):
        assert _contains(features["IN"], longitude, latitude), name
        assert not _contains(features["PK"], longitude, latitude), name
        assert not _contains(features["CN"], longitude, latitude), name
    assert _contains(features["PK"], 73.05, 33.68), "Islamabad must stay in Pakistan"
    assert _contains(features["CN"], 80.10, 32.50), "Ngari must stay in China"
    assert "Pakistan-administered Kashmir" in collection.get("attribution", "")


def _alert(alert_id: str, entity: str, kind: str, risk: float, evidence_countries=()):
    return {
        "alert_id": alert_id,
        "entity": entity,
        "entity_type": kind,
        "risk_score": risk,
        "confidence": 0.9,
        "reasons": [f"reason for {alert_id}"],
        "recommended_action": "Escalate",
        "evidence": {
            "network_evidence": [
                {"geo_country": code, "geo_asn": "AS1", "asn_org": "Example Net"}
                for code in evidence_countries
            ]
        },
    }


def test_mule_locations_attributes_wallets_and_transactions():
    """Countries come from alert evidence *and* from correlated packets through the graph."""
    alerts = [
        _alert("A1", "wallet_one", "wallet", 0.95, ["SC"]),
        _alert("A2", "tx_two", "txid", 0.80),
        _alert("A3", "tx_unknown", "txid", 0.60),
    ]
    correlated = [
        {"txid": "tx_two", "geo_country": "IN", "geo_asn": "AS9498", "asn_org": "Bharti Airtel Ltd"},
        {"txid": "tx_two", "geo_country": "IN", "geo_asn": "AS9498", "asn_org": "Bharti Airtel Ltd"},
    ]
    graph = {
        "edges": [
            {"source": "tx_two", "target": "wallet_one", "edge_type": "out"},
            {"source": "wallet_one", "target": "other_tx", "edge_type": "in"},
        ]
    }

    result = geography.mule_locations(alerts, graph, correlated)
    assert result["total_alerts"] == 3
    assert result["located_alerts"] == 2
    assert result["unlocated_alerts"] == 1
    assert result["located_wallets"] == 1
    rows = {row["country"]: row for row in result["countries"]}
    assert set(rows) == {"SC", "IN"}
    # wallet_one carries evidence in SC and inherits IN through the tx_two edge
    assert rows["SC"]["mule_accounts"] == 1
    assert rows["IN"]["mule_accounts"] == 1
    assert rows["IN"]["alerts"] == 2
    assert rows["IN"]["providers"] == ["Bharti Airtel Ltd (AS9498)"]
    assert rows["IN"]["max_risk"] == 0.95
    assert rows["IN"]["country_name"] == "India"
    assert rows["IN"]["latitude"] is not None and rows["IN"]["longitude"] is not None
    assert any(entity["alert_id"] == "A2" for entity in rows["IN"]["entities"])
    # ranked by alerts, then max risk
    assert result["countries"][0]["country"] == "IN"
