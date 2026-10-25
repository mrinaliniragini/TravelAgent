import asyncio

import streamlit as st
from dotenv import load_dotenv

load_dotenv()

from concierge import build_concierge  # noqa: E402
from models import TripRequest  # noqa: E402

GREETING = "Hi! I'm your travel concierge. Where would you like to go, and where are you flying from?"

st.set_page_config(page_title="Travel agent", page_icon="✈️")
st.title("✈️ Travel agent")


def init_state():
    # One event loop per browser session: the async OpenAI client must stay on the same loop across turns.
    st.session_state.loop = asyncio.new_event_loop()
    st.session_state.trip = TripRequest()
    st.session_state.agent = build_concierge(st.session_state.trip)
    st.session_state.agent_session = st.session_state.agent.create_session()
    st.session_state.messages = [{"role": "assistant", "content": GREETING}]


if "trip" not in st.session_state:
    init_state()


def ask_agent(prompt: str) -> str:
    async def _run():
        
        response = await st.session_state.agent.run(prompt, session=st.session_state.agent_session)
        return response.text

    return st.session_state.loop.run_until_complete(_run())


# Sidebar: live view of the TripRequest, so you can verify the "done" criteria
with st.sidebar:
    st.subheader("Trip request")
    trip: TripRequest = st.session_state.trip
    st.json(trip.model_dump(mode="json"))
    missing = trip.missing_fields()
    if trip.confirmed:
        st.success("Confirmed — ready for the flight agent")
    elif missing:
        st.warning("Missing: " + ", ".join(missing))
    else:
        st.info("Complete — awaiting confirmation")
    if st.button("Start over"):
        st.session_state.clear()
        st.rerun()

for msg in st.session_state.messages:
    with st.chat_message(msg["role"]):
        st.markdown(msg["content"])

if prompt := st.chat_input("Type your message"):
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)
    with st.chat_message("assistant"):
        with st.spinner("Thinking..."):
            try:
                reply = ask_agent(prompt)
            except Exception as e:  # surface auth/config errors in the UI during development
                reply = f"Sorry, something went wrong: `{e}`"
        st.markdown(reply)
    st.session_state.messages.append({"role": "assistant", "content": reply})
    st.rerun()  # refresh the sidebar with the updated TripRequest
