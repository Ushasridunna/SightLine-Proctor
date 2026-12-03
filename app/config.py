from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.getenv("PROCTOR_DATA_DIR", str(BASE_DIR / "data")))
SNAPSHOT_DIR = DATA_DIR / "snapshots"


@dataclass(frozen=True)
class Settings:
    app_name: str = "EyeSight Proctor — Online Exam Proctoring System"
    database_url: str = os.getenv(
        "DATABASE_URL",
        f"sqlite:///{(DATA_DIR / 'proctoring.db').as_posix()}",
    )
    secret_key: str = os.getenv("PROCTOR_SECRET_KEY", "dev-eyesight-proctor-secret-change-in-prod")
    proctor_passcode: str = os.getenv("PROCTOR_PASSCODE", "proctor123")
    snapshot_dir: Path = SNAPSHOT_DIR
    dark_frame_threshold: float = 20.0
    covered_std_threshold: float = 8.0
    motion_spike_threshold: float = 28.0
    gaze_offset_threshold: float = 0.24
    max_risk_score: int = 100
    auto_terminate_risk: int = 100


settings = Settings()


def ensure_directories() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    settings.snapshot_dir.mkdir(parents=True, exist_ok=True)
