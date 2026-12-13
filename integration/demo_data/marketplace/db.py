import os
import sqlite3
from contextlib import contextmanager

# Database path from environment or default
DB_PATH = os.environ.get('DB_PATH', './db.sqlite')


def init_db(db_path=None):
    """Initialize SQLite database: create tables, indexes, and set WAL mode."""
    db_path = db_path or DB_PATH
    
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA journal_mode = WAL")
    
    # users table
    conn.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            is_active INTEGER NOT NULL DEFAULT 0 CHECK(is_active IN (0,1)),
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
    ''')
    
    columns = {row[1] for row in conn.execute("PRAGMA table_info(users)")}
    if "phone" not in columns:
        conn.execute("ALTER TABLE users ADD COLUMN phone TEXT NOT NULL DEFAULT ''")
    if "activation_token" not in columns:
        conn.execute("ALTER TABLE users ADD COLUMN activation_token TEXT")
    # items table
    conn.execute('''
        CREATE TABLE IF NOT EXISTS items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            seller_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            price REAL NOT NULL CHECK(price >= 0),
            desc TEXT NOT NULL,
            image_path TEXT,
            status TEXT NOT NULL DEFAULT 'listed' CHECK(status IN ('listed','sold')),
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
    ''')
    
    # messages table
    conn.execute('''
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id INTEGER NOT NULL,
            sender_id INTEGER,
            text TEXT NOT NULL,
            timestamp TEXT NOT NULL
        )
    ''')
    
    # Indexes for performance
    conn.execute('CREATE INDEX IF NOT EXISTS idx_items_seller_status ON items(seller_id, status)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_messages_item_time ON messages(item_id, timestamp DESC)')
    conn.execute('CREATE INDEX IF NOT EXISTS idx_users_email ON users(email)')
    
    conn.commit()
    conn.close()


@contextmanager
def get_db_connection():
    """Context manager for safe DB connection usage."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row  # Enable column access by name
    try:
        yield conn
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def execute(query, params=()):
    """Execute a non-SELECT query (INSERT/UPDATE/DELETE)."""
    with get_db_connection() as conn:
        conn.execute(query, params)
        conn.commit()


def fetch_one(query, params=()):
    """Execute SELECT and return one row as dict."""
    with get_db_connection() as conn:
        cur = conn.execute(query, params)
        return cur.fetchone()


def fetch_all(query, params=()):
    """Execute SELECT and return all rows as list of dicts."""
    with get_db_connection() as conn:
        cur = conn.execute(query, params)
        return cur.fetchall()

