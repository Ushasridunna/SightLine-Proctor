from __future__ import annotations

from datetime import UTC, datetime, timedelta
import random
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session, selectinload

from app.database import get_db
from app.models import Answer, Exam, ExamSession
from app.schemas import (
    AnswerStateOut,
    AnswerUpsertRequest,
    SessionStartRequest,
    SessionStartResponse,
    SessionSubmitResponse,
    StudentExamOut,
    StudentQuestionOut,
)
from app.security import create_student_token, verify_student_session_access
from app.services.grading import grade_session
from app.services.integrity import compute_risk_level, record_proctoring_event
from app.services.vision import frame_analyzer
from app.services.ws_manager import ws_manager


router = APIRouter(prefix="/api/sessions", tags=["sessions"])


@router.post("/start", response_model=SessionStartResponse, status_code=status.HTTP_201_CREATED)
async def start_session(
    payload: SessionStartRequest,
    db: Session = Depends(get_db),
) -> SessionStartResponse:
    exam = (
        db.query(Exam)
        .options(selectinload(Exam.questions))
        .filter(Exam.id == payload.exam_id, Exam.is_active.is_(True))
        .first()
    )
    if exam is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Exam not found")

    session_id = str(uuid.uuid4())
    now = datetime.now(UTC)
    rng = random.SystemRandom()

    ordered_questions = list(exam.questions)
    if exam.shuffle_questions:
        rng.shuffle(ordered_questions)
    question_order = [q.id for q in ordered_questions]

    option_orders: dict[str, list[int]] = {}
    for q in ordered_questions:
        perm = list(range(len(q.options)))
        if exam.shuffle_options:
            rng.shuffle(perm)
        option_orders[str(q.id)] = perm

    session = ExamSession(
        id=session_id,
        exam_id=exam.id,
        student_name=payload.student_name.strip(),
        student_email=payload.student_email.strip(),
        student_identifier=payload.student_identifier.strip(),
        status="in_progress",
        started_at=now,
        last_heartbeat_at=now,
        total_points=sum(q.points for q in exam.questions),
        question_order=question_order,
        option_orders=option_orders,
        camera_status="active" if exam.require_webcam else "not_required",
        gaze_status="centered",
    )
    db.add(session)
    db.flush()

    record_proctoring_event(
        db,
        session,
        event_type="SESSION_STARTED",
        severity="info",
        message=f"Exam session started for {session.student_name}",
        details={
            "exam_id": exam.id,
            "exam_title": exam.title,
            "shuffled_questions": exam.shuffle_questions,
            "shuffled_options": exam.shuffle_options,
        },
    )
    db.commit()
    db.refresh(session)

    await ws_manager.broadcast_to_proctors(
        {
            "type": "session_started",
            "session_id": session.id,
            "exam_title": exam.title,
            "student_name": session.student_name,
            "risk_score": session.risk_score,
            "risk_level": compute_risk_level(session.risk_score),
        }
    )

    expires_at = now + timedelta(minutes=exam.duration_minutes)
    return SessionStartResponse(
        session_id=session.id,
        session_token=create_student_token(session.id),
        exam=StudentExamOut(
            id=exam.id,
            title=exam.title,
            description=exam.description,
            duration_minutes=exam.duration_minutes,
            passing_score=exam.passing_score,
            require_webcam=exam.require_webcam,
            require_fullscreen=exam.require_fullscreen,
            questions=[
                StudentQuestionOut(
                    id=q.id,
                    prompt=q.prompt,
                    options=[q.options[i] for i in option_orders[str(q.id)]],
                    points=q.points,
                    order_index=idx,
                )
                for idx, q in enumerate(ordered_questions)
            ],
        ),
        started_at=now,
        expires_at=expires_at,
        status=session.status,
    )


@router.get("/{session_id}/answers", response_model=list[AnswerStateOut])
def get_session_answers(
    session_id: str,
    _auth: dict[str, object] = Depends(verify_student_session_access),
    db: Session = Depends(get_db),
) -> list[AnswerStateOut]:
    session = db.query(ExamSession).options(selectinload(ExamSession.answers)).filter(ExamSession.id == session_id).first()
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    return [
        AnswerStateOut(
            question_id=ans.question_id,
            selected_index=ans.selected_index,
            flagged_for_review=ans.flagged_for_review,
        )
        for ans in session.answers
    ]


@router.put("/{session_id}/answers", response_model=AnswerStateOut)
def upsert_answer(
    session_id: str,
    payload: AnswerUpsertRequest,
    _auth: dict[str, object] = Depends(verify_student_session_access),
    db: Session = Depends(get_db),
) -> AnswerStateOut:
    session = (
        db.query(ExamSession)
        .options(selectinload(ExamSession.exam).selectinload(Exam.questions))
        .filter(ExamSession.id == session_id)
        .first()
    )
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")
    if session.status != "in_progress":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot save answer; session status is '{session.status}'",
        )

    question = next((q for q in session.exam.questions if q.id == payload.question_id), None)
    if question is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Question does not belong to this exam")
    if payload.selected_index is not None and payload.selected_index >= len(question.options):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Invalid option index")

    now = datetime.now(UTC)
    existing = (
        db.query(Answer)
        .filter(Answer.session_id == session_id, Answer.question_id == payload.question_id)
        .first()
    )
    if existing is None:
        existing = Answer(
            session_id=session_id,
            question_id=payload.question_id,
            selected_index=payload.selected_index,
            flagged_for_review=payload.flagged_for_review,
            updated_at=now,
        )
        db.add(existing)
    else:
        existing.selected_index = payload.selected_index
        existing.flagged_for_review = payload.flagged_for_review
        existing.updated_at = now

    session.last_heartbeat_at = now
    db.commit()
    db.refresh(existing)

    return AnswerStateOut(
        question_id=existing.question_id,
        selected_index=existing.selected_index,
        flagged_for_review=existing.flagged_for_review,
    )


@router.post("/{session_id}/submit", response_model=SessionSubmitResponse)
async def submit_session(
    session_id: str,
    _auth: dict[str, object] = Depends(verify_student_session_access),
    db: Session = Depends(get_db),
) -> SessionSubmitResponse:
    session = (
        db.query(ExamSession)
        .options(selectinload(ExamSession.answers))
        .filter(ExamSession.id == session_id)
        .first()
    )
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found")

    if session.status == "terminated":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Session was terminated by a proctor",
        )

    if session.status == "in_progress":
        grade_session(db, session)
        session.status = "submitted"
        session.submitted_at = datetime.now(UTC)
        session.last_heartbeat_at = session.submitted_at
        record_proctoring_event(
            db,
            session,
            event_type="SESSION_SUBMITTED",
            severity="info",
            message=f"Exam submitted with score {session.score_percent}%",
            details={
                "score_percent": session.score_percent,
                "earned_points": session.earned_points,
                "total_points": session.total_points,
            },
        )
        db.commit()
        db.refresh(session)
        frame_analyzer.clear_session(session.id)

        await ws_manager.broadcast_to_proctors(
            {
                "type": "session_submitted",
                "session_id": session.id,
                "score_percent": session.score_percent,
                "passed": session.passed,
                "risk_score": session.risk_score,
                "risk_level": compute_risk_level(session.risk_score),
            }
        )

    return SessionSubmitResponse(
        session_id=session.id,
        status=session.status,
        score_percent=session.score_percent or 0.0,
        earned_points=session.earned_points,
        total_points=session.total_points,
        passed=bool(session.passed),
        risk_score=session.risk_score,
        violation_count=session.violation_count,
        submitted_at=session.submitted_at or datetime.now(UTC),
    )
