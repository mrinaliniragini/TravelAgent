from datetime import date
from typing import Optional
from pydantic import BaseModel

REQUIRED_FIELDS = ["origin", "destination", "departure_date", "adults", "preferred_airline"]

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