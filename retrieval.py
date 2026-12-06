"""ChromaDB vector store and hybrid FTS5 + semantic retrieval."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import chromadb

from db import Database
from gemini_client import GeminiClient
from models import TranscriptTurn

COLLECTION_NAME = "meeting_transcripts"


class VectorStore:
    """ChromaDB wrapper storing transcript segment embeddings keyed by SQLite segment_id."""

    def __init__(
        self,
        chroma_dir: Path | str,
        collection_name: str = COLLECTION_NAME,
    ) -> None:
        self.chroma_dir = Path(chroma_dir)
        self.chroma_dir.mkdir(parents=True, exist_ok=True)
        self._client = chromadb.PersistentClient(path=str(self.chroma_dir))
        self._collection = self._client.get_or_create_collection(
            name=collection_name,
            metadata={"hnsw:space": "cosine"},
        )

    def count(self) -> int:
        return self._collection.count()

    def delete_meeting_vectors(self, meeting_id: str) -> None:
        if self._collection.count() == 0:
            return
        self._collection.delete(where={"meeting_id": meeting_id})

    def upsert_segments(
        self,
        turns: list[TranscriptTurn],
        embeddings: list[list[float]],
        meeting_date: str,
    ) -> None:
        if not turns:
            return
        if len(turns) != len(embeddings):
            raise ValueError("Number of turns must match number of embeddings.")
        self._collection.upsert(
            ids=[t.segment_id for t in turns],
            embeddings=embeddings,
            documents=[t.text for t in turns],
            metadatas=[
                {
                    "meeting_id": t.meeting_id,
                    "speaker_label": t.speaker_label,
                    "start_sec": float(t.start_sec),
                    "end_sec": float(t.end_sec),
                    "meeting_date": meeting_date,
                }
                for t in turns
            ],
        )

    def query_similar(
        self,
        query_embedding: list[float],
        meeting_id: Optional[str] = None,
        limit: int = 8,
    ) -> list[dict[str, Any]]:
        total = self._collection.count()
        if total == 0:
            return []
        n_results = min(limit, total)
        kwargs: dict[str, Any] = {
            "query_embeddings": [query_embedding],
            "n_results": n_results,
        }
        if meeting_id:
            kwargs["where"] = {"meeting_id": meeting_id}
        res = self._collection.query(**kwargs)
        ids = (res.get("ids") or [[]])[0]
        distances = (res.get("distances") or [[]])[0]
        out: list[dict[str, Any]] = []
        for idx, seg_id in enumerate(ids):
            dist = distances[idx] if idx < len(distances) else None
            out.append({"segment_id": seg_id, "distance": dist})
        return out


def hybrid_search(
    db: Database,
    vector_store: VectorStore,
    gemini: Optional[GeminiClient],
    query: str,
    meeting_id: Optional[str] = None,
    top_k: int = 6,
) -> list[dict[str, Any]]:
    """Combine FTS5 BM25 keyword matches and ChromaDB semantic matches via RRF."""
    if not query.strip():
        return []

    fts_hits = db.search_fts(query=query, meeting_id=meeting_id, limit=top_k * 2)

    semantic_hits: list[dict[str, Any]] = []
    if gemini is not None and vector_store.count() > 0:
        try:
            q_vec = gemini.embed_text(query)
            semantic_hits = vector_store.query_similar(
                query_embedding=q_vec,
                meeting_id=meeting_id,
                limit=top_k * 2,
            )
        except Exception:
            # Fall back to FTS5-only if embedding service is unavailable.
            semantic_hits = []

    rrf_k = 60.0
    scores: dict[str, float] = {}
    match_sources: dict[str, set[str]] = {}

    for rank, hit in enumerate(fts_hits, start=1):
        seg_id = hit["segment_id"]
        scores[seg_id] = scores.get(seg_id, 0.0) + 1.0 / (rrf_k + rank)
        match_sources.setdefault(seg_id, set()).add("keyword")

    for rank, hit in enumerate(semantic_hits, start=1):
        seg_id = hit["segment_id"]
        scores[seg_id] = scores.get(seg_id, 0.0) + 1.0 / (rrf_k + rank)
        match_sources.setdefault(seg_id, set()).add("semantic")

    if not scores:
        return []

    ranked_ids = [
        seg_id
        for seg_id, _ in sorted(scores.items(), key=lambda item: item[1], reverse=True)
    ][:top_k]

    # Always fetch authoritative text, speaker labels, and timestamps from SQLite.
    segments_by_id = db.get_segments_by_ids(ranked_ids)
    results: list[dict[str, Any]] = []
    for seg_id in ranked_ids:
        seg = segments_by_id.get(seg_id)
        if not seg:
            continue
        seg_copy = dict(seg)
        seg_copy["rrf_score"] = round(scores[seg_id], 6)
        seg_copy["match_types"] = sorted(match_sources.get(seg_id, set()))
        results.append(seg_copy)
    return results
