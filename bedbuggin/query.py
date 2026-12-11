"""Run read-only Cypher against the graph from the terminal.

    uv run graph-query "MATCH (l:Listing)-[:OWNED_BY]->(o:Owner) RETURN o.name, collect(l.address)"

The graph is rebuilt from the ledger, so it is safe to delete (data/bedbuggin-graph).
"""

import json
import sys

from .db import read

DEFAULT = """MATCH (l:Listing)-[:PAID_FOR]->(p:Purchase)
RETURN l.address AS listing, p.source AS source, p.paid AS paid, p.process AS process, p.reused AS reused ORDER BY listing, source"""


def main() -> None:
    cypher = " ".join(sys.argv[1:]).strip() or DEFAULT
    print(cypher, "\n")
    for row in read(cypher, limit=1000):
        print(json.dumps(row, ensure_ascii=False))


if __name__ == "__main__":
    main()
