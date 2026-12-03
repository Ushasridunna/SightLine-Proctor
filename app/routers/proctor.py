from __future__ import annotations

from datetime import UTC, datetime
import hmac

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session, selectinload

from app.config import settings
from app.database import get_db
from app.models import ExamSession
from app.schemas import (
    ProctorLoginRequest,
    ProctorLoginResponse,
    ProctorNotesRequest,
    ProctorSessionDetailOut,
    ProctorSessionSummaryOut,
    ProctorTerminateRequest,
    ProctorWarningRequest,
    ProctoringEventOut,
    SnapshotOut,
)
from app.security import create_proctor_token, require_proctor_auth
from app.services.grading import grade_session
from app.services.integrity import compute_risk_level, record_proctoring_event
from app.services.vision import frame_analyzer
from app.services.ws_manager import ws_manager


router = APIRouter(prefix="/api/proctor", tags=["proctor"])


def _to_summary(session: ExamSession) -> ProctorSessionSummaryOut:
    return ProctorSessionSummaryOut(
        id=session.id,
        exam_id=session.exam_id,
        exam_title=session.exam.title if session.exam else "Exam",
        student_name=session.student_name,
        student_email=session.student_email,
        student_identifier=session.student_identifier,
        status=session.status,
        started_at=session.started_at,
        submitted_at=session.submitted_at,
        last_heartbeat_at=session.last_heartbeat_at,
        score_percent=session.score_percent,
        passed=session.passed,
        risk_score=session.risk_score,
        risk_level=compute_risk_level(session.risk_score),
        violation_count=session.violation_count,
        identity_similarity=session.identity_similarity,
        camera_status=session.camera_status,
        gaze_status=session.gaze_status,
        latest_snapshot_url=session.latest_snapshot_path,
    )


@router.post("/login", response_model=ProctorLoginResponse)
def proctor_login(payload: ProctorLoginRequest) -> ProctorLoginResponse:
    if not hmac.compare_digest(payload.passcode, settings.proctor_passcode):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid proctor passcode")
    return ProctorLoginResponse(token=create_proctor_token())


@router.get("/sessions", response_model=list[ProctorSessionSummaryOut])
def list_sessions(
    status_filter: str | None = None,
    _proctor: dict[str, object] = Depends(require_proctor_auth),
    db: Session = Depends(get_db),
) -> list[ProctorSessionSummaryOut]:
    query = db.query(ExamSession).options(selectinload(ExamSession.exam))
    if status_filter:
        query = query.filter(ExamSession.status == status_filter)
    sessions = query.order_by(ExamSession.started_at.desc()).all()
    return [_to_summary(s) for s in sessions]


@router.get("/sessions/{session_id}", response_model=ProctorSessionDetailOut)
def get_session_detail(
    session_id: str,
    _proctor: dict[str, object] = Depends(require_proctor_auth),
    db: Session = Depends(get_db),
) -> ProctorSessionDetailOut:
    session = (
        db.query(ExamSession)
        .options(
            selectinload(ExamSession.exam),
            selectinload(ExamSession.events),
            selectinload(ExamSession.snapshots),
        )
        .filter(ExamSession.id == session_id)
        .first()
    )
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

    summary = _to_summary(session)
    return ProctorSessionDetailOut(
        **summary.model_dump(),
        earned_points=session.earned_points,
        total_points=session.total_points,
        proctor_notes=session.proctor_notes,
        events=[
            ProctoringEventOut(
                id=ev.id,
                session_id=ev.session_id,
                event_type=ev.event_type,
                severity=ev.severity,
                risk_delta=ev.risk_delta,
                message=ev.message,
                details=ev.details,
                snapshot_url=ev.snapshot_url,
                created_at=ev.created_at,
            )
            for ev in session.events[:100]
        ],
        snapshots=[
            SnapshotOut(
                id=snap.id,
                url=snap.file_path,
                is_flagged=snap.is_flagged,
                face_detected=snap.face_detected,
                gaze_status=snap.gaze_status,
                brightness=snap.brightness,
                motion_score=snap.motion_score,
                summary=snap.summary,
                created_at=snap.created_at,
            )
            for snap in session.snapshots[:30]
        ],
    )


@router.post("/sessions/{session_id}/warn")
async def warn_student(
    session_id: str,
    payload: ProctorWarningRequest,
    _proctor: dict[str, object] = Depends(require_proctor_auth),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    session = db.query(ExamSession).filter(ExamSession.id == session_id).first()
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    if session.status != "in_progress":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Session is not in progress")

    record_proctoring_event(
        db,
        session,
        event_type="PROCTOR_WARNING",
        severity="info",
        message=f"Proctor warning: {payload.message.strip()}",
    )
    db.commit()

    await ws_manager.send_to_student(
        session_id,
        {
            "type": "proctor_warning",
            "message": payload.message.strip(),
            "timestamp": datetime.now(UTC).isoformat(),
        },
    )
    return {"status": "sent"}


@router.post("/sessions/{session_id}/terminate", response_model=ProctorSessionSummaryOut)
async def terminate_session(
    session_id: str,
    payload: ProctorTerminateRequest,
    _proctor: dict[str, object] = Depends(require_proctor_auth),
    db: Session = Depends(get_db),
) -> ProctorSessionSummaryOut:
    session = (
        db.query(ExamSession)
        .options(selectinload(ExamSession.exam), selectinload(ExamSession.answers))
        .filter(ExamSession.id == session_id)
        .first()
    )
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

    if session.status == "in_progress":
        grade_session(db, session)
        session.status = "terminated"
        session.submitted_at = datetime.now(UTC)
        record_proctoring_event(
            db,
            session,
            event_type="SESSION_TERMINATED",
            severity="high",
            message=payload.reason.strip(),
        )
        db.commit()
        db.refresh(session)
        frame_analyzer.clear_session(session.id)

        await ws_manager.send_to_student(
            session_id,
            {
                "type": "session_terminated",
                "reason": payload.reason.strip(),
            },
        )
        await ws_manager.broadcast_to_proctors(
            {
                "type": "session_terminated",
                "session_id": session.id,
                "reason": payload.reason.strip(),
            }
        )

    return _to_summary(session)


@router.put("/sessions/{session_id}/notes")
def update_proctor_notes(
    session_id: str,
    payload: ProctorNotesRequest,
    _proctor: dict[str, object] = Depends(require_proctor_auth),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    session = db.query(ExamSession).filter(ExamSession.id == session_id).first()
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    session.proctor_notes = payload.notes.strip()
    db.commit()
    return {"status": "saved"}


@router.get("/sessions/{session_id}/report")
def export_forensic_report(
    session_id: str,
    download: bool = False,
    _proctor: dict[str, object] = Depends(require_proctor_auth),
    db: Session = Depends(get_db),
):
    import json

    session = (
        db.query(ExamSession)
        .options(
            selectinload(ExamSession.exam),
            selectinload(ExamSession.events),
            selectinload(ExamSession.snapshots),
        )
        .filter(ExamSession.id == session_id)
        .first()
    )
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

    category_counts: dict[str, int] = {}
    for ev in session.events:
        if ev.risk_delta > 0:
            category_counts[ev.event_type] = category_counts.get(ev.event_type, 0) + 1

    report = {
        "report_version": "1.0",
        "generated_at": datetime.now(UTC).isoformat(),
        "candidate": {
            "session_id": session.id,
            "name": session.student_name,
            "email": session.student_email,
            "identifier": session.student_identifier,
        },
        "exam": {
            "id": session.exam_id,
            "title": session.exam.title if session.exam else "Exam",
            "passing_score": session.exam.passing_score if session.exam else None,
            "anti_copying": {
                "question_order": session.question_order,
                "option_permutations_count": len(session.option_orders or {}),
            },
        },
        "outcome": {
            "status": session.status,
            "started_at": session.started_at.isoformat(),
            "submitted_at": session.submitted_at.isoformat() if session.submitted_at else None,
            "earned_points": session.earned_points,
            "total_points": session.total_points,
            "score_percent": session.score_percent,
            "passed": session.passed,
        },
        "integrity_audit": {
            "risk_score": session.risk_score,
            "integrity_score": max(0, 100 - session.risk_score),
            "risk_level": compute_risk_level(session.risk_score),
            "violation_count": session.violation_count,
            "identity_similarity_percent": round(session.identity_similarity * 100, 1),
            "violation_breakdown": category_counts,
            "proctor_notes": session.proctor_notes,
        },
        "events": [
            {
                "id": ev.id,
                "timestamp": ev.created_at.isoformat(),
                "event_type": ev.event_type,
                "severity": ev.severity,
                "risk_delta": ev.risk_delta,
                "message": ev.message,
                "details": ev.details,
                "snapshot_url": ev.snapshot_url,
            }
            for ev in session.events
        ],
        "snapshots": [
            {
                "id": snap.id,
                "timestamp": snap.created_at.isoformat(),
                "url": snap.file_path,
                "is_flagged": snap.is_flagged,
                "gaze_status": snap.gaze_status,
                "brightness": snap.brightness,
                "motion_score": snap.motion_score,
                "summary": snap.summary,
            }
            for snap in session.snapshots
        ],
    }

    if download:
        return Response(
            content=json.dumps(report, indent=2),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="forensic_report_{session.id[:8]}.json"'},
        )
    return report
