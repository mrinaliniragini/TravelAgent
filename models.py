from datetime import date, datetime
from typing import Optional
from pydantic import BaseModel
from math import ceil

REQUIRED_FIELDS = ["origin", "destination", "departure_date", "adults", "preferred_airline"]

class UserProfile(BaseModel):
    """Long-term memory about a traveller, saved in Azure Table Storage."""

    user_id: str
    display_name: Optional[str] = None
    home_city: Optional[str] = None
    preferred_airline: Optional[str] = None
    seat_preference: Optional[str] = None

    def is_empty(self) -> bool:
        return not any([self.display_name, self.home_city, self.preferred_airline, self.seat_preference])

    def as_instructions(self) -> str:
        """The profile as text the agents can read."""
        if self.is_empty():
            return "Traveller profile: this is a new traveller, nothing saved yet."
        lines = ["Traveller profile (saved from earlier trips; suggest these, but always confirm for this trip):"]
        for label, value in [("Name", self.display_name), ("Usually flies from", self.home_city),
                             ("Preferred airline", self.preferred_airline), ("Seat preference", self.seat_preference)]:
            if value:
                lines.append(f"- {label}: {value}")
        return "\n".join(lines)

class FlightOption(BaseModel):
    """One flight the traveller has chosen (copied from a search result)."""

    flight_id: str
    airline: str
    flight_number: str
    origin: str
    destination: str
    departure: datetime
    arrival: datetime
    duration_minutes: int
    stops: int
    price_per_person: float
    currency: str = "AUD"

class HotelOption(BaseModel):
    """One hotel the traveller has chosen (copied from a search result)."""

    hotel_id: str
    name: str
    city: str
    area: str
    stars: int
    guest_rating: float
    room_type: str
    check_in: date
    check_out: date
    nights: int
    rooms: int
    price_per_night: float  # per room
    free_cancellation: bool
    breakfast_included: bool
    currency: str = "AUD"

class TripRequest(BaseModel):
    """Everything the concierge must collect before handing off to the flight agent."""

    origin: Optional[str] = None
    destination: Optional[str] = None
    departure_date: Optional[date] = None
    return_date: Optional[date] = None
    one_way: bool = False
    adults: Optional[int] = None
    children: int = 0
    preferred_airline: Optional[str] = None # an airline name, or "any"
    confirmed: bool = False
    hotel: Optional[HotelOption] = None
    hotel_booking_ref: Optional[str] = None

    # Phase 2: filled in by the flight agent
    outbound_flight: Optional[FlightOption] = None
    return_flight: Optional[FlightOption] = None
    flight_booking_ref: Optional[str] = None

    def missing_fields(self) -> list[str]:
        missing = [f for f in REQUIRED_FIELDS if getattr(self, f) in (None, "")]
        if not self.one_way and self.return_date is None:
            missing.append("return_date (or one-way)")
        return missing

    def validation_errors(self) -> list[str]:
        errors = []
        today = date.today()
        if self.departure_date and self.departure_date < today:
            errors.append(f"departure date {self.departure_date} is in the past (today is {today})")
        if self.departure_date and self.return_date and self.return_date < self.departure_date:
            errors.append("return date is before departure date")
        if self.origin and self.destination and self.origin.strip().lower() == self.destination.strip().lower():
            errors.append("origin and destination are same")
        if self.adults is not None and not 1 <= self.adults <= 9:
            errors.append("adults must be between 1 and 9")
        if not 0 <= self.children <= 8:
            errors.append("children must be between 0 and 8")
        return errors
    
    def is_complete(self) -> bool:
        return not self.missing_fields() and not self.validation_errors()

    def passengers(self) -> int:
            return (self.adults or 0) + self.children
    
    def flights_total(self) -> float:
            legs = [f for f in (self.outbound_flight, self.return_flight) if f]
            return sum(f.price_per_person for f in legs) * self.passengers()
    
    def flights_chosen(self) -> bool:
        """True once every leg of the trip has a flight selected."""
        return self.outbound_flight is not None and (self.one_way or self.return_flight is not None)

    # --- Phase 3: hotel helpers -------------------------------------------------

    def hotel_check_in(self) -> Optional[date]:
        """Check in on the day the outbound flight LANDS (it may land the day after it leaves)."""
        return self.outbound_flight.arrival.date() if self.outbound_flight else None

    def hotel_check_out(self) -> Optional[date]:
        """Check out on the day the return flight LEAVES. None for one-way trips."""
        return self.return_flight.departure.date() if self.return_flight else None

    def default_rooms(self) -> int:
        return max(1, ceil((self.adults or 1) / 2))  # two adults per room; children share

    def hotel_total(self) -> float:
        h = self.hotel
        return h.price_per_night * h.nights * h.rooms if h else 0.0

    def clear_hotel(self) -> None:
        self.hotel = None
        self.hotel_booking_ref = None

    def clear_flights(self) -> None:
        """Called when trip details change. The hotel depends on the flights, so it goes too."""
        self.outbound_flight = None
        self.return_flight = None
        self.flight_booking_ref = None
        self.clear_hotel()  
    