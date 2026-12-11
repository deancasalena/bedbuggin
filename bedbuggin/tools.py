"""The agent's tools.

Four lookups, each with its own data source, and two ways to read the graph:

  property_record   RentCast  paid   who owns it, when it was built, size
  rent_estimate     RentCast  paid   what it should rent for + comparable units
  bedbug_reports    SF 311    free   bed bug complaints at and near the building
  web_search        Exa       paid   news and reviews about the building/landlord
  case_file         graph            everything on file, the verdict, the receipt
  run_cypher        graph            free-form read-only questions

Every lookup goes through `ledger.buy()`, so a step that Diagrid re-runs after
a crash reuses what was already paid for. Every result is written to the graph.

Rules for tools here (from the starter's hard-won notes): give every optional
argument a Python default, return a JSON string, keep outputs small, and don't
use `from __future__ import annotations` (it breaks CrewAI's argument schema).
"""

import json
import logging
from typing import Any, Optional

import httpx
from crewai.tools import tool

from . import graph, ledger, sources
from .db import assert_read_only, read

log = logging.getLogger("bedbuggin.tools")


def _json(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, default=str)


def _lookup(address: str, source: str, label: str, list_price: float, fetch: Any) -> str:
    """Buy (or reuse) one lookup, write it to the graph, and tell the model
    what it cost. Errors go back as JSON so the model can carry on."""
    try:
        result, purchase = ledger.buy(address, source, fetch, list_price=list_price, label=label)
        graph.ingest(address, {**purchase, "result": result})
    except sources.SourceError as e:
        return _json({"error": str(e), "source": source})
    except httpx.HTTPError as e:  # couldn't reach the source, or it timed out
        return _json({"error": f"could not reach the source ({type(e).__name__}: {e})"[:300], "source": source})
    return _json({
        **result,
        "purchase": {
            "paid": purchase.get("cost", 0.0),
            "already_bought_reused": purchase.get("reused", 0) > 0,
            "simulated_data": purchase.get("simulated", False),
        },
    })


@tool
def property_record(address: str) -> str:
    """PAID lookup (RentCast). The public property record for an address: owner name(s), year built,
    size, bedrooms and bathrooms, last sale, and coordinates. Call this FIRST for a new address.
    `address` is the full street address, e.g. "1450 Franklin St, San Francisco, CA 94109"."""
    return _lookup(address, graph.PROPERTY, "RentCast property record", sources.RENTCAST_LIST_PRICE,
                   lambda: sources.rentcast_property(address))


@tool
def rent_estimate(address: str, bedrooms: Optional[float] = None, bathrooms: Optional[float] = None,
                  square_feet: Optional[float] = None) -> str:
    """PAID lookup (RentCast). What this unit should rent for (estimate with a low-high range) and up to
    five comparable rentals nearby with their rents. Pass bedrooms / bathrooms / square_feet when the
    user gave them or property_record returned them; they make the estimate more accurate."""
    return _lookup(address, graph.RENT, "RentCast rent estimate + comparables", sources.RENTCAST_LIST_PRICE,
                   lambda: sources.rentcast_rent(address, bedrooms, bathrooms, square_feet))


@tool
def bedbug_reports(address: str) -> str:
    """FREE lookup (San Francisco 311 open data). Bed bug complaints filed at this building and within
    about 150 metres of it, newest first. Call it after property_record, which supplies the coordinates."""
    known = ledger.load(address)["entries"]
    lat = lon = None
    for src in (graph.PROPERTY, graph.RENT):
        r = (known.get(src) or {}).get("result") or {}
        if r.get("lat") is not None and r.get("lon") is not None:
            lat, lon = r["lat"], r["lon"]
            break
    return _lookup(address, graph.BEDBUGS, "SF 311 bed bug complaints", 0.0,
                   lambda: sources.sf311_bedbugs(address, lat, lon))


@tool
def web_search(address: str, query: str = "") -> str:
    """PAID lookup (Exa web search). Recent news, tenant reviews and complaints about the building or its
    landlord. `query` is optional; by default it searches for the address plus reviews and complaints.
    If property_record found an owner, put the owner's name in `query`."""
    q = query.strip() or f"{address} apartment building tenant reviews complaints landlord"
    return _lookup(address, graph.WEB, "Exa web search", 0.007, lambda: sources.exa_search(q))


@tool
def case_file(address: str, asking_rent: float = 0) -> str:
    """Everything on file for an address, read from the graph: the listing, owner (and any other listing
    already checked that has the same owner), rent estimate, comparables, bed bug complaints, web pages,
    the VERDICT (worked out by arithmetic) and the RECEIPT (what was bought, what it cost, and anything
    a restart reused instead of buying again). Call this LAST, with the asking rent, and base your
    answer on it."""
    graph.sync(address)  # rebuild from the ledger if a restart wiped the graph
    if asking_rent:
        graph.set_asking_rent(address, asking_rent)
    return _json(graph.case_file(address))


@tool
def run_cypher(cypher: str, params: Optional[dict[str, Any]] = None) -> str:
    """Run a READ-ONLY Cypher query against the case-file graph, for follow-up questions the other tools
    don't answer (e.g. comparing two listings already checked, or listings that share an owner).
    Labels: Listing, Owner, RentEstimate, Comparable, Complaint, WebPage, Purchase. Relationships:
    (Listing)-[:OWNED_BY]->(Owner), -[:HAS_ESTIMATE]->(RentEstimate), -[:COMPARABLE_TO {miles, similarity}]->(Comparable),
    -[:NEAR {meters, same_building}]->(Complaint), -[:MENTIONED_IN]->(WebPage), -[:PAID_FOR]->(Purchase);
    every fact -[:BOUGHT_IN]->(Purchase). Always RETURN properties, not whole nodes. Max 50 rows."""
    try:
        assert_read_only(cypher, params or {})
        rows = read(cypher, params or {})
        return _json({"rows": rows, "rowCount": len(rows)})
    except Exception as e:  # hand the error back so the model can fix its query
        return _json({"error": str(e)})


PAID_TOOLS = ("property_record", "rent_estimate", "web_search")
TOOLS = [property_record, rent_estimate, bedbug_reports, web_search, case_file, run_cypher]
