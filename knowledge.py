"""RAG for the hotel agent: chunk documents, embed them, store them in Azure AI Search, and search them.

Flow:  knowledge/*.md --chunk--> sections --embed--> vectors --upload--> Azure AI Search index
Query: question --embed--> vector --hybrid search (keywords + vector)--> top chunks --> the agent
"""
import os
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from azure.search.documents.indexes.aio import SearchIndexClient

from agent_framework.foundry import FoundryEmbeddingClient
from azure.identity.aio import AzureCliCredential
from azure.search.documents.aio import SearchClient
from azure.search.documents.indexes.aio import SearchIndexClient
from azure.search.documents.indexes.models import (
    HnswAlgorithmConfiguration,
    SearchField,
    SearchFieldDataType,
    SearchIndex,
    VectorSearch,
    VectorSearchProfile,
)
from azure.search.documents.models import VectorizedQuery

from azure.core.credentials import AzureKeyCredential
from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

KNOWLEDGE_DIR = Path(__file__).parent / "knowledge"
INDEX_NAME = os.environ.get("AZURE_SEARCH_INDEX_NAME", "travel-knowledge")

@dataclass
class Chunk:
    id: str
    city: str
    title: str
    section: str
    content: str
    source: str

# ---------- 1. Chunking: split each document into small, self-contained pieces ----------

def read_document(path: Path) -> tuple[dict, str]:
    """Split a markdown file into its header (city, title) and body"""
    text = path.read_text(encoding="utf-8")
    meta = {}
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
    if match: 
        for line in match.group(1).splitlines():
            if ":" in line:
                key, value = line.split(":", 1)
                meta[key.strip().lower()] = value.strip()
        text = text[match.end():]
    return meta, text

def chunk_document(path: Path) -> list[Chunk]:
     """One chunk per '## ' section. Each chunk repeats the document title and section name,
    so it still makes sense when it's read on its own."""
     meta, body = read_document(path)
     city = meta.get("city", "all").strip().lower()
     title = meta.get("title", path.stem)
     chunks = []
     for part in re.split(r"^## ", body, flags=re.M)[1:]:
         section, _, text = part.partition("\n")
         text = " ".join(text.split())
         if not text:
                continue
         chunk_id = re.sub(r"[^a-z0-9]+", "-", f"{path.stem}-{section}".lower()).strip("-")
         chunks.append(Chunk(id=chunk_id, city=city, title=title, section=section.strip(),
                             content=f"{title} - {section.strip()}: {text}", source=path.name))
     return chunks

def load_chunks() -> list[Chunk]:
     return [c for path in sorted(KNOWLEDGE_DIR.glob("*.md")) for c in chunk_document(path)]


# ---------- 2. Embeddings: turn text into vectors that capture its meaning ----------

def get_embedding_client() -> FoundryEmbeddingClient:
     """Get a FoundryEmbeddingClient that uses the Azure OpenAI embedding model"""
     return FoundryEmbeddingClient(
          project_endpoint = os.environ["AZURE_PROJECT_ENDPOINT"],
          model = os.environ["AZURE_EMBEDDING_DEPLOYMENT_NAME"],
          credential = AzureCliCredential(process_timeout=30),
     )

async def embed(texts: list[str], client=None) -> list[list[float]]:
    client = client or get_embedding_client()
    result = await client.get_embeddings(texts)
    return [list(e.vector) for e in result]

# ---------- 3. The search index: where chunks and their vectors are stored ----------

def build_index(dimensions: int) -> SearchIndex:
    """Create a new Azure AI Search index for the chunks and their vectors"""
    return SearchIndex(
        name=INDEX_NAME,
        fields = [
            SearchField(name="id", type=SearchFieldDataType.String, key=True),
            SearchField(name="city", type=SearchFieldDataType.String, filterable=True, facetable=True),
            SearchField(name="title", type=SearchFieldDataType.String, searchable=True),
            SearchField(name="section", type=SearchFieldDataType.String, searchable=True),
            SearchField(name="content", type=SearchFieldDataType.String, searchable=True),
            SearchField(name="source", type=SearchFieldDataType.String, filterable=True),
            SearchField(
                name="content_vector", type = SearchFieldDataType.Collection(SearchFieldDataType.Single),
                searchable=True, vector_search_dimensions=dimensions,
                vector_search_profile_name = "vector-profile"),         
        ],
    vector_search=VectorSearch(
            algorithms=[HnswAlgorithmConfiguration(name="hnsw")],
            profiles=[VectorSearchProfile(name="vector-profile", algorithm_configuration_name="hnsw")],
        ),
    )

def get_search_credential():
    """API key if AZURE_SEARCH_API_KEY is set, otherwise your az login (needs Search RBAC roles)."""
    key = os.environ.get("AZURE_SEARCH_API_KEY")
    return AzureKeyCredential(key) if key else AzureCliCredential(process_timeout=30)

def get_search_client() -> SearchClient:
    return SearchClient(
        endpoint=os.environ["AZURE_SEARCH_ENDPOINT"],
        index_name=INDEX_NAME,
        credential=get_search_credential()
    )

#  ---------- 4. Retrieval: find the chunks that best answer a question ----------
def city_filter(city: str | None) -> str:
    """Always include general policies (city 'all'); add the city's own guide when one is given."""
    if not city:
        return "city eq 'all'"
    safe = city.strip().lower().replace("'", "''")
    return f"city eq 'all' or city eq '{safe}'"

async def search_knowledge(question: str, city: str | None = None, top: int = 4,
                           search_client = None, embedding_client = None) -> list[dict]:
    """Hybrid search: keyword match on the text plus vector (meaning) match, combined by Azure AI Search."""
    vector = (await embed([question], embedding_client))[0]
    client = search_client or get_search_client()
    async with client:
        results = await client.search(
            search_text=question,
            vector_queries = [VectorizedQuery(vector=vector, k_nearest_neighbors=top, fields="content_vector")],
            filter=city_filter(city),
            select=["title", "section","content", "source", "city"],
            top=top,
        )
        return [{"title": r["title"], "section": r["section"], "content": r["content"],
                 "source": r["source"], "score": round(r["@search.score"], 4)} async for r in results]

async def ingest() -> None:
    chunks = load_chunks()
    vectors = await embed([c.content for c in chunks])
    index = build_index(dimensions=len(vectors[0]))

    async with SearchIndexClient(endpoint=os.environ["AZURE_SEARCH_ENDPOINT"],
                                 credential=get_search_credential()) as index_client:
        await index_client.create_or_update_index(index)
        print(f"Created index {INDEX_NAME} with {len(vectors[0])}-dimensional vectors")
    docs = [{**asdict(c), "content_vector": v} for c, v in zip(chunks, vectors)]
    async with get_search_client() as client:
        await client.upload_documents(docs)   # upsert, so it's safe to re-run
    print(f"Indexed {len(docs)} chunks into '{INDEX_NAME}'") 


if __name__ == "__main__":
    import asyncio
    import sys

    if len(sys.argv) > 1 and sys.argv[1] == "search":
        # python knowledge.py search "late checkout policy" [city]
        q = sys.argv[2]
        c = sys.argv[3] if len(sys.argv) > 3 else None
        for hit in asyncio.run(search_knowledge(q, c)):
            print(f"[{hit['score']}] {hit['source']} / {hit['section']}\n    {hit['content'][:200]}\n")
    else:
        asyncio.run(ingest())