"""
TokenGate Prompt Cache Management Router (backend/services/cache.py).

Provides admin endpoints to inspect, clear, or selectively invalidate entries
stored in the SQLite `prompt_cache` table:
    - GET    /api/cache                 -> list cached entries sorted by popularity
    - DELETE /api/cache                 -> flush the entire cache
    - DELETE /api/cache/{prompt_hash}   -> remove one specific cache entry by hash
"""

from typing import Any, Dict, List

from fastapi import APIRouter, HTTPException, status

from backend.db.database import db_session
from backend.db.schemas import CacheEntryResponse

router = APIRouter(prefix="/api/cache", tags=["Cache"])


@router.get("", response_model=List[CacheEntryResponse])
def list_cache() -> List[CacheEntryResponse]:
    """
    List all cached prompt entries (hash, model, hit count, timestamp).

    Note: Intentionally omits `prompt_text` and `response_text` from the summary
    list to keep the payload small and avoid exposing raw prompt/response bodies.
    """
    with db_session() as conn:
        # Show the most-reused entries first; break ties by newest creation time.
        rows = conn.execute(
            """
            SELECT prompt_hash, model, hit_count, created_at
            FROM prompt_cache
            ORDER BY hit_count DESC, created_at DESC
            """
        ).fetchall()
    # Convert each sqlite3.Row into a validated Pydantic response object.
    return [CacheEntryResponse(**dict(row)) for row in rows]


@router.delete("")
def flush_cache() -> Dict[str, Any]:
    """Delete every entry from `prompt_cache` and report how many were removed."""
    with db_session() as conn:
        cursor = conn.execute("DELETE FROM prompt_cache")
        # `cursor.rowcount` reports the exact number of deleted rows.
        removed = cursor.rowcount
    return {"flushed": True, "entries_removed": removed}


@router.delete("/{prompt_hash}")
def delete_cache_entry(prompt_hash: str) -> Dict[str, Any]:
    """
    Delete a single entry from `prompt_cache` by its SHA-256 `prompt_hash`.

    Returns HTTP 404 if no matching entry exists.
    """
    with db_session() as conn:
        cursor = conn.execute(
            "DELETE FROM prompt_cache WHERE prompt_hash = ?",
            (prompt_hash,),
        )
        # rowcount == 0 means the hash was not present in the cache table.
        if cursor.rowcount == 0:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Cache entry '{prompt_hash}' not found.",
            )
    return {"deleted": True, "prompt_hash": prompt_hash}