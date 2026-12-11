"""The outside data sources. Each function makes ONE call and returns a small,
plain dict (it goes into the ledger, the graph, the model's context and a
Diagrid checkpoint, so keep it small).

  rentcast_property  RentCast property record      paid  ($0.20 list price)
  rentcast_rent      RentCast rent estimate+comps  paid  ($0.20 list price)
  exa_search         Exa web search                paid  (Exa reports the cost)
  sf311_bedbugs      SF 311 bed bug complaints     free  (city open data)

No key, or BEDBUGGIN_FIXTURES=1: the paid sources return canned data marked
"_simulated", so the whole flow runs without spending anything. The ledger and
the receipt carry that flag through to the answer.
"""

import math
import os
import re
from typing import Any

import httpx

RENTCAST = "https://api.rentcast.io/v1"
EXA = "https://api.exa.ai/search"
SF311 = "https://data.sf.gov/resource/vw6y-z8j6.json"
RENTCAST_LIST_PRICE = 0.20  # per request once the free 50/month are used
TIMEOUT = 25


def fixtures_forced() -> bool:
    return os.environ.get("BEDBUGGIN_FIXTURES", "").lower() in ("1", "true", "yes")


def _simulate(key_env: str) -> bool:
    return fixtures_forced() or not os.environ.get(key_env)


class SourceError(RuntimeError):
    """A source answered with an error the model should hear about."""


def _get(url: str, **kw: Any) -> httpx.Response:
    r = httpx.get(url, timeout=TIMEOUT, **kw)
    if r.status_code >= 400:
        raise SourceError(f"{url.split('/')[2]} returned {r.status_code}: {r.text[:200]}")
    return r


# ------------------------------------------------------------------ RentCast
def rentcast_property(address: str) -> dict[str, Any]:
    if _simulate("RENTCAST_API_KEY"):
        return {**_FAKE_PROPERTY, "address": address, "_simulated": True}
    r = httpx.get(f"{RENTCAST}/properties", params={"address": address, "limit": 1},
                  headers={"X-Api-Key": os.environ["RENTCAST_API_KEY"]}, timeout=TIMEOUT)
    if r.status_code == 404:
        return {"found": False, "address": address, "_cost": 0.0}  # RentCast doesn't bill non-200s
    if r.status_code >= 400:
        raise SourceError(f"RentCast returned {r.status_code}: {r.text[:200]}")
    rows = r.json()
    if not rows:
        return {"found": False, "address": address}
    p = rows[0]
    owner = p.get("owner") or {}
    return {
        "found": True,
        "address": p.get("formattedAddress") or address,
        "lat": p.get("latitude"), "lon": p.get("longitude"),
        "property_type": p.get("propertyType"), "bedrooms": p.get("bedrooms"), "bathrooms": p.get("bathrooms"),
        "sqft": p.get("squareFootage"), "year_built": p.get("yearBuilt"),
        "units_in_building": (p.get("features") or {}).get("unitCount"),
        "last_sale_date": (p.get("lastSaleDate") or "")[:10] or None, "last_sale_price": p.get("lastSalePrice"),
        "owners": (owner.get("names") or [])[:3], "owner_type": owner.get("type"),
        "owner_occupied": p.get("ownerOccupied"),
    }


def rentcast_rent(address: str, bedrooms: float | None = None, bathrooms: float | None = None,
                  sqft: float | None = None, property_type: str | None = None) -> dict[str, Any]:
    if _simulate("RENTCAST_API_KEY"):
        return {**_FAKE_RENT, "_simulated": True}
    params: dict[str, Any] = {"address": address, "compCount": 5}
    for k, v in (("bedrooms", bedrooms), ("bathrooms", bathrooms), ("squareFootage", sqft), ("propertyType", property_type)):
        if v not in (None, "", 0) or (k == "bedrooms" and v == 0):
            params[k] = v
    r = httpx.get(f"{RENTCAST}/avm/rent/long-term", params=params,
                  headers={"X-Api-Key": os.environ["RENTCAST_API_KEY"]}, timeout=TIMEOUT)
    if r.status_code == 404:
        return {"found": False, "_cost": 0.0}
    if r.status_code >= 400:
        raise SourceError(f"RentCast returned {r.status_code}: {r.text[:200]}")
    d = r.json()
    subject = d.get("subjectProperty") or {}
    return {
        "found": True,
        "rent": d.get("rent"), "low": d.get("rentRangeLow"), "high": d.get("rentRangeHigh"),
        "lat": subject.get("latitude") or d.get("latitude"), "lon": subject.get("longitude") or d.get("longitude"),
        "comparables": [
            {
                "address": c.get("formattedAddress"), "rent": c.get("price"), "bedrooms": c.get("bedrooms"),
                "bathrooms": c.get("bathrooms"), "sqft": c.get("squareFootage"),
                "miles": round(c.get("distance") or 0, 2), "similarity": round(c.get("correlation") or 0, 3),
                "listed": (c.get("listedDate") or "")[:10] or None,
            }
            for c in (d.get("comparables") or [])[:5]
        ],
    }


# ------------------------------------------------------------------ Exa
def exa_search(query: str, k: int = 4) -> dict[str, Any]:
    if _simulate("EXA_API_KEY"):
        return {**_FAKE_WEB, "query": query, "_simulated": True}
    r = httpx.post(EXA, headers={"x-api-key": os.environ["EXA_API_KEY"]}, timeout=TIMEOUT,
                   json={"query": query, "type": "auto", "numResults": k, "contents": {"highlights": True}})
    if r.status_code >= 400:
        raise SourceError(f"Exa returned {r.status_code}: {r.text[:200]}")
    d = r.json()
    return {
        "query": query,
        "results": [
            {
                "title": (x.get("title") or "")[:140], "url": x.get("url"),
                "published": (x.get("publishedDate") or "")[:10] or None,
                "excerpt": " … ".join(x.get("highlights") or [])[:500],
            }
            for x in (d.get("results") or [])[:k]
        ],
        "_cost": float((d.get("costDollars") or {}).get("total") or 0.007),
    }


# ------------------------------------------------------------------ SF 311
def _street(address: str) -> tuple[str, str]:
    """'1450 Franklin St Apt 4, San Francisco' -> ('1450', 'FRANKLIN')."""
    m = re.match(r"\s*(\d+)\s+([A-Za-z0-9 ]+?)(?:\s+(?:st|street|ave|avenue|blvd|rd|way|dr|ct|pl|ter|ln)\b|,|$)", address, re.I)
    return (m.group(1), m.group(2).strip().upper()) if m else ("", "")


def _meters(lat1: float, lon1: float, lat2: float, lon2: float) -> int:
    dx = (lon2 - lon1) * 111_320 * math.cos(math.radians(lat1))
    dy = (lat2 - lat1) * 110_540
    return int(round(math.hypot(dx, dy)))


def sf311_bedbugs(address: str, lat: float | None = None, lon: float | None = None, radius_m: int = 150) -> dict[str, Any]:
    """Bed bug complaints filed with SF 311 at this building and near it. Free, live city data."""
    if fixtures_forced():
        return {**_FAKE_BEDBUGS, "_simulated": True}
    number, street = _street(address)
    where = "lower(service_subtype) like '%bed_bug%'"
    if lat is not None and lon is not None:
        where += f" AND within_circle(point_geom, {float(lat)}, {float(lon)}, {int(radius_m)})"
    elif street:
        where += f" AND upper(address) like '% {street} %'"
    else:
        return {"searched": False, "reason": "no coordinates and no street name to search by"}
    rows = _get(SF311, params={
        "$select": "service_request_id,requested_datetime,status_description,address,lat,long",
        "$where": where, "$order": "requested_datetime DESC", "$limit": 200,
    }).json()
    complaints = []
    for x in rows:
        n, s = _street(x.get("address") or "")
        same = bool(number and n == number and s == street)
        try:
            meters = _meters(float(lat), float(lon), float(x["lat"]), float(x["long"])) if lat is not None else None
        except (KeyError, TypeError, ValueError):
            meters = None
        complaints.append({
            "id": x.get("service_request_id"), "date": (x.get("requested_datetime") or "")[:10],
            "status": x.get("status_description"), "address": (x.get("address") or "").split(",")[0].title(),
            "meters_away": meters, "same_building": same,
        })
    same_building = [c for c in complaints if c["same_building"]]
    return {
        "searched": True, "radius_m": radius_m if lat is not None else None,
        "total_nearby": len(complaints), "same_building": len(same_building),
        "most_recent": complaints[0]["date"] if complaints else None,
        "most_recent_same_building": same_building[0]["date"] if same_building else None,
        # the building's own reports first, then the newest of the rest
        "complaints": (same_building + [c for c in complaints if not c["same_building"]])[:12],
        "source": "SF 311 cases (data.sf.gov, dataset vw6y-z8j6), subtype 'infestation bed bugs'",
    }


# ------------------------------------------------------------------ canned data
# Used only when a key is missing or BEDBUGGIN_FIXTURES=1. Clearly fictional.
_FAKE_PROPERTY: dict[str, Any] = {
    "found": True, "lat": 37.7899, "lon": -122.4231, "property_type": "Apartment", "bedrooms": 1, "bathrooms": 1,
    "sqft": 640, "year_built": 1926, "units_in_building": 24, "last_sale_date": "2019-06-14",
    "last_sale_price": 9_800_000, "owners": ["Example Holdings LLC (simulated)"], "owner_type": "Organization",
    "owner_occupied": False,
}
_FAKE_RENT: dict[str, Any] = {
    "found": True, "rent": 2850, "low": 2600, "high": 3100, "lat": 37.7899, "lon": -122.4231,
    "comparables": [
        {"address": "100 Sample St Apt 3 (simulated)", "rent": 2795, "bedrooms": 1, "bathrooms": 1, "sqft": 620, "miles": 0.11, "similarity": 0.97, "listed": "2026-11-20"},
        {"address": "22 Example Ave Apt 9 (simulated)", "rent": 2900, "bedrooms": 1, "bathrooms": 1, "sqft": 680, "miles": 0.18, "similarity": 0.95, "listed": "2026-11-28"},
        {"address": "7 Placeholder Pl Apt 1 (simulated)", "rent": 2650, "bedrooms": 1, "bathrooms": 1, "sqft": 600, "miles": 0.24, "similarity": 0.93, "listed": "2026-12-01"},
        {"address": "310 Demo Blvd Apt 12 (simulated)", "rent": 3050, "bedrooms": 1, "bathrooms": 1, "sqft": 700, "miles": 0.31, "similarity": 0.91, "listed": "2026-11-11"},
        {"address": "48 Mock Way Apt 5 (simulated)", "rent": 2875, "bedrooms": 1, "bathrooms": 1, "sqft": 655, "miles": 0.36, "similarity": 0.9, "listed": "2026-12-05"},
    ],
}
_FAKE_WEB: dict[str, Any] = {
    "results": [
        {"title": "Tenant reviews for this building (simulated)", "url": "https://example.com/reviews", "published": "2026-09-02",
         "excerpt": "Simulated result: tenants mention slow repairs and a pest treatment in 2025."},
        {"title": "Neighborhood rent report (simulated)", "url": "https://example.com/rents", "published": "2026-11-15",
         "excerpt": "Simulated result: one-bedroom rents in the area were flat over the autumn."},
    ],
}
_FAKE_BEDBUGS: dict[str, Any] = {
    "searched": True, "radius_m": 150, "total_nearby": 3, "same_building": 1, "most_recent": "2026-08-19",
    "most_recent_same_building": "2025-03-02",
    "complaints": [
        {"id": "sim-1", "date": "2025-03-02", "status": "Closed", "address": "Same Building (Simulated)", "meters_away": 0, "same_building": True},
        {"id": "sim-2", "date": "2026-08-19", "status": "Closed", "address": "Next Door (Simulated)", "meters_away": 40, "same_building": False},
        {"id": "sim-3", "date": "2024-11-07", "status": "Closed", "address": "Down The Block (Simulated)", "meters_away": 120, "same_building": False},
    ],
    "source": "simulated",
}
