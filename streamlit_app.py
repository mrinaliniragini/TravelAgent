import asyncio

import streamlit as st
from dotenv import load_dotenv

load_dotenv()  # load .env before importing the agents

from models import TripRequest  # noqa: E402
from profile_store import ProfileStore, clean_user_id  # noqa: E402
from workflow import TravelChat  # noqa: E402

GREETING = "Hi! I'm your travel concierge. Where would you like to go, and where are you flying from?"
AGENT_LABELS = {"concierge": "🛎️ Concierge", "flight_agent": "✈️ Flight specialist", "hotel_agent": "🏨 Hotel specialist"}

st.set_page_config(page_title="Travel agent", page_icon="✈️")
st.title("✈️ Travel agent")

@st.cache_resource
def get_profile_store() -> ProfileStore:
    return ProfileStore()  # one connection to Table Storage, shared by all browser sessions


def init_state(user_id: str):
    # One event loop per browser session: the async clients must stay on the same loop across turns.
    st.session_state.loop = asyncio.new_event_loop()
    st.session_state.user_id = user_id
    store = get_profile_store()
    st.session_state.profile = store.get(user_id)
    st.session_state.trip = TripRequest()
    st.session_state.chat = TravelChat(st.session_state.trip, st.session_state.profile, store)
    name = st.session_state.profile.display_name
    greeting = GREETING if not name else f"Welcome back, {name}! Where would you like to go this time?"
    st.session_state.messages = [{"role": "assistant", "agent": "concierge", "content": greeting}]


# Until Phase 5 adds proper sign-in, the traveller types an email or user ID to load their profile.
with st.sidebar:
    entered_id = clean_user_id(st.text_input("Your email or user ID", value=st.session_state.get("user_id", "")))
if not entered_id:
    st.info("Enter your email or user ID in the sidebar to start.")
    st.stop()
if st.session_state.get("user_id") != entered_id:
    init_state(entered_id)


def ask_workflow(prompt: str) -> list[tuple[str, str]]:
    return st.session_state.loop.run_until_complete(st.session_state.chat.send(prompt))


def answer_approval(approved: bool) -> None:
    """The traveller clicked Confirm or Cancel: send it to the waiting agent and show its reply."""
    st.session_state.messages.append({"role": "user", "content": "✅ Confirmed booking" if approved else "✖️ Cancelled booking"})
    with st.spinner("Booking..." if approved else "Cancelling..."):
        try:
            replies = st.session_state.loop.run_until_complete(st.session_state.chat.answer_approval(approved))
        except Exception as e:  # show the full error while developing
            st.exception(e)
            replies = [("hotel_agent", f"Sorry, something went wrong: `{e}`")]
    for agent, text in replies:
        st.session_state.messages.append({"role": "assistant", "agent": agent, "content": text})


def show_flight(label, flight):
    st.markdown(f"**{label}:** {flight.airline} {flight.flight_number}  \n"
                f"{flight.departure:%a %d %b %H:%M} → {flight.arrival:%H:%M} · "
                f"{'non-stop' if flight.stops == 0 else f'{flight.stops} stop'} · ${flight.price_per_person:,.0f} pp")


def show_hotel(hotel):
    extras = " · ".join(x for x, on in [("breakfast", hotel.breakfast_included),
                                        ("free cancellation", hotel.free_cancellation)] if on)
    st.markdown(f"**{hotel.name}** {'★' * hotel.stars}  \n{hotel.area} · {hotel.room_type} · {hotel.guest_rating}/10  \n"
                f"{hotel.check_in:%a %d %b} → {hotel.check_out:%a %d %b} · {hotel.nights} nights · "
                f"{hotel.rooms} room{'s' if hotel.rooms > 1 else ''}" + (f"  \n{extras}" if extras else ""))


with st.sidebar:
    trip: TripRequest = st.session_state.trip
    st.caption(f"Talking to: {AGENT_LABELS.get(st.session_state.chat.current_agent, st.session_state.chat.current_agent)}")

    st.subheader("Your profile")
    profile = st.session_state.profile
    if profile.is_empty():
        st.caption("Nothing saved yet. Tell the concierge your preferences, e.g. \"I always fly Qantas\".")
    else:
        st.json(profile.model_dump(exclude={"user_id"}, exclude_none=True))

    st.subheader("Trip request")
    st.json(trip.model_dump(mode="json", exclude={"outbound_flight", "return_flight", "flight_booking_ref",
                                                  "hotel", "hotel_booking_ref"}))
    missing = trip.missing_fields()
    if trip.confirmed:
        st.success("Trip confirmed")
    elif missing:
        st.warning("Missing: " + ", ".join(missing))
    else:
        st.info("Complete, awaiting confirmation")

    st.subheader("Flights")
    if trip.outbound_flight:
        show_flight("Outbound", trip.outbound_flight)
    if trip.return_flight:
        show_flight("Return", trip.return_flight)
    if trip.outbound_flight:
        st.markdown(f"**Total for {trip.passengers()}:** ${trip.flights_total():,.0f} AUD")
    else:
        st.caption("No flights selected yet")
    if trip.flight_booking_ref:
        st.success(f"Booked: {trip.flight_booking_ref}")

    st.subheader("Hotel")
    if trip.hotel:
        show_hotel(trip.hotel)
        st.markdown(f"**Total:** ${trip.hotel_total():,.0f} AUD")
    else:
        st.caption("No hotel selected yet")
    if trip.hotel_booking_ref:
        st.success(f"Booked: {trip.hotel_booking_ref}")

    if trip.flight_booking_ref or trip.hotel_booking_ref:
        st.markdown(f"### Trip total: ${trip.flights_total() + trip.hotel_total():,.0f} AUD")

    if st.button("Start over"):
        init_state(st.session_state.user_id)  # new trip, same traveller (profile is kept)
        st.rerun()

for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        if msg["role"] == "assistant":
            st.caption(AGENT_LABELS.get(msg["agent"], msg["agent"]))
        st.markdown(msg["content"])

# While a booking waits for approval, show Confirm / Cancel instead of the chat box.
chat: TravelChat = st.session_state.chat
if chat.waiting_for_approval == "book_hotel":
    with st.container(border=True):
        st.markdown("#### 🏨 Please confirm your hotel booking")
        if trip.hotel:
            show_hotel(trip.hotel)
            st.markdown(f"**Total: ${trip.hotel_total():,.0f} AUD**")
        confirm, cancel = st.columns(2)
        if confirm.button("✅ Confirm booking", type="primary", use_container_width=True):
            answer_approval(True)
            st.rerun()
        if cancel.button("✖️ Cancel", use_container_width=True):
            answer_approval(False)
            st.rerun()

elif prompt := st.chat_input("Type your message"):
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)
    with st.spinner("Thinking..."):
        try:
            replies = ask_workflow(prompt)
        except Exception as e:  # show the full error while developing
            st.exception(e)
            replies = [("concierge", f"Sorry, something went wrong: `{e}`")]
    for agent, text in replies:
        st.session_state.messages.append({"role": "assistant", "agent": agent, "content": text})
    st.rerun()  # redraw the chat and refresh the sidebar