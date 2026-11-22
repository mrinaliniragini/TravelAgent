"""Gives agents the traveller's saved profile, and lets the concierge update it."""
import json
from typing import Annotated, Optional

from agent_framework import ContextProvider
from pydantic import Field

from models import UserProfile
from profile_store import ProfileStore


class ProfileContextProvider(ContextProvider):
    """Before every model call, adds the traveller's profile to the agent's instructions."""

    def __init__(self, profile: UserProfile):
        super().__init__(source_id="traveller_profile")
        self.profile = profile  # shared object: updates show up on the next model call

    async def before_run(self, *, agent, session, context, state) -> None:
        context.extend_instructions(self.source_id, self.profile.as_instructions())


class ProfileTools:
    def __init__(self, profile: UserProfile, store: ProfileStore):
        self.profile = profile
        self.store = store

    def remember_preference(
        self,
        display_name: Annotated[Optional[str], Field(description="What the traveller likes to be called")] = None,
        home_city: Annotated[Optional[str], Field(description="City or airport they usually fly from")] = None,
        preferred_airline: Annotated[Optional[str], Field(description="Airline they usually prefer, or 'any'")] = None,
        seat_preference: Annotated[Optional[str], Field(description="'aisle', 'window' or 'any'")] = None,
    ) -> str:
        """Save a lasting preference to the traveller's profile for future trips.
        Use only when the traveller says it's a general preference (e.g. 'I always fly Qantas'),
        not for a one-off choice for this trip."""
        updates = {"display_name": display_name, "home_city": home_city,
                   "preferred_airline": preferred_airline, "seat_preference": seat_preference}
        for key, value in updates.items():
            if value is not None and value.strip():
                setattr(self.profile, key, value.strip())
        self.store.save(self.profile)
        return json.dumps({"saved": True, "profile": self.profile.model_dump(exclude={"user_id"})})