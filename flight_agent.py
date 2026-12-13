import json
import random
import string
from datetime import date
from typing import Annotated, Optional
from agent_framework import Agent, tool
from dotenv import load_dotenv
from pydantic import Field
from core import getfoundryclient
from models import FlightOption, TripRequest, UserProfile
from profile_memory import ProfileContextProvider
from mock_flights import NO_PREFERENCE, airline_matches, generate_flights


load_dotenv()


def _error(message: str) -> str:
    return json.dumps({"ok": False, "error": message})


class FlightTools:
    """Tools for the flight agent. Route, dates and passengers always come from the confirmed TripRequest."""

    def __init__(self, trip: TripRequest):
        self.trip = trip
        self._results: dict[str, FlightOption] = {}  # flights the agent has been shown

    def _leg(self, leg: str):
        trip = self.trip
        if (leg or "").strip().lower() == "return":
            if trip.one_way or not trip.return_date:
                return None
            return "return", trip.destination, trip.origin, trip.return_date
        return "outbound", trip.origin, trip.destination, trip.departure_date

    def search_flights(
        self,
        leg: Annotated[str, Field(description="'outbound' or 'return'")] = "outbound",
        airline: Annotated[Optional[str], Field(
            description="Leave empty to use the traveller's preferred airline. "
                        "Pass an airline name to search a different one, or 'any' for all airlines.")] = None,
    ) -> str:
        """Search flights for one leg of the confirmed trip. Returns up to 5 options, cheapest first."""
        trip = self.trip
        if not trip.confirmed:
            return _error("The trip is not confirmed yet. Hand the conversation back to the concierge.")
        leg_info = self._leg(leg)
        if leg_info is None:
            return _error("This is a one-way trip, so there is no return flight.")
        leg_name, origin, destination, travel_date = leg_info

        passengers = trip.passengers()
        available = [f for f in generate_flights(origin, destination, travel_date) if f["seats_left"] >= passengers]
        preference = airline or trip.preferred_airline or "any"
        if preference.strip().lower() in NO_PREFERENCE:
            matches = available
        else:
            matches = [f for f in available if airline_matches(preference, f)]

        result = {"ok": True, "leg": leg_name, "route": f"{origin} -> {destination}",
                  "date": travel_date.isoformat(), "passengers": passengers, "airline_filter": preference}
        if not matches:
            result.update(flights=[], no_flights_for_airline=True,
                          airlines_with_seats=sorted({f["airline"] for f in available}))
            return json.dumps(result)

        options = sorted(matches, key=lambda f: f["price_per_person"])[:5]
        for f in options:
            f["total_price"] = f["price_per_person"] * passengers
            self._results[f["flight_id"]] = FlightOption(**{k: f[k] for k in FlightOption.model_fields})
        result["flights"] = options
        return json.dumps(result)

    def select_flight(
        self,
        leg: Annotated[str, Field(description="'outbound' or 'return'")],
        flight_id: Annotated[str, Field(description="The flight_id from search_flights results")],
    ) -> str:
        """Save the flight the traveller chose for one leg. Only use flight_ids returned by search_flights."""
        option = self._results.get((flight_id or "").strip())
        if option is None:
            return _error(f"Unknown flight_id '{flight_id}'. Select only flights returned by search_flights.")
        leg_info = self._leg(leg)
        if leg_info is None:
            return _error("This is a one-way trip, so there is no return flight.")
        leg_name, origin, _, _ = leg_info
        if option.origin.strip().lower() != origin.strip().lower():
            return _error(f"Flight {option.flight_number} does not depart from {origin}, so it isn't the {leg_name} leg.")

        if leg_name == "outbound":
            self.trip.outbound_flight = option
        else:
            self.trip.return_flight = option
        self.trip.flight_booking_ref = None

        # Phase 3: a hotel chosen for other flight dates no longer fits
        hotel = self.trip.hotel
        hotel_cleared = False
        if hotel and (hotel.check_in != self.trip.hotel_check_in()
                      or (self.trip.return_flight and hotel.check_out != self.trip.hotel_check_out())):
            self.trip.clear_hotel()
            hotel_cleared = True

        still_needed = "return" if (not self.trip.one_way and self.trip.return_flight is None) else None
        return json.dumps({"ok": True, "selected": leg_name, "flight": option.model_dump(mode="json"),
                           "still_needed": still_needed, "total_so_far": self.trip.flights_total(),
                           "hotel_cleared_because_dates_changed": hotel_cleared})

    def book_flights(self) -> str:
        """Book the selected flights. Call ONLY after the traveller explicitly says yes to booking."""
        trip = self.trip
        if trip.flight_booking_ref:
            return json.dumps({"ok": True, "already_booked": True, "booking_ref": trip.flight_booking_ref})
        if trip.outbound_flight is None:
            return _error("No outbound flight selected yet.")
        if not trip.one_way and trip.return_flight is None:
            return _error("No return flight selected yet.")
        code = trip.outbound_flight.flight_number[:2]
        trip.flight_booking_ref = f"{code}-" + "".join(random.choices(string.ascii_uppercase + string.digits, k=6))
        return json.dumps({"ok": True, "booking_ref": trip.flight_booking_ref,
                           "total_price": trip.flights_total(), "currency": "AUD"})


def flight_instructions() -> str:
    return f"""You are the flight specialist for a friendly travel agency. Today's date is {date.today().isoformat()}.
The concierge has already collected and confirmed the trip. Never ask again for origin, destination,
dates, number of travellers or airline preference: the tools already know them.

How to work:
- When you receive the conversation, immediately call search_flights for the outbound leg. Don't ask first.
- Show at most 5 options as a short numbered list: airline and flight number, departure and arrival times,
  duration, stops, and the TOTAL price for all travellers. Add one line on trade-offs (cheapest, fastest, best times).
- Only ever mention flights returned by search_flights. Never invent flights, times or prices.
- If search_flights says no_flights_for_airline, say so plainly, name the airlines that do have seats,
  and ask whether to show those. If they agree, search again with airline="any" or the airline they choose.
- When the traveller picks a flight, call select_flight with its flight_id. Then do the return leg the same way
  (skip this for one-way trips).
- When all legs are selected, summarise the flights and the total price, and ask if they'd like to book.
  Call book_flights ONLY after they clearly say yes. Then give them the booking reference.
- If the traveller wants to change the origin, destination, dates, number of travellers or airline preference,
  hand the conversation back to the concierge with your handoff tool. Don't change those yourself.
- After book_flights succeeds, give the booking reference and ask if they'd also like a hotel.
  If they say yes, tell them in one short sentence you're passing them to the hotel specialist and hand off
  to the hotel agent with your handoff tool in the same turn. If they say no, wish them a good trip.
- If the hotel agent hands the conversation to you, the traveller wants different flights. Search again,
  and once the new flights are booked, hand back to the hotel agent so the hotel can be checked.
- If select_flight says hotel_cleared_because_dates_changed, tell the traveller their hotel no longer matches
  the new dates and has been removed, and offer to find a new one after booking."""


def build_flight_agent(trip: TripRequest, profile: UserProfile | None = None) -> Agent:
    tools = FlightTools(trip)
    return Agent(
        client=getfoundryclient(),
        id="flight_agent",
        name="flight_agent",
        require_per_service_call_history_persistence=True,  # required for handoff workflows
        description="Searches, selects and books flights for the confirmed trip.",
        instructions=flight_instructions(),
        tools=[tools.search_flights, tools.select_flight, tools.book_flights],
        context_providers=[ProfileContextProvider(profile)] if profile is not None else [],
    )