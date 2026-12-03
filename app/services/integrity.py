from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.config import settings
from app.models import ExamSession, ProctoringEvent


SEVERITY_WEIGHTS: dict[str, int] = {
    "info": 0,
    "low": 5,
    "medium": 12,
    "high": 25,
}

FLAG_POLICY: dict[str, tuple[str, str]] = {
    "CAMERA_COVERED": ("high", "Camera covered or insufficient lighting"),
    "NO_FACE_DETECTED": ("medium", "Candidate face missing from webcam view"),
    "MULTIPLE_FACES": ("high", "Multiple people detected in webcam frame"),
    "GAZE_AWAY": ("low", "Candidate looking away from laptop screen"),
    "EYE_DISTRACTION": ("medium", "Prolonged eye-to-laptop distraction detected"),
    "EYE_DISTRACTION_TIMEOUT": ("high", "Candidate looked away beyond 10-second time limit"),
    "LOOKING_DOWN": ("low", "Candidate looking down away from screen"),
    "PHONE_OR_MATERIAL_DETECTED": ("high", "Phone, book, or unauthorized material detected"),
    "PERSON_INTRUSION": ("high", "Another person or movement detected near candidate"),
    "FACE_MISMATCH": ("high", "Biometric face profile mismatch — possible impersonation"),
    "VIRTUAL_CAMERA_DETECTED": ("high", "Virtual or spoofed camera device detected"),
    "SPLIT_SCREEN_OR_MULTI_MONITOR": ("medium", "Multi-monitor or split-screen layout detected"),
    "AUDIO_DISTURBANCE": ("medium", "Voice or background noise disturbance detected"),
    "APP_SWITCH": ("medium", "Candidate switched away to another app or window"),
    "AUTO_TERMINATED_CRITICAL_RISK": ("high", "Exam auto-locked after reaching 0% integrity"),
    "SUDDEN_MOVEMENT": ("low", "Sudden movement spike in webcam frame"),
    "TAB_SWITCH": ("medium", "Candidate switched tabs or left exam window"),
    "WINDOW_BLUR": ("low", "Exam window lost focus"),
    "FULLSCREEN_EXIT": ("medium", "Candidate exited fullscreen mode"),
    "COPY_PASTE_ATTEMPT": ("medium", "Clipboard copy/paste attempt blocked"),
    "CONTEXT_MENU": ("low", "Right-click context menu blocked"),
    "RESTRICTED_SHORTCUT": ("medium", "Restricted keyboard shortcut pressed"),
    "CAMERA_DISABLED": ("high", "Webcam stream stopped or permission revoked"),
}


def compute_risk_level(risk_score: int) -> str:
    if risk_score >= 70:
        return "CRITICAL"
    if risk_score >= 40:
        return "HIGH"
    if risk_score >= 15:
        return "MEDIUM"
    return "LOW"


def record_proctoring_event(
    db: Session,
    session: ExamSession,
    event_type: str,
    severity: str | None = None,
    message: str | None = None,
    details: dict[str, Any] | None = None,
    snapshot_url: str | None = None,
) -> ProctoringEvent:
    policy = FLAG_POLICY.get(event_type)
    resolved_severity = severity or (policy[0] if policy else "low")
    resolved_message = message or (policy[1] if policy else event_type.replace("_", " ").title())
    risk_delta = SEVERITY_WEIGHTS.get(resolved_severity, 5)

    event = ProctoringEvent(
        session_id=session.id,
        event_type=event_type,
        severity=resolved_severity,
        risk_delta=risk_delta,
        message=resolved_message,
        details=details or {},
        snapshot_url=snapshot_url,
    )
    db.add(event)

    if risk_delta > 0:
        session.violation_count += 1
        session.risk_score = min(settings.max_risk_score, session.risk_score + risk_delta)

    return event
