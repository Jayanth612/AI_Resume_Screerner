from sqlalchemy import create_engine, event
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker, declarative_base
import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

# ---------------------------------------------------------------------------
# Database selection (DB_MODE in .env / environment)
#
#   DB_MODE=shared  -> the original shared MySQL config, exactly as before:
#                      DATABASE_URL, or the built-in default
#                      mysql+pymysql://resume_user:resume_ai@localhost:3306/resume_screener
#   DB_MODE=mydb    -> my own MySQL (docker-compose.mydb.yml), from MYDB_* variables
#   DB_MODE=sqlite  -> local SQLite file (DB_SQLITE_PATH, default data/local.db), no server needed
#   DB_MODE unset / auto -> DATABASE_URL set => shared; otherwise => local SQLite file
# ---------------------------------------------------------------------------
BACKEND_DIR = Path(__file__).resolve().parent.parent
_SHARED_DEFAULT_URL = "mysql+pymysql://resume_user:resume_ai@localhost:3306/resume_screener"


def _resolve_db_mode() -> str:
    mode = os.getenv("DB_MODE", "").strip().lower()
    if mode in ("shared", "mydb", "sqlite"):
        return mode
    return "shared" if os.getenv("DATABASE_URL", "").strip() else "sqlite"


DB_MODE = _resolve_db_mode()

if DB_MODE == "mydb":
    DATABASE_URL = URL.create(
        drivername="mysql+pymysql",
        username=os.getenv("MYDB_USER", "your_user"),
        password=os.getenv("MYDB_PASSWORD", "your_password"),
        host=os.getenv("MYDB_HOST", "localhost"),
        port=int(os.getenv("MYDB_PORT", "3317") or 3317),
        database=os.getenv("MYDB_NAME", "resume_screener_mine"),
    )
elif DB_MODE == "sqlite":
    _sqlite_path = Path(os.getenv("DB_SQLITE_PATH", "") or (BACKEND_DIR / "data" / "local.db"))
    if not _sqlite_path.is_absolute():
        _sqlite_path = BACKEND_DIR / _sqlite_path
    _sqlite_path.parent.mkdir(parents=True, exist_ok=True)
    DATABASE_URL = URL.create(drivername="sqlite", database=str(_sqlite_path))
else:  # shared - original behaviour, unchanged
    DATABASE_URL = os.getenv("DATABASE_URL", _SHARED_DEFAULT_URL)

if DB_MODE == "sqlite":
    engine = create_engine(
        DATABASE_URL,
        connect_args={"check_same_thread": False, "timeout": 30},
        pool_pre_ping=True,
    )

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_conn, _):
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA synchronous=NORMAL")
        cur.execute("PRAGMA busy_timeout=30000")
        cur.close()
else:
    engine = create_engine(
        DATABASE_URL,
        pool_pre_ping=True,
        pool_size=20,          # enough for batch workers + API handlers
        max_overflow=10,
        pool_timeout=30,
        pool_recycle=1800,
    )

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base         = declarative_base()


def ensure_schema() -> bool:
    """
    Create the ORM tables if missing. Only done for the local SQLite file and for
    'mydb'; never touches the shared database. Returns True if it ran.
    """
    if DB_MODE not in ("sqlite", "mydb"):
        return False
    from app.models import resume, engine_score, explanation  # noqa: F401  (register tables)
    Base.metadata.create_all(bind=engine)
    return True


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()