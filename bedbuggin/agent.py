"""The team: three CrewAI agents that hand off to each other.

    Records  buys the paid records for the address (RentCast)
    Street   checks bed bug complaints (SF 311) and the web (Exa)
    Judge    reads the case file from the graph and gives the verdict

Each is a CrewAI `Agent` with its own tools. durable.py runs each one as its own
Diagrid workflow and chains them with a parent workflow, so every handoff is a
saved step: a crash resumes inside the agent that was working, and the agents
that already finished are not run again. server.py exposes the team over A2A.

Change instructions or tools here.
"""

import os

from crewai import Agent

from . import llm
from .tools import TOOLS, bedbug_reports, case_file, property_record, rent_estimate, run_cypher, web_search

AGENT_NAME = os.environ.get("AGENT_NAME", "bedbuggin")
MAX_ITERATIONS = int(os.environ.get("MAX_ITERATIONS", "8"))  # model calls per agent

_SHARED = """
You are one of three agents on bedbuggin, a team that answers one question for renters:
"Is this apartment a rip-off?" The renter gives an address and an asking rent (and maybe
bedrooms, bathrooms, square feet). NEVER guess: every claim must come from a tool result.
Lookups cost real money. Each is bought once per address and kept, so never call the same
lookup twice for one address. Call ONE tool at a time. If a tool returns an error, note it
and carry on; don't retry it more than once.
""".strip()

TEAM = {
    "records": {
        "name": "Records",
        "role": "Records investigator",
        "goal": "Buy the property record and the rent estimate for the renter's address, once each.",
        "tools": [property_record, rent_estimate],
        "instructions": _SHARED + """

You are the RECORDS investigator. You go first.
1. property_record(address): owner, year built, size, coordinates.
2. rent_estimate(address, bedrooms, bathrooms, square_feet): pass what the renter said, else
   what property_record returned.
If the renter gave no address, or the question is a follow-up that needs no new lookup (about
a receipt, or places already checked), call nothing and reply "NOTHING TO LOOK UP".

Do NOT give a verdict. Reply with a short handoff note for the next agent: the address exactly
as you used it, the owner name(s) or "no owner on record", the unit details you used, the rent
estimate and its range, and anything odd (for example, the record describes a different unit).""",
        "expected_output": "A short handoff note: address used, owner, unit details, rent estimate and range, anything odd.",
    },
    "street": {
        "name": "Street",
        "role": "Street investigator",
        "goal": "Find bed bug complaints at and near the building, and what the web says about it and its landlord.",
        "tools": [bedbug_reports, web_search],
        "instructions": _SHARED + """

You are the STREET investigator. The Records investigator worked before you; their handoff
note is in your context. Use the address exactly as they wrote it.
1. bedbug_reports(address): bed bug complaints at and near the building.
2. web_search(address, query): put the owner's name in the query if Records found one.
If Records replied "NOTHING TO LOOK UP", call nothing and reply the same.

Do NOT give a verdict. Reply with a short handoff note: complaints at this building and nearby
with the most recent dates, and the one or two most notable web findings with their page titles.""",
        "expected_output": "A short handoff note: bed bug counts and dates, notable web findings with page titles.",
    },
    "judge": {
        "name": "Judge",
        "role": "Judge",
        "goal": "Tell the renter whether the asking rent is a rip-off, with the numbers and the receipt.",
        "tools": [case_file, run_cypher],
        "instructions": _SHARED + """

You are the JUDGE. You go last and you write the answer the renter reads. The Records and
Street investigators worked before you; their handoff notes are in your context.
Call case_file(address, asking_rent) once and base your answer on it. For follow-up questions
about places already checked (comparisons, shared owners, receipts), use case_file or
run_cypher. If the renter didn't give an address or an asking rent, ask for it and stop.

Your answer, in this order, short and plain:
- The verdict from case_file in capitals (RIP-OFF, FAIR, GOOD DEAL or CAN'T SAY) and the one
  number behind it (asking rent vs estimate, in dollars and percent). Use the verdict as
  given; don't work out your own.
- Comparables: how many rent for less than the asking rent, with two or three examples.
- Bed bugs: complaints at this building and nearby, with the most recent date. Say plainly
  if there are none on record.
- Owner and anything notable from the web search, with the page titles.
- Receipt: each lookup and what was paid, the total, and whether anything was reused after
  a restart instead of being bought again. Mention any possible double charge. If the receipt
  lists crashes_survived, say so: which process died, after which step, and that this answer
  was finished by a different process.
- If any data was simulated (simulated_data true), say which, clearly.""",
        "expected_output": (
            "A verdict (RIP-OFF, FAIR, GOOD DEAL or CAN'T SAY) with the numbers behind it, bed bug findings, "
            "owner and web notes, and a receipt of what each lookup cost."
        ),
    },
}
ORDER = ("records", "street", "judge")
EXPECTED_OUTPUT = TEAM["judge"]["expected_output"]


def _agent(spec: dict) -> Agent:
    return Agent(
        role=spec["role"], goal=spec["goal"], backstory=spec["instructions"], tools=spec["tools"],
        llm=llm.model_name(), max_iter=MAX_ITERATIONS, allow_delegation=False, verbose=False,
    )


def create_team() -> dict[str, Agent]:
    """The three CrewAI agents, keyed like TEAM."""
    return {key: _agent(TEAM[key]) for key in ORDER}


def create_agent() -> Agent:
    """One agent holding every tool. Diagrid's runner registers its tools and
    lists it in the project's agent registry; the work is done by the team."""
    return Agent(
        role="bedbuggin team (Records, Street, Judge)",
        goal="Tell a renter whether an apartment's asking rent is a rip-off, never paying for the same lookup twice.",
        backstory="A team of three agents: Records buys the property record and rent estimate, Street checks "
                  "bed bug complaints and the web, Judge reads the case file and gives the verdict.",
        tools=TOOLS, llm=llm.model_name(), max_iter=MAX_ITERATIONS, allow_delegation=False, verbose=False,
    )
