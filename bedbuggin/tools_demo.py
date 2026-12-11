"""Call every tool directly: no LLM, no Diagrid. Handy for checking the data
sources and the graph, and for iterating on a tool.

    uv run tools-demo                            # canned paid data, live SF 311
    uv run tools-demo "1450 Franklin St, San Francisco, CA 94109" 3400

Paid sources return canned data unless their API key is set in .env (each real
run uses 2 of RentCast's 50 free monthly requests). Run it twice: the second
run reuses everything from the ledger and pays nothing.
"""

import json
import sys

from . import tools as t

DEFAULT_ADDRESS = "1450 Franklin St, San Francisco, CA 94109"


def call(tool, **kwargs) -> None:
    print(f"\n━━ {tool.name}({json.dumps(kwargs)})")
    out = json.loads(tool.run(**kwargs))
    print(json.dumps(out, indent=2, ensure_ascii=False)[:2500])


def main() -> None:
    address = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_ADDRESS
    asking = float(sys.argv[2]) if len(sys.argv) > 2 else 3400
    call(t.property_record, address=address)
    call(t.rent_estimate, address=address, bedrooms=1, bathrooms=1)
    call(t.bedbug_reports, address=address)
    call(t.web_search, address=address)
    call(t.case_file, address=address, asking_rent=asking)
    call(t.run_cypher, cypher="MATCH (l:Listing)-[:PAID_FOR]->(p:Purchase) RETURN l.address AS listing, p.source AS source, p.paid AS paid, p.reused AS reused")
    call(t.run_cypher, cypher="CREATE (:Hacker {name: 'nope'})")  # rejected: read-only


if __name__ == "__main__":
    main()
