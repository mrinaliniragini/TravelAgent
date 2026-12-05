"""The handoff workflow (concierge <-> flight agent <-> hotel agent) and a small helper to chat with it."""
from agent_framework.orchestrations import HandoffAgentUserRequest, HandoffBuilder

from concierge import build_concierge
from flight_agent import build_flight_agent
from hotel_agent import build_hotel_agent
from models import TripRequest, UserProfile
from profile_store import ProfileStore


def build_travel_workflow(trip: TripRequest, profile: UserProfile | None = None, store: ProfileStore | None = None):
    concierge = build_concierge(trip, profile, store)
    flight_agent = build_flight_agent(trip, profile)
    hotel_agent = build_hotel_agent(trip, profile)
    return (
        HandoffBuilder(name="travel_agent", participants=[concierge, flight_agent, hotel_agent])
        .with_start_agent(concierge)
        .add_handoff(concierge, [flight_agent])               # trip confirmed -> flights
        .add_handoff(flight_agent, [concierge, hotel_agent])  # trip details change -> concierge; flights booked -> hotels
        .add_handoff(hotel_agent, [flight_agent, concierge])  # different flights -> flights; trip details change -> concierge
        .build()
    )


class TravelChat:
    """Sends traveller messages (and booking approvals) into the workflow and collects each agent's reply.

    The workflow pauses in two ways:
    - an agent replied and is waiting for the traveller's next message (HandoffAgentUserRequest)
    - an agent wants to run a tool that needs the traveller's approval, e.g. book_hotel (an approval request)
    """

    def __init__(self, trip: TripRequest, profile: UserProfile | None = None, store: ProfileStore | None = None):
        self.trip = trip
        self.profile = profile
        self.workflow = build_travel_workflow(trip, profile, store)
        self.pending = []           # paused requests waiting for the traveller's next message
        self.approval_event = None  # a paused request waiting for Confirm / Cancel
        self.current_agent = "concierge"

    @property
    def waiting_for_approval(self) -> str | None:
        """The name of the tool waiting for approval (e.g. 'book_hotel'), or None."""
        return self.approval_event.data.function_call.name if self.approval_event else None

    async def send(self, text: str) -> list[tuple[str, str]]:
        """Send the traveller's chat message."""
        if self.approval_event:
            raise RuntimeError("A booking is waiting for Confirm or Cancel. Call answer_approval() first.")
        if self.pending:
            responses = {r.request_id: HandoffAgentUserRequest.create_response(text) for r in self.pending}
            return await self._collect(self.workflow.run(responses=responses, stream=True))
        return await self._collect(self.workflow.run(text, stream=True))

    async def answer_approval(self, approved: bool) -> list[tuple[str, str]]:
        """Send the traveller's Confirm (True) or Cancel (False) for the waiting booking."""
        event, self.approval_event = self.approval_event, None
        responses = {event.request_id: event.data.to_function_approval_response(approved)}
        return await self._collect(self.workflow.run(responses=responses, stream=True))

    async def _collect(self, stream) -> list[tuple[str, str]]:
        self.pending = []
        replies: dict[str, str] = {}  # agent name -> reply text, in the order they spoke
        async for event in stream:
            if event.type == "output":
                chunk = getattr(event.data, "text", "") or ""
                current = replies.get(event.executor_id, "")
                # Some model connections send the whole reply again at the end of the stream. Skip that copy.
                if chunk and chunk != current:
                    replies[event.executor_id] = current + chunk
            elif event.type == "request_info":
                agent = event.source_executor_id or event.executor_id or "agent"
                self.current_agent = agent
                if isinstance(event.data, HandoffAgentUserRequest):
                    self.pending.append(event)
                    if not replies.get(agent):
                        replies[agent] = event.data.agent_response.text
                elif getattr(event.data, "type", None) == "function_approval_request":
                    self.approval_event = event
        return [(agent, text) for agent, text in replies.items() if text.strip()]