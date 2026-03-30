import psycopg
from pgvector.psycopg import register_vector

from venture_signal.config import get_settings

SQL_CREATE_EXTENSION = "CREATE EXTENSION IF NOT EXISTS vector"

SQL_CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS articles (
    id            BIGSERIAL PRIMARY KEY,
    title         TEXT NOT NULL,
    body          TEXT,
    url           TEXT UNIQUE NOT NULL,
    source        TEXT,
    published_at  TIMESTAMPTZ,
    created_at    TIMESTAMPTZ DEFAULT now(),
    entities      JSONB DEFAULT '{}'::jsonb,
    signal_type   TEXT,
    confidence    FLOAT,
    embedding     vector(1024),
    minhash       TEXT
)
"""

SQL_CREATE_INDEX = """
CREATE INDEX IF NOT EXISTS ix_articles_embedding
    ON articles
 USING hnsw (embedding vector_cosine_ops)
  WITH (m = 16, ef_construction = 64)
"""


def get_connection(dsn: str | None = None) -> psycopg.Connection:
    """Open a psycopg connection with pgvector types registered.
    Assumes the vector extension already exists in the database."""
    dsn = dsn or get_settings().database_url
    conn = psycopg.connect(dsn)
    register_vector(conn)
    return conn


def init_db() -> None:
    settings = get_settings()
    conn = psycopg.connect(settings.database_url)
    try:
        conn.execute(SQL_CREATE_EXTENSION)
        conn.commit()
        register_vector(conn)
        conn.execute(SQL_CREATE_TABLE)
        conn.execute(SQL_CREATE_INDEX)
        conn.commit()
        print("Database initialised — articles table and HNSW index ready.")
    finally:
        conn.close()


if __name__ == "__main__":
    init_db()
