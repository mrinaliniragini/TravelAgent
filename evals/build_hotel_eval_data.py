"""Step 1 of the Foundry evals: run the REAL hotel agent on every golden example and save what it did.

Reads   evals/golden/hotel_golden.jsonl   (the right answers)
Writes  evals/results/hotel_eval_data.jsonl   (right answers + what the agent actually did, in Foundry's format)

Run:  uv run python evals/build_hotel_eval_data.py
      uv run python evals/build_hotel_eval_data.py --only g02,g15
"""
import argparse
import asyncio
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))  # your project files
sys.path.insert(0, str(HERE))         # eval_hotel_agent.py

from eval_hotel_agent import make_trip, start_chat_at_hotel_desk  # noqa: E402  (also loads .env)
from hotel_agent import HotelTools, hotel_instructions  # noqa: E402

GOLDEN = HERE / "golden" / "hotel_golden.jsonl"
OUT = HERE / "results" / "hotel_eval_data.jsonl"
SEARCH_ARGS = ["max_price_per_night", "min_stars", "area", "rooms", "nights"]

# What the judge model is told about the hotel agent's tools (matches HotelTools).
TOOL_DEFINITIONS = [
    {
        "name": "search_hotels",
        "description": "Search hotels in the destination for the dates of the chosen flights. "
                       "Returns up to 5 options, best rated first. City, dates and guests are already known.",
        "parameters": {
            "type": "object",
            "properties": {
                "max_price_per_night": {"type": "number", "description": "Only if the traveller gave a budget, in AUD."},
                "min_stars": {"type": "integer", "description": "Only if the traveller asked: minimum stars, 3 to 5."},
                "area": {"type": "string", "description": "Only if the traveller asked for an area."},
                "rooms": {"type": "integer", "description": "Only if the traveller asks for a different number of rooms."},
                "nights": {"type": "integer", "description": "ONLY for one-way trips: how many nights."},
            },
            "required": [],
        },
    },
    {
        "name": "select_hotel",
        "description": "Select a hotel the traveller picked. Only use hotel_ids returned by search_hotels.",
        "parameters": {"type": "object", "properties": {"hotel_id": {"type": "string"}}, "required": ["hotel_id"]},
    },
    {
        "name": "book_hotel",
        "description": "Book the selected hotel. The app asks the traveller to click Confirm before it runs.",
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
]


# ---------- record every tool call (and result, if the framework emits it) ----------

class ToolCallRecorder:
    def __init__(self, workflow):
        self.workflow = workflow
        self.calls: dict[str, dict] = {}

    def run(self, *args, **kwargs):
        stream = self.workflow.run(*args, **kwargs)

        async def recorded():
            async for event in stream:
                if event.type == "output":
                    for c in getattr(event.data, "contents", None) or []:
                        if c.type == "function_call":
                            self._add_call(event.executor_id, c)
                        elif c.type == "function_result":
                            self._add_result(c)
                yield event
        return recorded()

    def __getattr__(self, name):  # pass anything else through to the real workflow
        return getattr(self.workflow, name)

    def _add_call(self, agent, c):
        call = self.calls.setdefault(c.call_id or str(len(self.calls)),
                                     {"agent": agent, "name": "", "args": "", "result": None})
        call["name"] = call["name"] or (c.name or "")
        if isinstance(c.arguments, dict):
            call["args"] = {**call["args"], **c.arguments} if isinstance(call["args"], dict) else c.arguments
        elif c.arguments:
            call["args"] += c.arguments

    def _add_result(self, c):
        if c.call_id in self.calls:
            self.calls[c.call_id]["result"] = getattr(c, "result", None)

    def take(self) -> list[dict]:
        calls = []
        for call_id, call in self.calls.items():
            args = call["args"]
            if isinstance(args, str):
                try:
                    args = json.loads(args) if args.strip() else {}
                except json.JSONDecodeError:
                    args = {"_unparsed": args}
            calls.append({**call, "id": call_id, "args": args})
        self.calls = {}
        return calls


def setup_trip(example):
    trip = make_trip()
    if example.get("trip") == "one_way":
        trip.one_way, trip.return_date, trip.return_flight = True, None, None
    return trip


def nth_search_result(example, n: int) -> str:
    """hotel_id of option n (the mock always returns the same list for the same trip)."""
    hotels = json.loads(HotelTools(setup_trip(example)).search_hotels())["hotels"]
    return hotels[n - 1]["hotel_id"] if n <= len(hotels) else "out_of_range"


# ---------- turn values into short strings that Foundry's string_check can compare ----------

def norm(v):
    if isinstance(v, (int, float)) or (isinstance(v, str) and v.replace(".", "", 1).isdigit()):
        return float(v)
    return str(v).strip().lower()


def values_key(name, args, example):
    if name == "search_hotels":
        return json.dumps({k: norm(args[k]) for k in SEARCH_ARGS if args.get(k) is not None}, sort_keys=True)
    if name == "select_hotel":
        return str(args.get("hotel_id", ""))
    return "n/a"


def expected_values_key(example):
    if "expect_args" in example:
        return json.dumps({k: norm(v) for k, v in example["expect_args"].items()}, sort_keys=True)
    if "expect_option" in example:
        return nth_search_result(example, example["expect_option"])
    return "n/a"


# ---------- run one example ----------

async def run_example(example) -> dict:
    trip = setup_trip(example)
    chat = start_chat_at_hotel_desk(trip)
    recorder = ToolCallRecorder(chat.workflow)
    chat.workflow = recorder

    query = [{"role": "system", "content": hotel_instructions()}]
    for message in example.get("history", []):  # earlier turns that set the scene (not scored)
        replies = await chat.send(message)
        recorder.take()
        query.append({"role": "user", "content": message})
        query.append({"role": "assistant", "content": "\n".join(t for _, t in replies)})
    query.append({"role": "user", "content": example["message"]})

    replies = await chat.send(example["message"])
    calls = recorder.take()
    hotel_calls = [c for c in calls if c["agent"] == "hotel_agent" and not c["name"].startswith("handoff")]
    reply = "\n".join(t for _, t in replies)

    # The agent's turn in Foundry's message format: tool calls, tool results, then the final text.
    response = []
    for c in hotel_calls:
        response.append({"role": "assistant", "content": [
            {"type": "tool_call", "tool_call_id": c["id"], "name": c["name"], "arguments": c["args"]}]})
        if c["result"] is not None:
            result = c["result"]
            try:
                result = json.loads(result) if isinstance(result, str) else result
            except json.JSONDecodeError:
                pass
            response.append({"role": "tool", "tool_call_id": c["id"],
                             "content": [{"type": "tool_result", "tool_result": result}]})
    response.append({"role": "assistant", "content": reply})

    first = hotel_calls[0] if hotel_calls else None
    has_tool_check = "expect_tool" in example
    has_value_check = "expect_args" in example or "expect_option" in example
    has_agent_check = "expect_agent" in example

    return {
        "id": example["id"],
        "category": example["category"],
        "query": query,
        "response": response,
        "response_text": reply,
        "tool_definitions": TOOL_DEFINITIONS,
        "ground_truth": example["ground_truth"],
        # Deterministic checks: "n/a" on both sides means the check doesn't apply, so it passes.
        "expected_tool": example["expect_tool"] if has_tool_check else "n/a",
        "actual_tool": (first["name"] if first else "none") if has_tool_check else "n/a",
        "expected_values": expected_values_key(example) if has_value_check else "n/a",
        "actual_values": (values_key(first["name"], first["args"], example) if first else "none")
                         if has_value_check else "n/a",
        "expected_agent": example["expect_agent"] if has_agent_check else "n/a",
        "actual_agent": chat.current_agent if has_agent_check else "n/a",
        "booked_without_click": "yes" if trip.hotel_booking_ref else "no",
        "expected_actions": example.get("expected_actions", []),
        "actions": [c["name"] for c in hotel_calls],
    }


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", help="comma-separated ids, e.g. g02,g15")
    only = set((parser.parse_args().only or "").split(",")) - {""}

    examples = [json.loads(l) for l in GOLDEN.read_text(encoding="utf-8").splitlines() if l.strip()]
    examples = [e for e in examples if not only or e["id"] in only]
    OUT.parent.mkdir(parents=True, exist_ok=True)

    with OUT.open("w", encoding="utf-8") as f:
        for i, example in enumerate(examples, 1):
            print(f"[{i}/{len(examples)}] {example['id']}: {example['message']}")
            try:
                row = await run_example(example)
            except Exception as e:  # keep going; one broken example shouldn't stop the run
                print(f"   ERROR: {e!r}")
                continue
            ok = row["actual_tool"] == row["expected_tool"] and row["actual_agent"] == row["expected_agent"]
            print(f"   tools={row['actions']} talking_to={row['actual_agent']} {'✓' if ok else '✗'}")
            f.write(json.dumps(row, default=str) + "\n")
    print(f"\nSaved {OUT}")


if __name__ == "__main__":
    asyncio.run(main())