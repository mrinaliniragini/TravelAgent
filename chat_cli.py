"""Chat with the travel agent workflow in the terminal (easy to debug: no browser, no Streamlit reruns).

Run:  python chat_cli.py
Commands: 'trip' shows the form, 'quit' exits.
"""
import asyncio
import json
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

from models import TripRequest  # noqa: E402
from workflow import TravelChat  # noqa: E402


async def main():
    trip = TripRequest()
    chat = TravelChat(trip)
    print("Travel agent - type 'trip' to see the form, 'quit' to exit.\n")

    while True:
        user = input("You: ").strip()
        if not user:
            continue
        if user.lower() in ("quit", "exit"):
            break
        if user.lower() == "trip":
            print(json.dumps(trip.model_dump(mode="json"), indent=2), "\n")
            continue

        for agent, text in await chat.send(user):  # good place for a breakpoint
            print(f"\n[{agent}] {text}")
        print(f"\n  [talking to: {chat.current_agent} | confirmed: {trip.confirmed} | "
              f"flights: {trip.outbound_flight and trip.outbound_flight.flight_number} / "
              f"{trip.return_flight and trip.return_flight.flight_number} | booked: {trip.flight_booking_ref}]\n")


if __name__ == "__main__":
    asyncio.run(main())
