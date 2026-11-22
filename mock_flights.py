"""Mock flight search: believable, repeatable fake flights for any route and date.

The same route always gets the same airlines and flight times; prices, departure times
and seats change with the date. No real airline is contacted.
"""
import hashlib
import random
from datetime import date, datetime, time, timedelta

# (code, name, price factor)
AIRLINES = [
    ("QF", "Qantas", 1.15),
    ("VA", "Virgin Australia", 1.0),
    ("JQ", "Jetstar", 0.7),
    ("NZ", "Air New Zealand", 1.05),
    ("SQ", "Singapore Airlines", 1.25),
    ("EK", "Emirates", 1.2),
    ("CX", "Cathay Pacific", 1.15),
    ("JL", "Japan Airlines", 1.2),
    ("UA", "United Airlines", 1.1),
]

NO_PREFERENCE = {"", "any", "any airline", "no preference", "none", "no", "anything"}


def _rng(*parts) -> random.Random:
    """A random generator that always gives the same numbers for the same inputs."""
    key = "|".join(str(p).strip().lower() for p in parts)
    return random.Random(int(hashlib.sha256(key.encode()).hexdigest()[:16], 16))


def generate_flights(origin: str, destination: str, travel_date: date) -> list[dict]:
    route = _rng(origin, destination)
    airlines = route.sample(AIRLINES, k=route.randint(4, 7))
    base_minutes = route.randrange(60, 841, 5)
    numbers = {code: route.randint(100, 989) for code, _, _ in airlines}

    day = _rng(origin, destination, travel_date.isoformat())
    flights = []
    for code, name, factor in airlines:
        for i in range(day.randint(1, 2)):
            stops = 0 if base_minutes < 180 else day.choice([0, 0, 1])
            minutes = base_minutes + (day.randrange(90, 241, 5) if stops else 0)
            depart = datetime.combine(travel_date, time(day.randint(6, 22), day.choice([0, 15, 30, 45])))
            price = (90 + base_minutes * 0.9) * factor * day.uniform(0.85, 1.25) * (0.85 if stops else 1)
            number = f"{code}{numbers[code] + i}"
            flights.append({
                "flight_id": f"{number}-{travel_date.isoformat()}",
                "airline": name,
                "airline_code": code,
                "flight_number": number,
                "origin": origin,
                "destination": destination,
                "departure": depart.isoformat(timespec="minutes"),
                "arrival": (depart + timedelta(minutes=minutes)).isoformat(timespec="minutes"),
                "duration_minutes": minutes,
                "stops": stops,
                "price_per_person": round(price),
                "currency": "AUD",
                "seats_left": day.choice([0, 2, 4, 6, 9, 9, 9]),
            })
    return sorted(flights, key=lambda f: f["departure"])


def airline_matches(preference: str, flight: dict) -> bool:
    p = preference.strip().lower()
    name = flight["airline"].lower()
    return p == flight["airline_code"].lower() or p in name or name in p
