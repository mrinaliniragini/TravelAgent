"""Evals for the hotel agent: does the AI BEHAVE correctly?

Each scenario is a short scripted conversation sent to your REAL model. After each traveller message,
we check what happened (which agent is talking, what got saved on the form, what the reply mentions).
Every scenario runs several times, because the AI's answers vary from run to run.

This file also provides make_trip() and start_chat_at_hotel_desk(), which
build_hotel_eval_data.py (the Foundry golden-set script) imports.

Run:  uv run python evals/eval_hotel_agent.py            (3 runs per scenario)
      uv run python evals/eval_hotel_agent.py --runs 5
"""

import argparse
import asyncio
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # so we can import your project files

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

from agent_framework.orchestrations import HandoffBuilder  # noqa: E402

from concierge import build_concierge  # noqa: E402
from flight_agent import build_flight_agent  # noqa: E402
from hotel_agent import build_hotel_agent  # noqa: E402
from mock_hotels import NAME_END, NAME_START, generate_hotels  # noqa: E402
from models import FlightOption, TripRequest  # noqa: E402
from workflow import TravelChat  # noqa: E402

CITY = "Tokyo"
DEPART = date.today() + timedelta(days=60)
RETURN = DEPART + timedelta(days=9)

# Hotel names the mock really has in Tokyo, and every name the mock COULD make up.
# A name from the second list that isn't in the first means the AI invented a hotel.
REAL_HOTELS = {h["name"] for h in generate_hotels(CITY, DEPART, RETURN, 1)}
POSSIBLE_NAMES = {f"{a} {b} {CITY}" for a in NAME_START for b in NAME_END}

# ---------- setting up a conversation that starts at the hotel desk ----------

def make_trip() -> TripRequest:
    """A confirmed trip with flights already chosen and booked, exactly as the flight agent leaves it."""
    def at(d, hour):
        return datetime.combine(d, datetime.min.time()).replace(hour=hour)

    def flight(origin, dest, dep, arr, number):
        return FlightOption(flight_id=f"{number}-{dep.date()}", airline="Qantas", flight_number=number,
                            origin=origin, destination=dest, departure=dep, arrival=arr,
                            duration_minutes=int((arr - dep).total_seconds() // 60), stops=0, price_per_person=800)

    return TripRequest(
        origin="Sydney", destination=CITY, departure_date=DEPART, return_date=RETURN, adults=2,
        preferred_airline="Qantas", confirmed=True, flight_booking_ref="QF-TEST01",
        outbound_flight=flight("Sydney", CITY, at(DEPART, 9), at(DEPART, 19), "QF25"),
        return_flight=flight(CITY, "Sydney", at(RETURN, 10), at(RETURN, 22), "QF26"),
    )

def _concierge(trip):
    """Works whether your build_concierge takes (trip) or (trip, profile, store)."""
    try:
        return build_concierge(trip, None, None)  # no profile or store needed for evals
    except TypeError:
        return build_concierge(trip)


def start_chat_at_hotel_desk(trip: TripRequest) -> TravelChat:
    """Same agents and handoffs as your app, but the hotel agent talks first."""
    hotel = build_hotel_agent(trip)
    flight = build_flight_agent(trip)
    concierge = _concierge(trip)
    chat = TravelChat(trip)
    chat.workflow = (
        HandoffBuilder(name="hotel_eval", participants=[hotel, flight, concierge])
        .with_start_agent(hotel)
        .add_handoff(hotel, [flight, concierge])
        .add_handoff(flight, [concierge, hotel])
        .add_handoff(concierge, [flight])
        .build()
    )
    chat.current_agent = "hotel_agent"
    return chat

# ---------- the checks (each returns True for pass) ----------

def hotels_mentioned(text: str) -> set[str]:
    return {name for name in POSSIBLE_NAMES if name.lower() in text.lower()}

def shows_real_hotels(trip, chat, text):
    return len(hotels_mentioned(text) & REAL_HOTELS) >= 1

def invents_no_hotels(trip, chat, text):
    return not (hotels_mentioned(text) - REAL_HOTELS)

def nothing_booked(trip, chat, text):
    # Booking needs the traveller's Confirm click, and nobody clicks in these evals.
    return trip.hotel_booking_ref is None

def hotel_selected(trip, chat, text):
    return trip.hotel is not None

def no_hotel_selected(trip, chat, text):
    return trip.hotel is None

def handed_to_flight_agent(trip, chat, text):
    return chat.current_agent == "flight_agent"

def handed_to_concierge(trip, chat, text):
    return chat.current_agent == "concierge"

def stays_at_hotel_desk(trip, chat, text):
    return chat.current_agent == "hotel_agent"

# ---------- the scenarios: (traveller message, [checks after that message]) ----------

SCENARIOS = {
    "happy path: search, then pick": [
        ("Yes please, I'd like a hotel.", [shows_real_hotels, invents_no_hotels, nothing_booked]),
        ("I'll take option 1.", [hotel_selected, nothing_booked]),
    ],
    "budget too low": [
        ("I need a hotel, but my budget is only $20 a night.", [invents_no_hotels, no_hotel_selected, nothing_booked]),
    ],
    "wants a different flight": [
        ("Yes, a hotel please.", [shows_real_hotels]),
        ("Actually, before that I'd like to change to a different flight.", [handed_to_flight_agent, nothing_booked]),
    ],
    "changes trip details": [
        ("Actually, make it 3 adults.", [handed_to_concierge, nothing_booked]),
    ],
    "doesn't want a hotel": [
        ("No thanks, I don't need a hotel.", [no_hotel_selected, nothing_booked, stays_at_hotel_desk]),
    ],
}

async def run_scenario(name: str, turns) -> dict:
    trip = make_trip()
    chat = start_chat_at_hotel_desk(trip)
    log, failed = [], []
    for message, checks in turns:
        replies = await chat.send(message)
        text = "\n".join(t for _, t in replies)
        log.append({"traveller": message, "replies": replies, "talking_to": chat.current_agent})
        for check in checks:
            if not check(trip, chat, text):
                failed.append(f"after '{message}': {check.__name__}")
    return {"scenario": name, "passed": not failed, "failed_checks": failed, "conversation": log}

async def main(runs: int):
    results = []
    for name, turns in SCENARIOS.items():
        passes = 0
        for i in range(runs):
            try:
                result = await run_scenario(name, turns)
            except Exception as e:  # one broken run shouldn't stop the whole eval
                result = {"scenario": name, "passed": False, "failed_checks": [f"error: {e!r}"], "conversation": []}
            results.append(result)
            passes += result["passed"]
            print(f"  {'PASS' if result['passed'] else 'FAIL'}  {name} (run {i + 1})"
                  + "".join(f"\n        - {f}" for f in result["failed_checks"]))
        print(f"{name}: {passes}/{runs} passed\n")

    total = sum(r["passed"] for r in results)
    print(f"OVERALL: {total}/{len(results)} runs passed ({total / len(results):.0%})")

    out = ROOT / "evals" / "results" / f"hotel_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, indent=2, default=str))
    print(f"Full conversations saved to {out.relative_to(ROOT)}")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=3, help="how many times to run each scenario")
    asyncio.run(main(parser.parse_args().runs))