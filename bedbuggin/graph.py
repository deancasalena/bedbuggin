"""Ledger -> graph, and the questions we ask the graph.

Graph model

  (:Listing {id, address, asking_rent, bedrooms, bathrooms, sqft, year_built, lat, lon})
  (:Listing)-[:OWNED_BY]->(:Owner {name})
  (:Listing)-[:HAS_ESTIMATE]->(:RentEstimate {id, rent, low, high})
  (:Listing)-[:COMPARABLE_TO {miles, similarity}]->(:Comparable {address, rent, bedrooms, bathrooms, sqft, listed})
  (:Listing)-[:NEAR {meters, same_building}]->(:Complaint {id, kind, date, status, address})
  (:Listing)-[:MENTIONED_IN]->(:WebPage {url, title, published, excerpt})
  (:Listing)-[:PAID_FOR]->(:Purchase {id, source, what, paid, bought_at, process, reused, simulated})
  (fact)-[:BOUGHT_IN]->(:Purchase)      every fact points at the purchase that paid for it

Owners, comparables and complaints are shared between listings, so checking a
second apartment links it to the first wherever they overlap (same landlord,
same comparable unit, same bed bug complaint down the block).
"""

import logging
from statistics import median
from typing import Any

from . import db, ledger

log = logging.getLogger("bedbuggin.graph")

# source name -> how its ledger result becomes nodes and relationships
PROPERTY, RENT, BEDBUGS, WEB = "property_record", "rent_estimate", "bedbug_reports", "web_search"


def _purchase(lid: str, e: dict[str, Any]) -> str:
    pid = f"{lid}/{e['source']}"
    db.write(
        """MERGE (l:Listing {id: $lid})
           MERGE (p:Purchase {id: $pid})
           SET p.source = $source, p.what = $what, p.paid = $paid, p.bought_at = $at, p.process = $boot,
               p.reused = $reused, p.simulated = $sim
           MERGE (l)-[:PAID_FOR]->(p)""",
        {"lid": lid, "pid": pid, "source": e["source"], "what": e.get("label", ""), "paid": float(e.get("cost", 0.0)),
         "at": e.get("bought_at"), "boot": e.get("boot"), "reused": int(e.get("reused", 0)), "sim": bool(e.get("simulated"))},
    )
    return pid


def ingest(address: str, e: dict[str, Any]) -> None:
    """Write one bought ledger entry into the graph. Safe to repeat."""
    if e.get("state") != "bought":
        return
    lid, r = ledger.address_key(address), e.get("result") or {}
    db.write("MERGE (l:Listing {id: $lid}) ON CREATE SET l.address = $address", {"lid": lid, "address": address})
    pid = _purchase(lid, e)
    src = e["source"]
    if src == PROPERTY and r.get("found"):
        db.write(
            """MATCH (l:Listing {id: $lid})
               SET l.bedrooms = $r.bedrooms, l.bathrooms = $r.bathrooms, l.sqft = $r.sqft, l.year_built = $r.year_built,
                   l.property_type = $r.property_type, l.units_in_building = $r.units_in_building,
                   l.lat = $r.lat, l.lon = $r.lon, l.last_sale_date = $r.last_sale_date,
                   l.last_sale_price = $r.last_sale_price, l.owner_occupied = $r.owner_occupied""",
            {"lid": lid, "r": {k: r.get(k) for k in ("bedrooms", "bathrooms", "sqft", "year_built", "property_type",
                                                    "units_in_building", "lat", "lon", "last_sale_date",
                                                    "last_sale_price", "owner_occupied")}},
        )
        for name in r.get("owners") or []:
            db.write(
                """MATCH (l:Listing {id: $lid}), (p:Purchase {id: $pid})
                   MERGE (o:Owner {name: $name}) SET o.type = $type
                   MERGE (l)-[:OWNED_BY]->(o) MERGE (o)-[:BOUGHT_IN]->(p)""",
                {"lid": lid, "pid": pid, "name": name, "type": r.get("owner_type")},
            )
    elif src == RENT and r.get("found"):
        db.write(
            """MATCH (l:Listing {id: $lid}), (p:Purchase {id: $pid})
               MERGE (e:RentEstimate {id: $lid}) SET e.rent = $rent, e.low = $low, e.high = $high
               MERGE (l)-[:HAS_ESTIMATE]->(e) MERGE (e)-[:BOUGHT_IN]->(p)""",
            {"lid": lid, "pid": pid, "rent": r.get("rent"), "low": r.get("low"), "high": r.get("high")},
        )
        for c in r.get("comparables") or []:
            if not c.get("address"):
                continue
            db.write(
                """MATCH (l:Listing {id: $lid}), (p:Purchase {id: $pid})
                   MERGE (c:Comparable {address: $c.address})
                   SET c.rent = $c.rent, c.bedrooms = $c.bedrooms, c.bathrooms = $c.bathrooms, c.sqft = $c.sqft, c.listed = $c.listed
                   MERGE (l)-[rel:COMPARABLE_TO]->(c) SET rel.miles = $c.miles, rel.similarity = $c.similarity
                   MERGE (c)-[:BOUGHT_IN]->(p)""",
                {"lid": lid, "pid": pid, "c": c},
            )
    elif src == BEDBUGS:
        # The totals live on the listing: only the first dozen complaints become nodes.
        db.write(
            """MATCH (l:Listing {id: $lid})
               SET l.bedbugs_nearby = $total, l.bedbugs_same_building = $same, l.bedbugs_most_recent = $recent,
                   l.bedbugs_radius_m = $radius""",
            {"lid": lid, "total": r.get("total_nearby"), "same": r.get("same_building"),
             "recent": r.get("most_recent"), "radius": r.get("radius_m")},
        )
        for c in r.get("complaints") or []:
            db.write(
                """MATCH (l:Listing {id: $lid}), (p:Purchase {id: $pid})
                   MERGE (c:Complaint {id: $c.id})
                   SET c.kind = 'bed bugs', c.date = $c.date, c.status = $c.status, c.address = $c.address
                   MERGE (l)-[rel:NEAR]->(c) SET rel.meters = $c.meters_away, rel.same_building = $c.same_building
                   MERGE (c)-[:BOUGHT_IN]->(p)""",
                {"lid": lid, "pid": pid, "c": c},
            )
    elif src == WEB:
        for w in r.get("results") or []:
            if not w.get("url"):
                continue
            db.write(
                """MATCH (l:Listing {id: $lid}), (p:Purchase {id: $pid})
                   MERGE (w:WebPage {url: $w.url}) SET w.title = $w.title, w.published = $w.published, w.excerpt = $w.excerpt
                   MERGE (l)-[:MENTIONED_IN]->(w) MERGE (w)-[:BOUGHT_IN]->(p)""",
                {"lid": lid, "pid": pid, "w": w},
            )


def sync(address: str) -> int:
    """Replay this address's ledger into the graph (rebuilds it after a restart
    wiped the graph file). Returns how many purchases were replayed."""
    entries = [e for e in ledger.load(address)["entries"].values() if e.get("state") == "bought"]
    for e in entries:
        ingest(address, e)
    return len(entries)


def forget(address: str) -> None:
    """Drop a listing and its purchases from this process's graph (shared facts such
    as comparables and complaints stay; the next check links to them again)."""
    lid = ledger.address_key(address)
    db.write("MATCH (l:Listing {id: $lid}) OPTIONAL MATCH (l)-[:PAID_FOR]->(p:Purchase) "
             "OPTIONAL MATCH (l)-[:HAS_ESTIMATE]->(e:RentEstimate) DETACH DELETE p, e, l", {"lid": lid})


def set_asking_rent(address: str, asking_rent: float) -> None:
    db.write("MERGE (l:Listing {id: $lid}) ON CREATE SET l.address = $a SET l.asking_rent = $rent",
             {"lid": ledger.address_key(address), "a": address, "rent": float(asking_rent)})


def case_file(address: str) -> dict[str, Any]:
    """Everything the graph knows about a listing, with the verdict worked out
    here (not by the model), so a restart can't change the conclusion."""
    lid = ledger.address_key(address)
    rows = db.read(
        """MATCH (l:Listing {id: $lid})
           OPTIONAL MATCH (l)-[:HAS_ESTIMATE]->(e:RentEstimate)
           RETURN l.address AS address, l.asking_rent AS asking_rent, l.bedrooms AS bedrooms, l.bathrooms AS bathrooms,
                  l.sqft AS sqft, l.year_built AS year_built, l.property_type AS property_type,
                  l.units_in_building AS units_in_building, l.last_sale_date AS last_sale_date,
                  l.last_sale_price AS last_sale_price, l.owner_occupied AS owner_occupied,
                  l.bedbugs_nearby AS bedbugs_nearby, l.bedbugs_same_building AS bedbugs_same_building,
                  l.bedbugs_most_recent AS bedbugs_most_recent, l.bedbugs_radius_m AS bedbugs_radius_m,
                  e.rent AS estimate, e.low AS estimate_low, e.high AS estimate_high""",
        {"lid": lid},
    )
    if not rows:
        return {"error": f"Nothing on file for {address!r} yet. Run the lookups first."}
    listing = rows[0]
    owners = db.read(
        """MATCH (l:Listing {id: $lid})-[:OWNED_BY]->(o:Owner)
           OPTIONAL MATCH (o)<-[:OWNED_BY]-(other:Listing) WHERE other.id <> $lid
           RETURN o.name AS name, o.type AS type, collect(DISTINCT other.address) AS other_listings_checked""",
        {"lid": lid},
    )
    comps = db.read(
        """MATCH (l:Listing {id: $lid})-[r:COMPARABLE_TO]->(c:Comparable)
           RETURN c.address AS address, c.rent AS rent, c.bedrooms AS bedrooms, c.bathrooms AS bathrooms,
                  c.sqft AS sqft, r.miles AS miles, r.similarity AS similarity ORDER BY r.similarity DESC""",
        {"lid": lid},
    )
    bugs = db.read(
        """MATCH (l:Listing {id: $lid})-[r:NEAR]->(c:Complaint)
           RETURN c.id AS id, c.date AS date, c.status AS status, c.address AS address, r.meters AS meters_away,
                  r.same_building AS same_building ORDER BY c.date DESC""",
        {"lid": lid},
    )
    pages = db.read(
        "MATCH (:Listing {id: $lid})-[:MENTIONED_IN]->(w:WebPage) RETURN w.title AS title, w.url AS url, w.published AS published, w.excerpt AS excerpt",
        {"lid": lid},
    )
    same_building = listing.pop("bedbugs_same_building", None) or sum(1 for b in bugs if b["same_building"])
    return {
        "listing": listing, "owners": owners, "comparables": comps,
        "bed_bug_complaints": {
            "same_building": same_building,
            "nearby_total": listing.pop("bedbugs_nearby", None) or len(bugs),
            "within_metres": listing.pop("bedbugs_radius_m", None),
            "most_recent": listing.pop("bedbugs_most_recent", None) or (bugs[0]["date"] if bugs else None),
            "reports_shown": bugs[:8],
        },
        "web": pages,
        "verdict": verdict(listing, comps, bugs, same_building),
        "receipt": ledger.receipt(address),
    }


def verdict(listing: dict[str, Any], comps: list[dict[str, Any]], bugs: list[dict[str, Any]],
            same_building: int | None = None) -> dict[str, Any]:
    """Plain arithmetic, so the same facts always give the same answer.
    `same_building` is the lookup's total when known; `bugs` is a capped list."""
    asking, estimate = listing.get("asking_rent"), listing.get("estimate")
    comp_rents = [c["rent"] for c in comps if c.get("rent")]
    out: dict[str, Any] = {"comparable_median": median(comp_rents) if comp_rents else None}
    if not asking or not estimate:
        return {**out, "call": "CAN'T SAY", "why": "need both the asking rent and a rent estimate"}
    pct = round((asking - estimate) / estimate * 100, 1)
    out.update(asking_rent=asking, estimate=estimate, percent_vs_estimate=pct, dollars_vs_estimate=round(asking - estimate),
               comparables_cheaper_than_asking=sum(1 for r in comp_rents if r < asking), comparables_total=len(comp_rents))
    high = listing.get("estimate_high") or estimate * 1.1
    low = listing.get("estimate_low") or estimate * 0.9
    if asking > high:
        call = "RIP-OFF"
    elif asking < low:
        call = "GOOD DEAL"
    else:
        call = "FAIR"
    if same_building is None:
        same_building = sum(1 for b in bugs if b["same_building"])
    if same_building:
        out["bed_bug_warning"] = f"{same_building} bed bug complaint(s) on record at this building"
    return {**out, "call": call,
            "why": f"asking is {abs(pct)}% {'above' if pct > 0 else 'below'} the estimate; the estimate's range is ${low:,.0f}-${high:,.0f}"}
