"""Where the mule accounts sit - offline country attribution and world geometry.

Two questions are answered here, both without touching the network:

1. **Which countries does a flagged account belong to?**  A wallet or transaction alert
   carries network evidence (``geo_country`` on correlated packets).  A wallet whose own
   evidence is thin inherits the countries of the packets correlated with its transactions
   through the graph edges.  :func:`mule_locations` folds that into one row per country:
   how many flagged wallets ("mule accounts") and transaction alerts touch it, the highest
   risk seen, and the providers (ASN / operator) behind the traffic.

2. **What does the world look like on the map?**  The console is offline by design, so the
   basemap cannot come from a tile server.  ``app/assets/world_countries.geojson`` is a
   bundled, simplified Natural Earth 110m country outline set (public domain), with India's
   national boundary replaced by the Government of India's official boundary (LGD via
   bharatlas.com, CC BY 4.0) - including Pakistan-administered Kashmir and Aksai Chin - and
   the neighbouring polygons trimmed to match.  :func:`world_geojson` reads it from disk.
   Marker positions come from a small centroid table (with a polygon centroid fallback for
   any other ISO-2 code).

Everything returns plain dictionaries and lists so the dashboard, the API or a test can
use it without further processing.
"""

from __future__ import annotations

import json
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from src import config

__all__ = [
    "country_centroid",
    "country_name",
    "flag_emoji",
    "mule_locations",
    "world_geojson",
]

#: ISO-2 -> (display name, latitude, longitude).  Covers every country the bundled offline
#: GeoIP table can assign, plus small states / territories that a 110m outline set omits
#: (Hong Kong, Seychelles, Singapore) and whose marker needs an explicit coordinate.
_KNOWN_COUNTRIES: Dict[str, Tuple[str, float, float]] = {
    "BR": ("Brazil", -10.0, -52.0),
    "CH": ("Switzerland", 46.8, 8.2),
    "CN": ("China", 35.0, 104.0),
    "DE": ("Germany", 51.2, 10.4),
    "GB": ("United Kingdom", 54.0, -2.5),
    "HK": ("Hong Kong", 22.32, 114.17),
    "IN": ("India", 22.0, 79.0),
    "NL": ("Netherlands", 52.2, 5.5),
    "PA": ("Panama", 8.5, -80.0),
    "RU": ("Russian Federation", 61.5, 95.0),
    "SC": ("Seychelles", -4.68, 55.49),
    "SE": ("Sweden", 62.0, 15.0),
    "SG": ("Singapore", 1.35, 103.82),
    "TR": ("Turkey", 39.0, 35.0),
    "UA": ("Ukraine", 48.5, 31.2),
    "US": ("United States", 39.8, -98.6),
}


def world_geojson() -> Dict[str, Any]:
    """The bundled offline world outlines (GeoJSON FeatureCollection).

    A missing file yields an empty collection rather than an exception: the map then draws
    only the country markers, and the rest of the console keeps working.
    """
    path: Path = config.WORLD_COUNTRIES_PATH
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"type": "FeatureCollection", "features": []}


def _ring_centroid(ring: Sequence[Sequence[float]]) -> Optional[Tuple[float, float, float]]:
    """(area, latitude, longitude) centroid of one polygon ring, via the shoelace formula."""
    points = [p for p in ring if len(p) >= 2]
    if len(points) < 3:
        return None
    area = 0.0
    cx = 0.0
    cy = 0.0
    for index in range(len(points)):
        x1, y1 = float(points[index][0]), float(points[index][1])
        x2, y2 = float(points[(index + 1) % len(points)][0]), float(points[(index + 1) % len(points)][1])
        cross = x1 * y2 - x2 * y1
        area += cross
        cx += (x1 + x2) * cross
        cy += (y1 + y2) * cross
    area *= 0.5
    if abs(area) < 1e-9:
        mean_lon = sum(float(p[0]) for p in points) / len(points)
        mean_lat = sum(float(p[1]) for p in points) / len(points)
        return (0.0, mean_lat, mean_lon)
    return (abs(area), cy / (6.0 * area), cx / (6.0 * area))


def _geometry_centroid(geometry: Dict[str, Any]) -> Optional[Tuple[float, float]]:
    """Centroid of the largest polygon in a GeoJSON geometry, as (latitude, longitude)."""
    kind = str(geometry.get("type") or "")
    coordinates = geometry.get("coordinates") or []
    polygons: List[Any] = []
    if kind == "Polygon":
        polygons = [coordinates]
    elif kind == "MultiPolygon":
        polygons = list(coordinates)
    best: Optional[Tuple[float, float, float]] = None
    for polygon in polygons:
        if not polygon:
            continue
        ring = polygon[0]
        result = _ring_centroid(ring)
        if result is None:
            continue
        if best is None or result[0] > best[0]:
            best = result
    if best is None:
        return None
    return (best[1], best[2])


@lru_cache(maxsize=1)
def _world_index() -> Tuple[Dict[str, str], Dict[str, Tuple[float, float]]]:
    """Names and (lat, lon) centres for every ISO-2 country: bundled file + known table."""
    names: Dict[str, str] = {}
    centroids: Dict[str, Tuple[float, float]] = {}
    for feature in world_geojson().get("features", []):
        properties = feature.get("properties") or {}
        code = str(properties.get("ISO_A2") or "").strip().upper()
        if len(code) != 2:
            continue
        names[code] = str(properties.get("name") or code)
        centroid = _geometry_centroid(feature.get("geometry") or {})
        if centroid is not None:
            centroids[code] = centroid
    for code, (name, lat, lon) in _KNOWN_COUNTRIES.items():
        names[code] = name
        centroids[code] = (lat, lon)
    return names, centroids


def country_name(code: str) -> str:
    """Display name for an ISO-2 country code (falls back to the code itself)."""
    return _world_index()[0].get(str(code or "").strip().upper(), str(code or "-"))


def country_centroid(code: str) -> Optional[Tuple[float, float]]:
    """(latitude, longitude) centre for an ISO-2 code, or ``None`` if it is unknown."""
    return _world_index()[1].get(str(code or "").strip().upper())


def flag_emoji(code: str) -> str:
    """Unicode flag for an ISO-2 code, or a globe when the code is not two letters."""
    text = str(code or "").strip().upper()
    if len(text) != 2 or not text.isalpha():
        return "\U0001f310"
    return "".join(chr(0x1F1E6 + ord(char) - ord("A")) for char in text)


def _blank_bucket(code: str) -> Dict[str, Any]:
    return {
        "country": code,
        "country_name": country_name(code),
        "alerts": 0,
        "mule_accounts": 0,
        "transaction_alerts": 0,
        "max_risk": 0.0,
        "risk_sum": 0.0,
        "entities": [],
        "providers": set(),
    }


def mule_locations(
    alerts: Sequence[Dict[str, Any]],
    graph: Optional[Dict[str, Any]] = None,
    correlated_rows: Optional[Iterable[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Attribute every flagged account to the countries its network evidence came from.

    ``alerts`` should be the full alert packages (with ``evidence``) so the direct
    ``network_evidence`` countries are available.  ``correlated_rows`` adds the countries of
    every correlated packet by ``txid``; ``graph`` lets a wallet inherit the countries of
    the transactions it takes part in (``in`` / ``out`` edges).  The result is:

    ``{"countries": [...], "located_alerts": n, "unlocated_alerts": n, ...}``

    where each country row has ``country``, ``country_name``, ``alerts``, ``mule_accounts``
    (unique wallet alerts), ``transaction_alerts``, ``max_risk``, ``avg_risk``, ``providers``
    (readable "operator (ASN)" strings) and ``entities`` (one dict per flagged account).
    """
    buckets: Dict[str, Dict[str, Any]] = {}

    def bucket_for(code: str) -> Dict[str, Any]:
        if code not in buckets:
            buckets[code] = _blank_bucket(code)
        return buckets[code]

    tx_countries: Dict[str, set] = defaultdict(set)
    for row in correlated_rows or []:
        code = str(row.get("geo_country") or "").strip().upper()
        if len(code) != 2 or code == "??":
            continue
        txid = str(row.get("txid") or "")
        if txid:
            tx_countries[txid].add(code)
        bucket = bucket_for(code)
        org = str(row.get("asn_org") or "").strip()
        asn = str(row.get("geo_asn") or "").strip()
        if org or asn:
            bucket["providers"].add(f"{org} ({asn})" if org and asn else (org or asn))

    wallet_countries: Dict[str, set] = defaultdict(set)
    for edge in (graph or {}).get("edges", []):
        kind = str(edge.get("edge_type") or "")
        if kind == "in":
            wallet_id, txid = str(edge.get("source") or ""), str(edge.get("target") or "")
        elif kind == "out":
            txid, wallet_id = str(edge.get("source") or ""), str(edge.get("target") or "")
        else:
            continue
        if txid in tx_countries:
            wallet_countries[wallet_id] |= tx_countries[txid]

    located_alerts = 0
    located_wallets: set = set()

    for alert in alerts:
        entity = str(alert.get("entity") or "")
        entity_type = str(alert.get("entity_type") or "")
        evidence = alert.get("evidence") or {}
        countries: set = set()

        records = evidence.get("network_evidence") or []
        for record in records:
            code = str(record.get("geo_country") or "").strip().upper()
            if len(code) == 2 and code != "??":
                countries.add(code)
        if entity_type == "txid":
            countries |= set(tx_countries.get(entity, set()))
        elif entity_type == "wallet":
            countries |= set(wallet_countries.get(entity, set()))
        if not countries:
            continue
        located_alerts += 1
        if entity_type == "wallet":
            located_wallets.add(entity)

        risk = float(alert.get("risk_score") or 0.0)
        reasons = alert.get("reasons") or []
        for code in sorted(countries):
            bucket = bucket_for(code)
            bucket["alerts"] += 1
            bucket["risk_sum"] += risk
            bucket["max_risk"] = max(bucket["max_risk"], risk)
            if entity_type == "wallet":
                bucket["mule_accounts"] += 1
            else:
                bucket["transaction_alerts"] += 1
            bucket["entities"].append(
                {
                    "alert_id": str(alert.get("alert_id") or ""),
                    "entity": entity,
                    "entity_type": entity_type,
                    "risk_score": risk,
                    "reason": str(reasons[0]) if reasons else "",
                }
            )
            for record in records:
                record_code = str(record.get("geo_country") or "").strip().upper()
                if record_code != code:
                    continue
                org = str(record.get("asn_org") or "").strip()
                asn = str(record.get("geo_asn") or "").strip()
                if org or asn:
                    bucket["providers"].add(f"{org} ({asn})" if org and asn else (org or asn))

    countries: List[Dict[str, Any]] = []
    for code, bucket in buckets.items():
        if bucket["alerts"] <= 0:
            continue
        centroid = country_centroid(code)
        bucket["entities"].sort(key=lambda row: (-row["risk_score"], row["entity"]))
        countries.append(
            {
                **bucket,
                "providers": sorted(bucket["providers"]),
                "avg_risk": round(bucket["risk_sum"] / max(bucket["alerts"], 1), 4),
                "max_risk": round(bucket["max_risk"], 4),
                "latitude": centroid[0] if centroid else None,
                "longitude": centroid[1] if centroid else None,
                "flag": flag_emoji(code),
            }
        )
    countries.sort(key=lambda row: (-row["alerts"], -row["max_risk"], row["country"]))

    return {
        "countries": countries,
        "located_alerts": located_alerts,
        "unlocated_alerts": max(len(alerts) - located_alerts, 0),
        "total_alerts": len(alerts),
        "located_wallets": len(located_wallets),
        "distinct_countries": len(countries),
    }
