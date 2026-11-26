"""Mock hotel search: believable, repeatable fake hotels for any city.

The same city always has the same hotels; prices and availability change with the dates.
No real hotel is contacted.
"""
import hashlib
import random
from datetime import date

NAME_START = ["Grand", "Harbour", "Park", "City", "Royal", "Garden", "Central", "Riverside", "Skyline", "Old Town"]
NAME_END = ["Hotel", "Suites", "Inn", "Residences", "Lodge", "Plaza"]
AREAS = ["City Centre", "Waterfront", "Old Town", "Business District", "Near the Airport", "Shopping District"]
ROOM_TYPES = {3: "Standard Queen", 4: "Deluxe King", 5: "Executive Suite"}


def _rng(*parts) -> random.Random:
    """A random generator that always gives the same numbers for the same inputs."""
    key = "|".join(str(p).strip().lower() for p in parts)
    return random.Random(int(hashlib.sha256(key.encode()).hexdigest()[:16], 16))


def generate_hotels(city: str, check_in: date, check_out: date, rooms: int) -> list[dict]:
    """Return 8 hotels in the city. Some may have no rooms left for these dates."""
    place = _rng(city)
    names = place.sample([f"{a} {b}" for a in NAME_START for b in NAME_END], k=8)
    nights = (check_out - check_in).days
    dates = _rng(city, check_in.isoformat(), check_out.isoformat())

    hotels = []
    for i, name in enumerate(names):
        stars = place.choice([3, 3, 4, 4, 4, 5])
        base = {3: 140, 4: 230, 5: 420}[stars] * place.uniform(0.8, 1.3)
        hotels.append({
            "hotel_id": f"H-{hashlib.sha256(city.strip().lower().encode()).hexdigest()[:4].upper()}-{i + 1}",
            "name": f"{name} {city.strip().title()}",
            "city": city.strip().title(),
            "area": place.choice(AREAS),
            "stars": stars,
            "guest_rating": round(place.uniform(6.8, 9.6), 1),
            "room_type": ROOM_TYPES[stars],
            "check_in": check_in.isoformat(),
            "check_out": check_out.isoformat(),
            "nights": nights,
            "rooms": rooms,
            "price_per_night": round(base * dates.uniform(0.85, 1.3)),
            "free_cancellation": place.random() < 0.6,
            "breakfast_included": place.random() < 0.4,
            "currency": "AUD",
            "rooms_left": dates.choice([0, 1, 2, 3, 5, 8, 8]),
        })
    return hotels