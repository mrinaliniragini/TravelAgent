import json
from datetime import date
from typing import Annotated, Optional
import os
from agent_framework import Agent
from agent_framework.openai import OpenAIChatClient
from azure.identity.aio import AzureCliCredential
from pydantic import Field
from core import getfoundryclient
from dotenv import load_dotenv

from models import TripRequest, UserProfile
from profile_memory import ProfileContextProvider, ProfileTools
from profile_store import ProfileStore

load_dotenv()


class TripTools:
    """Tools that let the concierge write into one TripRequest object.

    The TripRequest is mutated in place, so the UI (Streamlit sidebar) always sees the latest state.
    """

    def __init__(self, trip: TripRequest):
        self.trip = trip

    def _status(self, errors: Optional[list[str]] = None) -> str:
       return json.dumps({
                   "saved": not errors,
                   "errors": errors or [],
                   "trip": self.trip.model_dump(mode="json"),
                   "missing_fields": self.trip.missing_fields(),
                   "confirmed": self.trip.confirmed,
               })

    def update_trip_request(
            self,
            origin: Annotated[Optional[str], Field(description="Departure city or airport, e.g. 'Sydney' or 'SYD'")] = None,
            destination: Annotated[Optional[str], Field(description="Arrival city or airport")] = None,
                    departure_date: Annotated[Optional[str], Field(description="Outbound date, format YYYY-MM-DD")] = None,
                    return_date: Annotated[Optional[str], Field(description="Return date, format YYYY-MM-DD")] = None,
                    one_way: Annotated[Optional[bool], Field(description="True if the traveller wants a one-way trip")] = None,
                    adults: Annotated[Optional[int], Field(description="Number of adults (12 and over)")] = None,
                    children: Annotated[Optional[int], Field(description="Number of children under 12")] = None,
                    preferred_airline: Annotated[Optional[str], Field(description="Preferred airline, or 'any' if no preference")] = None,
    ) -> str:
        """Save trip details the traveller has stated. Pass only fields the traveller actually provided.
                Returns the saved trip, any validation errors, and which fields are still missing."""
        errors: list[str] = []
        changes: dict = {}
        for name, value in {"origin": origin, "destination": destination,
                            "preferred_airline": preferred_airline}.items():
            if value is not None and value.strip():
                changes[name] = value.strip()

        for name, value in {"departure_date": departure_date, "return_date": return_date}.items():
            if value:
                try:
                   changes[name] = date.fromisoformat(value)
                except ValueError:
                    errors.append(f"{name} '{value}' is not a valid YYYY-MM-DD date")
        if one_way is not None:
                    changes["one_way"] = one_way
                    if one_way:
                        changes["return_date"] = None
        if adults is not None:
                    changes["adults"] = adults
        if children is not None:
                    changes["children"] = children
        
        candidate = self.trip.model_copy(update=changes)
        errors.extend(candidate.validation_errors())
        if errors:
            return self._status(errors)  # nothing saved; the agent should ask the traveller to fix it
        
        for key, value in changes.items():
                    setattr(self.trip, key, value)
        if changes:
                    self.trip.confirmed = False  # any change needs re-confirmation
        return self._status()
        
    def confirm_trip(self) -> str:
                """Mark the trip as confirmed. Call ONLY after the traveller explicitly agrees the summary is correct."""
                
                if not self.trip.is_complete():
                    return self._status([f"cannot confirm, missing: {self.trip.missing_fields()}"])
                self.trip.confirmed = True
                return self._status()

    
    def concierge_instructions() -> str:
     return f"""You are the concierge for a friendly travel agency. Today's date is {date.today().isoformat()}.

Your only job right now is to collect these trip details:
- origin and destination (city or airport)
- departure date, and return date unless the trip is one-way
- number of adults and children
- preferred airline, or "no preference"

Rules:
- Call update_trip_request as soon as the traveller gives ANY detail, even several in one message.
- Never invent or assume values. If unsure, ask.
- Convert relative dates ("next Friday", "mid December") to real dates using today's date, and state the
  actual date back to the traveller so they can correct it. Ask if a date is vague (e.g. "December").
- Ask for at most two missing details at a time, conversationally. Don't present a form.
- If the tool returns errors, nothing was saved. Explain the problem simply, ask for a fix, then call the
  tool again with all the details.
- When nothing is missing, summarise the whole trip in one short message and ask the traveller to confirm.
  Only after they clearly agree, call confirm_trip.
- After confirmation, tell them a flight specialist will find options next.
- Do not search for or quote flights, prices or hotels. Politely steer off-topic requests back to the trip."""
    
    client=getfoundryclient()


def build_concierge(trip: TripRequest):
          """Create a concierge agent bound to one TripRequest (one per user session)."""
          tools = TripTools(trip)
          
          return Agent(
            client=getfoundryclient(),
            name="concierge",
            require_per_service_call_history_persistence=True,
            description="Collects trip details from the traveller.",
            instructions="""You are the concierge for a friendly travel agency. Today's date is {date.today().isoformat()}.

Your only job right now is to collect these trip details:
- origin and destination (city or airport)
- departure date, and return date unless the trip is one-way
- number of adults and children
- preferred airline, or "no preference"

Rules:
- Call update_trip_request as soon as the traveller gives ANY detail, even several in one message.
- Never invent or assume values. If unsure, ask.
- Convert relative dates ("next Friday", "mid December") to real dates using today's date, and state the
  actual date back to the traveller so they can correct it. Ask if a date is vague (e.g. "December").
- Ask for at most two missing details at a time, conversationally. Don't present a form.
- If the tool returns errors, nothing was saved. Explain the problem simply, ask for a fix, then call the
  tool again with all the details.
- When nothing is missing, summarise the whole trip in one short message and ask the traveller to confirm.
  Only after they clearly agree, call confirm_trip.
- After confirmation, tell them a flight specialist will find options next.
- Do not search for or quote flights, prices or hotels. Politely steer off-topic requests back to the trip.""",
            tools=[tools.update_trip_request, tools.confirm_trip],
          ) 