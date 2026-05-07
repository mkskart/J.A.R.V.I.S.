from datetime import datetime, timezone
from typing import Optional

from langchain_chroma import Chroma
from langchain_openai import OpenAIEmbeddings
from langchain_text_splitters import RecursiveCharacterTextSplitter

PERSIST_DIR = "./memory"
COLLECTION = "jarvis_memory"

_embeddings: Optional[OpenAIEmbeddings] = None
_vectorstore: Optional[Chroma] = None
_splitter = RecursiveCharacterTextSplitter(chunk_size=500, chunk_overlap=50)


def _store() -> Chroma:
    global _embeddings, _vectorstore
    if _vectorstore is None:
        _embeddings = OpenAIEmbeddings(model="text-embedding-3-small")
        _vectorstore = Chroma(
            collection_name=COLLECTION,
            persist_directory=PERSIST_DIR,
            embedding_function=_embeddings,
        )
    return _vectorstore


def add_memory(text: str, metadata: Optional[dict] = None) -> None:
    metadata = metadata or {}
    docs = _splitter.create_documents([text], metadatas=[metadata])
    _store().add_documents(docs)


def retrieve_context(query: str, k: int = 4) -> str:
    docs = _store().similarity_search(query, k=k)
    if not docs:
        return ""
    return "\n\n".join(d.page_content for d in docs)


def remember_conversation(user_input: str, assistant_response: str) -> None:
    add_memory(
        f"User: {user_input}\nAssistant: {assistant_response}",
        metadata={
            "type": "conversation",
            "timestamp": datetime.now(timezone.utc).isoformat(),
        },
    )
