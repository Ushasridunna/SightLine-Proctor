from __future__ import annotations

from datetime import UTC, datetime

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, WebSocket, WebSocketDisconnect, status
from sqlalchemy.orm import Session, selectinload

from app.config import settings
from app.database import get_db
from app.models import ExamSession, FrameSnapshot
from app.schemas import FrameAnalysisOut, ProctoringEventCreate, ProctoringEventOut
from app.security import verify_signed_token, verify_student_session_access
from app.services.grading import grade_session
from app.services.integrity import compute_risk_level, record_proctoring_event
from app.services.vision import frame_analyzer, save_snapshot
from app.services.ws_manager import ws_manager


router = APIRouter(tags=["proctoring"])

MAX_FRAME_BYTES = 5 * 1024 * 1024


async def _maybe_auto_terminate(db: Session, session: ExamSession) -> bool:
    if session.risk_score < settings.auto_terminate_risk or session.status != "in_progress":
        return False
    session = (
        db.query(ExamSession)
        .options(selectinload(ExamSession.answers))
        .filter(ExamSession.id == session.id)
        .one()
    )
    grade_session(db, session)
    session.status = "terminated"
    session.submitted_at = datetime.now(UTC)
    reason = "Exam auto-locked after reaching critical risk threshold (0% integrity remaining)"
    record_proctoring_event(
        db,
        session,
        event_type="AUTO_TERMINATED_CRITICAL_RISK",
        severity="high",
        message=reason,
    )
    db.commit()
    db.refresh(session)
    frame_analyzer.clear_session(session.id)

    await ws_manager.send_to_student(
        session.id,
        {"type": "session_terminated", "reason": reason},
    )
    await ws_manager.broadcast_to_proctors(
        {
            "type": "session_terminated",
            "session_id": session.id,
            "reason": reason,
        }
    )
    return True


@router.post("/api/proctoring/sessions/{session_id}/event", response_model=ProctoringEventOut)
async def log_browser_event(
    session_id: str,
    payload: ProctoringEventCreate,
    _auth: dict[str, object] = Depends(verify_student_session_access),
    db: Session = Depends(get_db),
) -> ProctoringEventOut:
    session = db.query(ExamSession).filter(ExamSession.id == session_id).first()
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    if session.status != "in_progress":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Session is no longer active")

    if payload.event_type == "CAMERA_DISABLED":
        session.camera_status = "disabled"
    elif payload.event_type == "CAMERA_RESTORED":
        session.camera_status = "active"

    session.last_heartbeat_at = datetime.now(UTC)
    event = record_proctoring_event(
        db,
        session,
        event_type=payload.event_type,
        severity=payload.severity,
        message=payload.message,
        details=payload.details,
    )
    db.commit()
    db.refresh(event)
    db.refresh(session)

    await _maybe_auto_terminate(db, session)
    db.refresh(session)

    await ws_manager.broadcast_to_proctors(
        {
            "type": "proctoring_event",
            "session_id": session.id,
            "student_name": session.student_name,
            "event_type": event.event_type,
            "severity": event.severity,
            "message": event.message,
            "risk_score": session.risk_score,
            "risk_level": compute_risk_level(session.risk_score),
            "violation_count": session.violation_count,
            "camera_status": session.camera_status,
            "gaze_status": session.gaze_status,
            "created_at": event.created_at.isoformat(),
        }
    )

    return ProctoringEventOut(
        id=event.id,
        session_id=event.session_id,
        event_type=event.event_type,
        severity=event.severity,
        risk_delta=event.risk_delta,
        message=event.message,
        details=event.details,
        snapshot_url=event.snapshot_url,
        created_at=event.created_at,
    )


@router.post("/api/proctoring/sessions/{session_id}/frame", response_model=FrameAnalysisOut)
async def analyze_webcam_frame(
    session_id: str,
    file: UploadFile = File(...),
    _auth: dict[str, object] = Depends(verify_student_session_access),
    db: Session = Depends(get_db),
) -> FrameAnalysisOut:
    session = db.query(ExamSession).filter(ExamSession.id == session_id).first()
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    if session.status != "in_progress":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Session is no longer active")

    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Empty frame payload")
    if len(raw_bytes) > MAX_FRAME_BYTES:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="Frame exceeds 5MB limit")

    try:
        result = frame_analyzer.analyze(session_id, raw_bytes)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid image frame") from exc

    existing_count = db.query(FrameSnapshot).filter(FrameSnapshot.session_id == session_id).count()
    should_store = result.is_flagged or existing_count == 0 or (existing_count % 4 == 0)

    snapshot_url: str | None = None
    if should_store:
        snapshot_url = save_snapshot(session_id, raw_bytes, result.is_flagged)
        snapshot = FrameSnapshot(
            session_id=session_id,
            file_path=snapshot_url,
            is_flagged=result.is_flagged,
            face_detected=result.face_detected,
            gaze_status=result.gaze_status,
            brightness=result.brightness,
            motion_score=result.motion_score,
            summary=result.summary,
        )
        db.add(snapshot)
        session.latest_snapshot_path = snapshot_url

    session.last_heartbeat_at = datetime.now(UTC)
    session.gaze_status = result.gaze_status
    session.camera_status = "covered" if result.is_dark_or_covered else "active"
    if result.face_count == 1:
        session.identity_similarity = result.identity_similarity

    for flag in result.flags:
        record_proctoring_event(
            db,
            session,
            event_type=flag,
            details={
                "brightness": result.brightness,
                "contrast_std": result.contrast_std,
                "motion_score": result.motion_score,
                "gaze_status": result.gaze_status,
                "face_count": result.face_count,
                "identity_similarity": result.identity_similarity,
                "gaze_offset_x": result.gaze_offset_x,
                "gaze_offset_y": result.gaze_offset_y,
            },
            snapshot_url=snapshot_url,
        )

    db.commit()
    db.refresh(session)

    auto_terminated = await _maybe_auto_terminate(db, session)
    db.refresh(session)

    await ws_manager.broadcast_to_proctors(
        {
            "type": "frame_analyzed",
            "session_id": session.id,
            "student_name": session.student_name,
            "face_detected": result.face_detected,
            "gaze_status": result.gaze_status,
            "camera_status": session.camera_status,
            "identity_similarity": session.identity_similarity,
            "is_flagged": result.is_flagged,
            "flags": result.flags,
            "summary": result.summary,
            "risk_score": session.risk_score,
            "risk_level": compute_risk_level(session.risk_score),
            "violation_count": session.violation_count,
            "snapshot_url": snapshot_url or session.latest_snapshot_path,
        }
    )

    return FrameAnalysisOut(
        face_detected=result.face_detected,
        face_count=result.face_count,
        face_box=result.face_box,
        left_eye=result.left_eye,
        right_eye=result.right_eye,
        gaze_status=result.gaze_status,
        gaze_offset_x=result.gaze_offset_x,
        gaze_offset_y=result.gaze_offset_y,
        brightness=result.brightness,
        contrast_std=result.contrast_std,
        motion_score=result.motion_score,
        is_dark_or_covered=result.is_dark_or_covered,
        material_suspected=result.material_suspected,
        intrusion_detected=result.intrusion_detected,
        identity_similarity=result.identity_similarity,
        is_flagged=result.is_flagged,
        flags=result.flags,
        risk_score=session.risk_score,
        violation_count=session.violation_count,
        camera_status=session.camera_status,
        auto_terminated=auto_terminated,
        snapshot_url=snapshot_url or session.latest_snapshot_path,
        summary=result.summary,
    )


@router.websocket("/ws/proctor")
async def proctor_websocket(websocket: WebSocket, token: str = Query(...)) -> None:
    try:
        payload = verify_signed_token(token)
        if payload.get("role") != "proctor":
            await websocket.close(code=4403)
            return
    except HTTPException:
        await websocket.close(code=4401)
        return

    await ws_manager.connect_proctor(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        ws_manager.disconnect_proctor(websocket)


@router.websocket("/ws/session/{session_id}")
async def student_session_websocket(
    websocket: WebSocket,
    session_id: str,
    token: str = Query(...),
) -> None:
    try:
        payload = verify_signed_token(token)
        if payload.get("role") != "student" or payload.get("session_id") != session_id:
            await websocket.close(code=4403)
            return
    except HTTPException:
        await websocket.close(code=4401)
        return

    await ws_manager.connect_student(session_id, websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        ws_manager.disconnect_student(session_id, websocket)
