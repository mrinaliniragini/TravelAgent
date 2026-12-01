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
    """Sends one traveller message into the workflow and collects each agent's reply.

    The workflow pauses whenever an agent replies without handing off (a 'request_info' event).
    The next traveller message is sent as the answer to that pause.
    """

    def __init__(self, trip: TripRequest, profile: UserProfile | None = None, store: ProfileStore | None = None):
        self.trip = trip
        self.profile = profile
        self.workflow = build_travel_workflow(trip, profile, store)
        self.pending = []  # paused requests waiting for the traveller's next message
        self.current_agent = "concierge"

    async def send(self, text: str) -> list[tuple[str, str]]:
        if self.pending:
            responses = {r.request_id: HandoffAgentUserRequest.create_response(text) for r in self.pending}
            stream = self.workflow.run(responses=responses, stream=True)
        else:
            stream = self.workflow.run(text, stream=True)
        self.pending = []

        replies: dict[str, str] = {}  # agent name -> reply text, in the order they spoke
        async for event in stream:
            if event.type == "output":
                chunk = getattr(event.data, "text", "") or ""
                current = replies.get(event.executor_id, "")
                # Some model connections send the whole reply again at the end of the stream. Skip that copy.
                if chunk and chunk != current:
                    replies[event.executor_id] = current + chunk
            elif event.type == "request_info" and isinstance(event.data, HandoffAgentUserRequest):
                agent = event.source_executor_id or event.executor_id or "agent"
                self.pending.append(event)
                self.current_agent = agent
                if not replies.get(agent):
                    replies[agent] = event.data.agent_response.text
        return [(agent, text) for agent, text in replies.items() if text.strip()]