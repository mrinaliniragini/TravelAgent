import asyncio
from pathlib import Path
from dotenv import load_dotenv
load_dotenv(Path(__file__).parent / ".env")
from concierge import build_concierge
from models import TripRequest
from dotenv import load_dotenv
import truststore
truststore.inject_into_ssl()

load_dotenv()

async def main():
    agent = build_concierge(TripRequest())
    print((await agent.run("Hi, I want to fly from Sydney to Tokyo")).text)

try:
    asyncio.run(main())
except Exception as e:
    err = e
    while err:
        print(f"{type(err).__name__}: {err}\n")
        err = err.__cause__ or err.__context__