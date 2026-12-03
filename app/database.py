from __future__ import annotations

from collections.abc import Generator

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker

from app.config import ensure_directories, settings
from app.models import Base, Exam, Question


connect_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}

engine = create_engine(settings.database_url, connect_args=connect_args, future=True)

if settings.database_url.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _ensure_sqlite_columns() -> None:
    if not settings.database_url.startswith("sqlite"):
        return
    migrations: list[tuple[str, str, str]] = [
        ("exams", "shuffle_questions", "BOOLEAN NOT NULL DEFAULT 1"),
        ("exams", "shuffle_options", "BOOLEAN NOT NULL DEFAULT 1"),
        ("exam_sessions", "identity_similarity", "FLOAT NOT NULL DEFAULT 1.0"),
        ("exam_sessions", "question_order", "JSON NOT NULL DEFAULT '[]'"),
        ("exam_sessions", "option_orders", "JSON NOT NULL DEFAULT '{}'"),
    ]
    with engine.begin() as conn:
        for table, col, col_def in migrations:
            rows = conn.execute(text(f"PRAGMA table_info({table})")).fetchall()
            existing_cols = {row[1] for row in rows}
            if col not in existing_cols:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {col} {col_def}"))


def init_db() -> None:
    ensure_directories()
    Base.metadata.create_all(bind=engine)
    _ensure_sqlite_columns()
    seed_sample_exams()


def seed_sample_exams() -> None:
    with SessionLocal() as db:
        existing = db.query(Exam).count()
        if existing > 0:
            return

        python_exam = Exam(
            title="Python 3.12+ & FastAPI Engineering Assessment",
            description=(
                "Evaluates modern Python typing, async FastAPI design, Pydantic v2 validation, "
                "and REST/WebSocket security practices under live webcam proctoring."
            ),
            duration_minutes=20,
            passing_score=60,
            require_webcam=True,
            require_fullscreen=True,
            is_active=True,
        )
        python_exam.questions = [
            Question(
                prompt="Which Python 3.12 feature introduces a dedicated `type` statement for generic type aliases?",
                options=[
                    "PEP 695 — Type Parameter Syntax",
                    "PEP 585 — Builtin Generic Collections",
                    "PEP 604 — Union Type Operator",
                    "PEP 657 — Fine-Grained Error Locations",
                ],
                correct_index=0,
                points=2,
                order_index=0,
            ),
            Question(
                prompt="In FastAPI, what happens if a standard synchronous `def` path operation blocks on I/O?",
                options=[
                    "FastAPI runs it in an AnyIO worker threadpool so the event loop is not blocked",
                    "FastAPI rejects the route at startup with a TypeError",
                    "It runs directly on the asyncio event loop and blocks all connections",
                    "FastAPI converts it into a background Celery task automatically",
                ],
                correct_index=0,
                points=2,
                order_index=1,
            ),
            Question(
                prompt="Which Pydantic v2 method validates a Python dictionary into a BaseModel instance?",
                options=[
                    "Model.parse_dict()",
                    "Model.model_validate()",
                    "Model.from_json_schema()",
                    "Model.coerce()",
                ],
                correct_index=1,
                points=2,
                order_index=2,
            ),
            Question(
                prompt="Why should an online proctoring API omit `correct_index` from student exam question payloads?",
                options=[
                    "To reduce JSON payload size over WebSockets",
                    "To prevent candidates from inspecting network responses in DevTools to cheat",
                    "Because SQLite cannot serialize integer columns inside JSON arrays",
                    "Because Pydantic forbids returning integer fields in response models",
                ],
                correct_index=1,
                points=2,
                order_index=3,
            ),
            Question(
                prompt="Which HTTP status code is most appropriate when a student tries to submit answers after a proctor terminates their session?",
                options=[
                    "200 OK",
                    "204 No Content",
                    "409 Conflict or 403 Forbidden",
                    "301 Moved Permanently",
                ],
                correct_index=2,
                points=2,
                order_index=4,
            ),
        ]

        security_exam = Exam(
            title="Web Security & Computer Vision Fundamentals",
            description=(
                "Covers browser security boundaries, real-time streaming protocols, "
                "and fundamentals of webcam frame analysis."
            ),
            duration_minutes=15,
            passing_score=60,
            require_webcam=True,
            require_fullscreen=True,
            is_active=True,
        )
        security_exam.questions = [
            Question(
                prompt="Which Browser API provides live camera video tracks for webcam proctoring?",
                options=[
                    "navigator.mediaDevices.getUserMedia()",
                    "window.performance.getEntries()",
                    "navigator.clipboard.readText()",
                    "document.createTreeWalker()",
                ],
                correct_index=0,
                points=2,
                order_index=0,
            ),
            Question(
                prompt="Which DOM event fires reliably when a candidate switches to another browser tab or minimizes the browser?",
                options=[
                    "DOMContentLoaded",
                    "visibilitychange",
                    "hashchange",
                    "animationend",
                ],
                correct_index=1,
                points=2,
                order_index=1,
            ),
            Question(
                prompt="Why is HMAC signing useful for session and proctor authorization tokens?",
                options=[
                    "It compresses image snapshots before disk storage",
                    "It verifies token integrity and authenticity without needing a third-party OAuth server",
                    "It encrypts WebRTC video frames at the hardware level",
                    "It automatically grants camera permissions in the browser",
                ],
                correct_index=1,
                points=2,
                order_index=2,
            ),
            Question(
                prompt="In frame luminance analysis, what does very low mean brightness combined with near-zero pixel standard deviation typically indicate?",
                options=[
                    "Multiple people in front of the webcam",
                    "A bright window behind the candidate",
                    "A covered, occluded, or disabled camera lens",
                    "High network latency on the WebSocket",
                ],
                correct_index=2,
                points=2,
                order_index=3,
            ),
        ]

        db.add_all([python_exam, security_exam])
        db.commit()
