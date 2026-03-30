from __future__ import annotations

import string

import numpy as np
import psycopg
from datasketch import MinHash

from venture_signal.logger import get_logger

log = get_logger(__name__)

NUM_PERM = 128
SHINGLE_K = 3
_PUNCT_TABLE = str.maketrans("", "", string.punctuation)


def _shingle(text: str) -> list[str]:
    words = text.lower().translate(_PUNCT_TABLE).split()
    if len(words) < SHINGLE_K:
        return [" ".join(words)] if words else []
    return [" ".join(words[i : i + SHINGLE_K]) for i in range(len(words) - SHINGLE_K + 1)]


def generate_minhash(text: str) -> str:
    """Build a MinHash from word-level 3-grams and return it as a hex string."""
    m = MinHash(num_perm=NUM_PERM)
    for shingle in _shingle(text):
        m.update(shingle.encode("utf-8"))
    return m.hashvalues.tobytes().hex()


def _minhash_from_hex(hex_str: str) -> MinHash:
    m = MinHash(num_perm=NUM_PERM)
    m.hashvalues = np.frombuffer(bytes.fromhex(hex_str), dtype=np.uint64).copy()
    return m


def is_duplicate(conn: psycopg.Connection, minhash_hex: str, threshold: float = 0.85) -> bool:
    """Check whether *minhash_hex* is a near-duplicate of any article already in the DB.

    Full table scan is fine at current scale (hundreds of articles/day).
    At ~10k+ stored minhashes, switch to datasketch.MinHashLSH for O(1)
    candidate lookup instead of comparing every row.
    """
    candidate = _minhash_from_hex(minhash_hex)
    rows = conn.execute("SELECT minhash FROM articles WHERE minhash IS NOT NULL").fetchall()
    for (stored_hex,) in rows:
        if candidate.jaccard(_minhash_from_hex(stored_hex)) >= threshold:
            return True
    return False


def filter_duplicates(
    conn: psycopg.Connection,
    articles: list[dict],
    threshold: float = 0.85,
) -> list[dict]:
    """Remove near-duplicates from *articles* against both the DB and the current batch."""
    accepted: list[dict] = []
    batch_minhashes: list[MinHash] = []
    dropped = 0

    for article in articles:
        text = (article.get("title") or "") + " " + (article.get("body") or "")[:500]
        hex_str = generate_minhash(text)
        candidate = _minhash_from_hex(hex_str)

        if is_duplicate(conn, hex_str, threshold):
            dropped += 1
            continue

        dup_in_batch = any(
            candidate.jaccard(existing) >= threshold for existing in batch_minhashes
        )
        if dup_in_batch:
            dropped += 1
            continue

        article["minhash"] = hex_str
        accepted.append(article)
        batch_minhashes.append(candidate)

    log.info(
        "Dedup: %d kept, %d dropped (of %d total)",
        len(accepted),
        dropped,
        len(articles),
    )
    return accepted
