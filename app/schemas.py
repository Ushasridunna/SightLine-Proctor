from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class QuestionCreate(BaseModel):
    prompt: str = Field(..., min_length=5, max_length=2000)
    options: list[str] = Field(..., min_length=2, max_length=6)
    correct_index: int = Field(..., ge=0)
    points: int = Field(default=1, ge=1, le=20)

    @field_validator("correct_index")
    @classmethod
    def validate_correct_index(cls, v: int, info) -> int:
        options = info.data.get("options") or []
        if v >= len(options):
            raise ValueError("correct_index must be within options range")
        return v


class ExamCreate(BaseModel):
    title: str = Field(..., min_length=3, max_length=200)
    description: str = Field(default="", max_length=1500)
    duration_minutes: int = Field(default=30, ge=1, le=240)
    passing_score: int = Field(default=60, ge=0, le=100)
    require_webcam: bool = True
    require_fullscreen: bool = True
    shuffle_questions: bool = True
    shuffle_options: bool = True
    questions: list[QuestionCreate] = Field(..., min_length=1)


class ExamSummaryOut(BaseModel):
    id: int
    title: str
    description: str
    duration_minutes: int
    passing_score: int
    require_webcam: bool
    require_fullscreen: bool
    shuffle_questions: bool
    shuffle_options: bool
    question_count: int
    total_points: int


class StudentQuestionOut(BaseModel):
    id: int
    prompt: str
    options: list[str]
    points: int
    order_index: int


class StudentExamOut(BaseModel):
    id: int
    title: str
    description: str
    duration_minutes: int
    passing_score: int
    require_webcam: bool
    require_fullscreen: bool
    questions: list[StudentQuestionOut]


class SessionStartRequest(BaseModel):
    exam_id: int
    student_name: str = Field(..., min_length=2, max_length=120)
    student_email: str = Field(..., min_length=3, max_length=180)
    student_identifier: str = Field(default="", max_length=64)


class AnswerStateOut(BaseModel):
    question_id: int
    selected_index: int | None
    flagged_for_review: bool


class SessionStartResponse(BaseModel):
    session_id: str
    session_token: str
    exam: StudentExamOut
    started_at: datetime
    expires_at: datetime
    status: str


class AnswerUpsertRequest(BaseModel):
    question_id: int
    selected_index: int | None = Field(default=None, ge=0)
    flagged_for_review: bool = False


class SessionSubmitResponse(BaseModel):
    session_id: str
    status: str
    score_percent: float
    earned_points: int
    total_points: int
    passed: bool
    risk_score: int
    violation_count: int
    submitted_at: datetime


class ProctoringEventCreate(BaseModel):
    event_type: str = Field(..., min_length=2, max_length=64)
    severity: Literal["info", "low", "medium", "high"] = "low"
    message: str = Field(..., min_length=2, max_length=400)
    details: dict[str, Any] = Field(default_factory=dict)


class ProctoringEventOut(BaseModel):
    id: int
    session_id: str
    event_type: str
    severity: str
    risk_delta: int
    message: str
    details: dict[str, Any]
    snapshot_url: str | None
    created_at: datetime


class FrameAnalysisOut(BaseModel):
    face_detected: bool
    face_count: int
    face_box: list[float] | None = None
    left_eye: list[float] | None = None
    right_eye: list[float] | None = None
    gaze_status: str
    gaze_offset_x: float
    gaze_offset_y: float
    brightness: float
    contrast_std: float
    motion_score: float
    is_dark_or_covered: bool
    material_suspected: bool = False
    intrusion_detected: bool = False
    identity_similarity: float = 1.0
    is_flagged: bool
    flags: list[str]
    risk_score: int
    violation_count: int
    camera_status: str
    auto_terminated: bool = False
    snapshot_url: str | None
    summary: str


class ProctorLoginRequest(BaseModel):
    passcode: str = Field(..., min_length=1, max_length=128)


class ProctorLoginResponse(BaseModel):
    token: str
    role: str = "proctor"


class ProctorWarningRequest(BaseModel):
    message: str = Field(..., min_length=2, max_length=300)


class ProctorTerminateRequest(BaseModel):
    reason: str = Field(default="Terminated by proctor due to integrity violations", max_length=300)


class ProctorNotesRequest(BaseModel):
    notes: str = Field(default="", max_length=2000)


class SnapshotOut(BaseModel):
    id: int
    url: str
    is_flagged: bool
    face_detected: bool
    gaze_status: str
    brightness: float
    motion_score: float
    summary: str
    created_at: datetime


class ProctorSessionSummaryOut(BaseModel):
    id: str
    exam_id: int
    exam_title: str
    student_name: str
    student_email: str
    student_identifier: str
    status: str
    started_at: datetime
    submitted_at: datetime | None
    last_heartbeat_at: datetime
    score_percent: float | None
    passed: bool | None
    risk_score: int
    risk_level: str
    violation_count: int
    identity_similarity: float = 1.0
    camera_status: str
    gaze_status: str
    latest_snapshot_url: str | None


class ProctorSessionDetailOut(ProctorSessionSummaryOut):
    earned_points: int
    total_points: int
    proctor_notes: str
    events: list[ProctoringEventOut]
    snapshots: list[SnapshotOut]
