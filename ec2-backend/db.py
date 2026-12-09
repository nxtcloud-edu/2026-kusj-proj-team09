import os
from dotenv import load_dotenv
from psycopg_pool import ConnectionPool

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL")
pool = None

if DATABASE_URL:
    pool = ConnectionPool(conninfo=DATABASE_URL, min_size=1, max_size=10, open=False)

def init_pool():
    if pool is not None:
        pool.open()

def close_pool():
    if pool is not None:
        pool.close()

def check_db_connection() -> bool:
    if pool is None:
        return False
    try:
        with pool.connection(timeout=3) as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False

def get_db():
    if pool is None:
        raise RuntimeError("DATABASE_URL is not configured.")
    with pool.connection() as conn:
        yield conn