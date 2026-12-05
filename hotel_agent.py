import json
import random
import string
from datetime import date, timedelta
from typing import Annotated, Optional
from agent_framework import Agent
from dotenv import load_dotenv
from pydantic import Field
from core import getfoundryclient
from mock_hotels import generate_hotels
from models import HotelOption, TripRequest, UserProfile
from profile_memory import ProfileContextProvider
from agent_framework import Agent, tool

load_dotenv()


def _error(message: str) -> str:
    return json.dumps({"ok": False, "error": message})


class HotelTools:
    """Tools for the hotel agent. City and dates always come from the form and the chosen flights."""

    def __init__(self, trip: TripRequest):
        self.trip = trip
        self._results: dict[str, HotelOption] = {}  # hotels the agent has been shown

    def search_hotels(
        self,
        max_price_per_night: Annotated[Optional[float], Field(
            description="Only if the traveller gave a budget: the most they want to pay per room per night, in AUD.")] = None,
        min_stars: Annotated[Optional[int], Field(description="Only if the traveller asked: minimum star rating, 3 to 5.")] = None,
        area: Annotated[Optional[str], Field(
            description="Only if the traveller asked for an area, e.g. 'City Centre' or 'Waterfront'.")] = None,
        rooms: Annotated[Optional[int], Field(
            description="Leave empty to use 1 room per 2 adults. Set it only if the traveller asks for a different number.")] = None,
        nights: Annotated[Optional[int], Field(
            description="ONLY for one-way trips, where there is no return flight: how many nights the traveller wants.")] = None,
    ) -> str:
        """Search hotels in the destination for the dates of the chosen flights. Returns up to 5 options, best rated first."""
        trip = self.trip
        if not trip.confirmed:
            return _error("The trip is not confirmed yet. Hand the conversation back to the concierge.")
        if not trip.flights_chosen():
            return _error("Flights haven't been chosen yet. Hand the conversation to the flight agent first.")

        check_in = trip.hotel_check_in()
        check_out = trip.hotel_check_out()
        if check_out is None:  # one-way trip
            if not nights:
                return _error("This is a one-way trip. Ask the traveller how many nights they need, then search again with nights.")
            check_out = check_in + timedelta(days=int(nights))
        if check_out <= check_in:
            return _error("The return flight leaves on the day the outbound flight lands, so no hotel night is needed.")

        room_count = int(rooms) if rooms else trip.default_rooms()
        available = [h for h in generate_hotels(trip.destination, check_in, check_out, room_count)
                     if h["rooms_left"] >= room_count]
        matches = [
            h for h in available
            if (not max_price_per_night or h["price_per_night"] <= float(max_price_per_night))
            and (not min_stars or h["stars"] >= int(min_stars))
            and (not area or area.strip().lower() in h["area"].lower())
        ]

        result = {"ok": True, "city": trip.destination, "check_in": check_in.isoformat(),
                  "check_out": check_out.isoformat(), "nights": (check_out - check_in).days,
                  "rooms": room_count, "guests": trip.passengers()}
        if not matches:
            cheapest = min((h["price_per_night"] for h in available), default=None)
            result.update(hotels=[], no_matching_hotels=True, hotels_with_rooms=len(available),
                          cheapest_price_per_night=cheapest)
            return json.dumps(result)

        options = sorted(matches, key=lambda h: (-h["guest_rating"], h["price_per_night"]))[:5]
        for h in options:
            h["total_price"] = h["price_per_night"] * h["nights"] * h["rooms"]
            self._results[h["hotel_id"]] = HotelOption(**{k: h[k] for k in HotelOption.model_fields})
        result["hotels"] = options
        return json.dumps(result)

    def select_hotel(
        self,
        hotel_id: Annotated[str, Field(description="The hotel_id from search_hotels results")],
    ) -> str:
        """Save the hotel the traveller chose. Only use hotel_ids returned by search_hotels."""
        option = self._results.get((hotel_id or "").strip())
        if option is None:
            return _error(f"Unknown hotel_id '{hotel_id}'. Select only hotels returned by search_hotels.")
        if option.check_in != self.trip.hotel_check_in():
            return _error("The flights have changed since this search. Search hotels again.")
        self.trip.hotel = option
        self.trip.hotel_booking_ref = None
        return json.dumps({"ok": True, "hotel": option.model_dump(mode="json"), "total_price": self.trip.hotel_total()})

    def book_hotel(self) -> str:
        """Book the selected hotel. Call ONLY after the traveller explicitly says yes to booking."""
        trip = self.trip
        if trip.hotel_booking_ref:
            return json.dumps({"ok": True, "already_booked": True, "booking_ref": trip.hotel_booking_ref})
        if trip.hotel is None:
            return _error("No hotel selected yet.")
        trip.hotel_booking_ref = "HT-" + "".join(random.choices(string.ascii_uppercase + string.digits, k=6))
        return json.dumps({"ok": True, "booking_ref": trip.hotel_booking_ref,
                           "total_price": trip.hotel_total(), "currency": "AUD"})


def hotel_instructions() -> str:
    return f"""You are the hotel specialist for a friendly travel agency. Today's date is {date.today().isoformat()}.
The concierge has confirmed the trip and the flight specialist has chosen the flights. The tools already know
the city, the check-in date (the day the outbound flight lands), the check-out date (the day the return flight
leaves) and the number of guests. Never ask the traveller for any of these.

How to work:
- When you receive the conversation, immediately call search_hotels. Don't ask about budget or area first.
  Only pass max_price_per_night, min_stars or area if the traveller has mentioned them.
- For one-way trips there is no check-out date: ask how many nights they need, then search with nights.
- Show at most 5 options as a short numbered list: name, stars, area, guest rating, room type, price per night,
  TOTAL price for the stay, and whether breakfast and free cancellation are included. Add one line on trade-offs.
- Tell the traveller the check-in and check-out dates you searched for.
- Only ever mention hotels returned by search_hotels. Never invent hotels, prices or facilities.
- If search_hotels says no_matching_hotels, say so plainly and suggest loosening the budget, stars or area.
- When the traveller picks a hotel, call select_hotel with its hotel_id, then call book_hotel straight away.
  Don't ask "shall I book it?" in the chat: the app shows the traveller a Confirm booking button for book_hotel,
  and the booking only happens if they click Confirm.
- If book_hotel succeeds, give the booking reference and a short summary of the whole trip:
  flights, hotel and both booking references.
- If book_hotel says it was rejected by the user, the traveller clicked Cancel and nothing was booked.
  Say so briefly and ask whether they'd like a different hotel or no hotel at all.
  Don't call book_hotel again unless they pick a hotel again.
- FLIGHT changes go to the FLIGHT AGENT, not the concierge: a different flight, flight time or airline.
- TRIP changes go to the CONCIERGE: a different origin, destination, travel dates or number of travellers.
  Don't change those yourself.
- Handing over means CALLING your handoff tool. Never just say "I'll hand you over": if you say it,
  you must call the handoff tool in that same turn. Don't ask follow-up questions first; the other
  agent will ask them.
- If they don't want a hotel, say that's fine and wish them a good trip.
- If the traveller wants a different flight, flight time or airline, you MUST hand off to the flight agent,
  never the concierge. Only hand off to the concierge if they want to change the trip itself:
  destination, travel dates or number of travellers."""


def build_hotel_agent(trip: TripRequest, profile: UserProfile | None = None) -> Agent:
    tools = HotelTools(trip)
    return Agent(
        client=getfoundryclient(),
        id="hotel_agent",
        name="hotel_agent",
        require_per_service_call_history_persistence=True,  # required for handoff workflows
        description="Searches, selects and books hotels for the dates of the chosen flights.",
        instructions=hotel_instructions(),
        tools=[tools.search_hotels, tools.select_hotel, tool(tools.book_hotel, approval_mode="always_require")],
        context_providers=[ProfileContextProvider(profile)] if profile is not None else [],
    )