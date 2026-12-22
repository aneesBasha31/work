"""MP2 · Mini-RAG — Starter Template
====================================

You'll build a complete RAG pipeline over the Sherlock Holmes corpus in this
file. Fill in every TODO. The reference solution is ~250 lines, but yours can
be shorter or longer — what matters is that it works end-to-end.

Pipeline you're building:
    corpus/*.txt  →  chunks  →  embeddings  →  Qdrant
                                                  ↓
                              question  →  retrieve  →  answer + citations

Run sequence (once you've filled in the TODOs):
    pip install -r requirements.txt
    source .env                 # exports your OpenAI + Qdrant credentials
    python mp2_rag.py ingest    # builds the collection (run once)
    python mp2_rag.py ask       # interactive Q&A loop
    python mp2_rag.py validate  # runs against data/predefined_questions.jsonl

Tip: get the CORE pipeline working FIRST (Steps 1-7 below), THEN come back to
polish and add your 3 questions. Don't try to perfect each step before moving
on — you'll learn more from a rough end-to-end loop than a polished half.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import uuid
from pathlib import Path
from typing import Any
from docling.chunking import HybridChunker
from docling.document_converter import DocumentConverter
from tempfile import TemporaryDirectory
from dotenv import find_dotenv, load_dotenv


from openai import OpenAI
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, PointStruct, VectorParams

# ─── Configuration ──────────────────────────────────────────────────────

CORPUS_DIR        = Path(__file__).parent / "corpus"
DATA_DIR          = Path(__file__).parent / "data"
COLLECTION_NAME   = "mp2_sherlock"
EMBEDDING_MODEL   = "text-embedding-3-small"
EMBEDDING_DIM     = 1536
CHAT_MODEL        = "gpt-4o-mini"
TARGET_CHUNK_SIZE = 500   # characters
CHUNK_OVERLAP     = 80    # characters
BATCH_SIZE = 32

openai = OpenAI()
qdrant = QdrantClient(
    url=os.environ["QDRANT_URL"],
    api_key=os.environ.get("QDRANT_API_KEY"),
)


# ─── Step 1: Load the corpus ────────────────────────────────────────────

def load_corpus(corpus_dir: Path) -> list[dict[str, Any]]:
    """Read each .txt file and return its filename, title, and full text."""
    docs = []

    for path in sorted(corpus_dir.glob("*.txt")):
        text = path.read_text(encoding="utf-8")
        title = next((line.strip() for line in text.splitlines() if line.strip()), "")

        docs.append({
            "source": path.name,
            "title": title,
            "text": text,
        })

    return docs

# ─── Step 2-0: To identify header ────────────────────────────────────────
def is_section_header(block: str, max_len: int = 80) -> bool:
    """Return True if a text block looks like a section header."""
    text = block.strip()
    
    # 1. Must not be empty or span multiple lines
    if not text or "\n" in text:
        return False
        
    # 2. Must be reasonably short
    if len(text) > max_len:
        return False
        
    # 3. Must not end with standard sentence punctuation
    if text[-1] in {".", "!", "?", ";", ":"}:
        return False
        
    # 4. Should start with an uppercase letter, digit, or markdown '#'
    if not (text[0].isupper() or text[0].isdigit() or text.startswith("#")):
        return False
        
    return True

# ─── Step 2: Chunk each document ────────────────────────────────────────

def chunk_document(doc: dict[str, Any]) -> list[dict[str, Any]]:
    """Split a document into smaller chunks.

    Each chunk should be a dict with: source, title, section, text.

    Approach (your choice):
      - Simple: fixed-size windows (split text into N-character chunks with overlap)
      - Smarter: split on paragraph boundaries (\\n\\n), then pack paragraphs
        into chunks up to TARGET_CHUNK_SIZE characters

    The reference solution uses the smarter approach, plus heuristic
    section-header detection (short lines without terminal punctuation).
    Either approach is acceptable.

    TODO:
      - Pick an approach
      - Implement it
      - Return list of chunk dicts
    """
    source = doc.get("source", "")
    title = doc.get("title", "")
    content = doc.get("text", "")
    
    paragraphs = [p.strip() for p in content.split("\n\n") if p.strip()]

    chunks: list[dict[str, Any]] = []
    current_section = "Introduction"  # Default section before any header appears
    current_paras: list[str] = []
    current_len = 0


    def flush_chunk() -> None:
        nonlocal current_paras, current_len
        if current_paras:
            chunks.append(
                {
                    "source": source,
                    "title": title,
                    "section": current_section,
                    "text": "\n\n".join(current_paras),
                }
            )
            current_paras = []
            current_len = 0

    for para in paragraphs:
        # Check if the paragraph acts as a section header
        if is_section_header(para):
            flush_chunk()
            current_section = para.lstrip("#").strip()
            continue

        # Calculate length if added to the current chunk (+2 for "\n\n" separator)
        added_len = len(para) + (2 if current_paras else 0)

        if current_paras and (current_len + added_len > TARGET_CHUNK_SIZE):
            flush_chunk()

        current_paras.append(para)
        current_len += len(para) + (2 if len(current_paras) > 1 else 0)

    # Flush any remaining paragraphs
    flush_chunk()

    return chunks


# ─── Step 3: Embed text ─────────────────────────────────────────────────

def embed_texts(texts: list[str]) -> list[list[float]]:
    """Batch-embed a list of texts using OpenAI's embedding model.

    Returns a list of 1536-dim float vectors (same order as inputs).

    TODO:
      - Call openai.embeddings.create with EMBEDDING_MODEL and the texts
      - Extract the embedding vectors from the response
    """
    """Generate OpenAI embeddings in batches."""
    vectors: List[List[float]] = []
    for i in range(0, len(texts), BATCH_SIZE):
        batch = texts[i : i + BATCH_SIZE]
        response = openai.embeddings.create(
            model=EMBEDDING_MODEL,
            input=batch,
        )
        # Preserve input ordering
        batch_vectors = [item.embedding for item in response.data]
        vectors.extend(batch_vectors)
    return vectors


# ─── Step 4: Set up the Qdrant collection ───────────────────────────────

def setup_collection() -> None:
    """Create (or recreate) the Qdrant collection.

    TODO:
      - Use qdrant.recreate_collection
      - VectorParams with EMBEDDING_DIM and Distance.COSINE
    """
    qdrant.create_collection(
        collection_name=COLLECTION_NAME,
        vectors_config=VectorParams(size=EMBEDDING_DIM, distance=Distance.COSINE),
    )

    
    # 3. Upsert points into the Qdrant collection
    qdrant.upsert(
        collection_name=COLLECTION_NAME,
        points=points,
    )


# ─── Step 5: Ingest chunks into Qdrant ──────────────────────────────────

def ingest_chunks(chunks: list[dict[str, Any]]) -> None:
    """Embed every chunk and upsert into Qdrant.

    TODO:
      - Call embed_texts on the chunk texts
      - Build PointStruct objects (id=uuid, vector, payload=chunk dict)
      - qdrant.upsert
    """
    if not chunks:
      return

    # 1. Extract text from each chunk and generate embeddings
    texts = [chunk["text"] for chunk in chunks]
    vectors = embed_texts(texts)

    # 2. Build PointStruct objects with a unique UUID, vector, and full chunk dict as payload
    points = [
        PointStruct(
            id=str(uuid.uuid4()),
            vector=vector,
            payload=chunk,
        )
        for chunk, vector in zip(chunks, vectors)
    ]

    # Delete any prior version — makes this cell re-runnable
    
    try:
        qdrant.delete_collection(COLLECTION_NAME)
        print(f"Deleted existing {COLLECTION_NAME} collection.")
    except Exception:
        pass  # didn't exist yet
    setup_collection()
        
        


# ─── Step 6: Retrieve ───────────────────────────────────────────────────

def retrieve(query: str, k: int = 3) -> list[dict[str, Any]]:
    """Retrieve top-k chunks for a query.

    TODO:
      - Embed the query
      - qdrant.search with the query vector, limit=k
      - Return list of chunk dicts (include score for citations)
    """
    # 1. Embed the query string (extract the first vector from the batch)
    query_vector = embed_texts([query])[0]

    # 2. Search Qdrant for the top-k nearest neighbors
    hits = qdrant.query_points(
        collection_name=COLLECTION_NAME,
        query=query_vector,
        limit=k,
    )

    # 3. Unpack payloads into chunk dicts and attach the similarity score
    
    results: list[dict[str, Any]] = []
    for hit in hits.points:  # <-- Access .points here
        chunk = dict(hit.payload or {})
        chunk["score"] = hit.score
        results.append(chunk)

    return results


# ─── Step 7: Generate the answer ────────────────────────────────────────

SYSTEM_PROMPT = """You are a helpful assistant answering questions about a small
collection of Sherlock Holmes stories. You will be given the user's question and
several relevant excerpts. Use ONLY the provided excerpts to answer. If the
excerpts don't contain the answer, say so plainly. Cite the source (story title
+ section) in your answer."""


def answer(question: str, k: int = 3) -> dict[str, Any]:
    """End-to-end: retrieve, format context, call LLM, return result.

    TODO:
      - Call retrieve(question, k=k)
      - Format the retrieved chunks into a context string
        (include "[Source: <title> — <section>]" before each)
      - Call openai.chat.completions.create with SYSTEM_PROMPT and the user message
      - Return dict with: question, answer, citations, latency_ms
    """
    start_time = time.perf_counter()
    
    # 1. Retrieve top-k relevant chunks
    chunks = retrieve(question, k=k)

    # 2. Format retrieved chunks into a context string
    context_blocks: list[str] = []
    for chunk in chunks:
        title = chunk.get("title", "Unknown")
        section = chunk.get("section", "General")
        text = chunk.get("text", "")
        context_blocks.append(f"[Source: {title} — {section}]\n{text}")

    context = "\n\n".join(context_blocks)

    # 3. Call OpenAI Chat Completions with SYSTEM_PROMPT and the formatted context
    user_message = f"Context:\n{context}\n\nQuestion: {question}"
    response = openai.chat.completions.create(
        model=CHAT_MODEL,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_message},
        ],
    )

    answer_text = response.choices[0].message.content or ""
    latency_ms = round((time.perf_counter() - start_time) * 1000, 2)

    # 4. Return structured result with citations
    citations = [
        {
            "source": chunk.get("source", ""),
            "title": chunk.get("title", ""),
            "section": chunk.get("section", ""),
            "score": chunk.get("score", 0.0),
        }
        for chunk in chunks
    ]

    return {
        "question": question,
        "answer": answer_text,
        "citations": citations,
        "latency_ms": latency_ms,
    }


# ─── Validation harness (provided — do not modify) ──────────────────────

def validate_against(jsonl_path: Path) -> None:
    questions = [json.loads(line) for line in jsonl_path.read_text().splitlines() if line.strip()]
    print(f"\n  Validating {len(questions)} questions from {jsonl_path.name}…\n")

    hits = 0
    for q in questions:
        result = answer(q["question"], k=3)
        cited_sources = {cit["source"] for cit in result["citations"]}
        source_hit = q["expected_source"] in cited_sources

        ans_lower = result["answer"].lower()
        facts_hit = sum(1 for fact in q.get("expected_facts", []) if fact.lower() in ans_lower)
        facts_total = len(q.get("expected_facts", []))

        verdict = "✓" if source_hit else "✗"
        print(f"  {verdict} {q['id']}")
        print(f"      Q: {q['question']}")
        print(f"      Cited: {', '.join(cited_sources)}")
        print(f"      Expected: {q['expected_source']}")
        print(f"      Facts matched: {facts_hit}/{facts_total}")
        print(f"      Latency: {result.get('latency_ms', '?')}ms")
        print()
        if source_hit:
            hits += 1

    print(f"  Source-match: {hits}/{len(questions)}")


# ─── CLI (provided — do not modify) ─────────────────────────────────────

def cmd_ingest() -> None:
    print("→ Loading corpus…")
    docs = load_corpus(CORPUS_DIR)
    print(f"  {len(docs)} documents loaded")

    print("→ Chunking…")
    all_chunks: list[dict[str, Any]] = []
    for doc in docs:
        chunks = chunk_document(doc)
        all_chunks.extend(chunks)
        print(f"  {doc['source']}: {len(chunks)} chunks")

    print(f"→ Total chunks: {len(all_chunks)}")
    print("→ Setting up Qdrant collection…")
    setup_collection()

    print("→ Ingesting…")
    ingest_chunks(all_chunks)
    print("\n✓ Done. Try: python mp2_rag.py ask")


def cmd_ask() -> None:
    print("Mini-RAG over the Sherlock Holmes corpus.")
    print("Type your question. Empty line or Ctrl-C to exit.\n")
    while True:
        try:
            q = input("? ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not q:
            return
        result = answer(q, k=3)
        print(f"\n{result['answer']}\n")
        print("  Sources:")
        for c in result["citations"]:
            print(f"    - {c['title']} — {c['section']}")
        print(f"  Latency: {result.get('latency_ms', '?')}ms\n")


def cmd_validate() -> None:
    validate_against(DATA_DIR / "predefined_questions.jsonl")
    learner_path = DATA_DIR / "learner_questions.jsonl"
    if learner_path.exists():
        first = json.loads(learner_path.read_text().splitlines()[0])
        if not first["question"].startswith("Replace this"):
            validate_against(learner_path)


def main() -> None:
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(0)
    cmd = sys.argv[1]
    if cmd == "ingest":   cmd_ingest()
    elif cmd == "ask":    cmd_ask()
    elif cmd == "validate": cmd_validate()
    else:
        print(f"Unknown command: {cmd}\n")
        print(__doc__)
        sys.exit(1)


if __name__ == "__main__":
    main()
