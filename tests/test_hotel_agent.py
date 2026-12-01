"""Unit tests for the hotel agent's tools and the form's hotel helpers.

These test plain Python only: no AI model, no Azure, no internet. They run in about a second.
Run:  uv run pytest -v     (or: python -m pytest -v)
"""
import json
import re
from datetime import date, datetime, timedelta

import pytest

from hotel_agent import HotelTools
from mock_hotels import generate_hotels
from models import FlightOption, TripRequest

DEPART = date.today() + timedelta(days=60)  # always in the future, so the tests never go stale
RETURN = DEPART + timedelta(days=9)


# ---------- helpers that build test data ----------

def make_flight(origin, destination, depart: datetime, arrive: datetime, number="QF25") -> FlightOption:
    return FlightOption(
        flight_id=f"{number}-{depart.date().isoformat()}", airline="Qantas", flight_number=number,
        origin=origin, destination=destination, departure=depart, arrival=arrive,
        duration_minutes=int((arrive - depart).total_seconds() // 60), stops=0, price_per_person=800,
    )


@pytest.fixture
def trip() -> TripRequest:
    """A confirmed Sydney-Tokyo return trip for 3 adults. The outbound flight is overnight: it lands the next day."""
    return TripRequest(
        origin="Sydney", destination="Tokyo", departure_date=DEPART, return_date=RETURN,
        adults=3, preferred_airline="Qantas", confirmed=True,
        outbound_flight=make_flight("Sydney", "Tokyo", datetime.combine(DEPART, datetime.min.time()).replace(hour=21),
                                    datetime.combine(DEPART + timedelta(days=1), datetime.min.time()).replace(hour=5)),
        return_flight=make_flight("Tokyo", "Sydney", datetime.combine(RETURN, datetime.min.time()).replace(hour=10),
                                  datetime.combine(RETURN, datetime.min.time()).replace(hour=22), number="QF26"),
    )


@pytest.fixture
def tools(trip) -> HotelTools:
    return HotelTools(trip)


def run(tool_result: str) -> dict:
    """The tools return JSON text (that's what the AI reads). Turn it back into a dict for checking."""
    return json.loads(tool_result)


# ---------- models.py: the dates and numbers the hotel agent relies on ----------

def test_check_in_is_the_day_the_outbound_flight_lands(trip):
    assert trip.hotel_check_in() == DEPART + timedelta(days=1)  # overnight flight, so the next day


def test_check_out_is_the_day_the_return_flight_leaves(trip):
    assert trip.hotel_check_out() == RETURN


@pytest.mark.parametrize("adults, rooms", [(1, 1), (2, 1), (3, 2), (4, 2), (5, 3)])
def test_default_rooms_is_two_adults_per_room(adults, rooms):
    assert TripRequest(adults=adults).default_rooms() == rooms


def test_clear_flights_also_clears_the_hotel(tools, trip):
    tools.select_hotel(run(tools.search_hotels())["hotels"][0]["hotel_id"])
    tools.book_hotel()
    trip.clear_flights()
    assert trip.hotel is None and trip.hotel_booking_ref is None


# ---------- mock_hotels.py ----------

def test_mock_gives_the_same_hotels_for_the_same_search():
    first = generate_hotels("Tokyo", DEPART, RETURN, 1)
    second = generate_hotels("  tokyo ", DEPART, RETURN, 1)  # spacing and capitals shouldn't matter
    assert first == second


# ---------- search_hotels ----------

def test_search_refuses_an_unconfirmed_trip(tools, trip):
    trip.confirmed = False
    result = run(tools.search_hotels())
    assert result["ok"] is False and "concierge" in result["error"]


def test_search_refuses_when_flights_are_not_chosen(tools, trip):
    trip.return_flight = None
    result = run(tools.search_hotels())
    assert result["ok"] is False and "flight agent" in result["error"]


def test_search_uses_the_dates_and_rooms_from_the_form(tools, trip):
    result = run(tools.search_hotels())
    assert result["ok"] is True
    assert result["check_in"] == trip.hotel_check_in().isoformat()
    assert result["check_out"] == RETURN.isoformat()
    assert result["nights"] == 8
    assert result["rooms"] == 2  # 3 adults -> 2 rooms


def test_search_returns_at_most_5_best_rated_hotels_with_correct_totals(tools):
    hotels = run(tools.search_hotels())["hotels"]
    assert 1 <= len(hotels) <= 5
    ratings = [h["guest_rating"] for h in hotels]
    assert ratings == sorted(ratings, reverse=True)
    for h in hotels:
        assert h["total_price"] == h["price_per_night"] * h["nights"] * h["rooms"]
        assert h["rooms_left"] >= h["rooms"]  # never offer a sold-out hotel


def test_search_respects_budget_and_star_filters(tools):
    hotels = run(tools.search_hotels(max_price_per_night=400, min_stars=4))["hotels"]
    assert all(h["price_per_night"] <= 400 and h["stars"] >= 4 for h in hotels)


def test_search_reports_when_nothing_matches(tools):
    result = run(tools.search_hotels(max_price_per_night=10))
    assert result["ok"] is True
    assert result["hotels"] == [] and result["no_matching_hotels"] is True
    assert result["cheapest_price_per_night"] > 10  # so the agent can suggest a realistic budget


def test_one_way_trip_needs_a_number_of_nights(tools, trip):
    trip.one_way, trip.return_date, trip.return_flight = True, None, None
    assert run(tools.search_hotels())["ok"] is False
    result = run(tools.search_hotels(nights=3))
    assert result["check_out"] == (trip.hotel_check_in() + timedelta(days=3)).isoformat()


# ---------- select_hotel ----------

def test_select_rejects_a_hotel_that_was_never_shown(tools, trip):
    result = run(tools.select_hotel("H-MADE-UP-1"))
    assert result["ok"] is False and trip.hotel is None


def test_select_saves_a_hotel_from_the_search(tools, trip):
    chosen = run(tools.search_hotels())["hotels"][0]
    result = run(tools.select_hotel(chosen["hotel_id"]))
    assert result["ok"] is True
    assert trip.hotel.hotel_id == chosen["hotel_id"]
    assert result["total_price"] == chosen["total_price"]


def test_select_rejects_an_old_search_after_the_flight_changed(tools, trip):
    hotel_id = run(tools.search_hotels())["hotels"][0]["hotel_id"]
    later = DEPART + timedelta(days=2)
    trip.outbound_flight = make_flight("Sydney", "Tokyo", datetime.combine(later, datetime.min.time()).replace(hour=9),
                                       datetime.combine(later, datetime.min.time()).replace(hour=18), number="QF79")
    result = run(tools.select_hotel(hotel_id))
    assert result["ok"] is False and "search hotels again" in result["error"].lower()


# ---------- book_hotel ----------

def test_book_needs_a_selected_hotel(tools, trip):
    assert run(tools.book_hotel())["ok"] is False
    assert trip.hotel_booking_ref is None


def test_book_creates_a_reference_once(tools, trip):
    tools.select_hotel(run(tools.search_hotels())["hotels"][0]["hotel_id"])
    first = run(tools.book_hotel())
    assert re.fullmatch(r"HT-[A-Z0-9]{6}", first["booking_ref"])
    second = run(tools.book_hotel())  # e.g. the AI calls it twice by mistake
    assert second["already_booked"] is True and second["booking_ref"] == first["booking_ref"]