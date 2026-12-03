from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session, selectinload

from app.database import get_db
from app.models import Exam, Question
from app.schemas import ExamCreate, ExamSummaryOut
from app.security import require_proctor_auth


router = APIRouter(prefix="/api/exams", tags=["exams"])


@router.get("", response_model=list[ExamSummaryOut])
def list_exams(db: Session = Depends(get_db)) -> list[ExamSummaryOut]:
    exams = (
        db.query(Exam)
        .options(selectinload(Exam.questions))
        .filter(Exam.is_active.is_(True))
        .order_by(Exam.id.asc())
        .all()
    )
    return [
        ExamSummaryOut(
            id=exam.id,
            title=exam.title,
            description=exam.description,
            duration_minutes=exam.duration_minutes,
            passing_score=exam.passing_score,
            require_webcam=exam.require_webcam,
            require_fullscreen=exam.require_fullscreen,
            shuffle_questions=exam.shuffle_questions,
            shuffle_options=exam.shuffle_options,
            question_count=len(exam.questions),
            total_points=sum(q.points for q in exam.questions),
        )
        for exam in exams
    ]


@router.post("", response_model=ExamSummaryOut, status_code=status.HTTP_201_CREATED)
def create_exam(
    payload: ExamCreate,
    _proctor: dict[str, object] = Depends(require_proctor_auth),
    db: Session = Depends(get_db),
) -> ExamSummaryOut:
    exam = Exam(
        title=payload.title.strip(),
        description=payload.description.strip(),
        duration_minutes=payload.duration_minutes,
        passing_score=payload.passing_score,
        require_webcam=payload.require_webcam,
        require_fullscreen=payload.require_fullscreen,
        shuffle_questions=payload.shuffle_questions,
        shuffle_options=payload.shuffle_options,
        is_active=True,
    )
    exam.questions = [
        Question(
            prompt=q.prompt.strip(),
            options=[opt.strip() for opt in q.options],
            correct_index=q.correct_index,
            points=q.points,
            order_index=idx,
        )
        for idx, q in enumerate(payload.questions)
    ]
    db.add(exam)
    db.commit()
    db.refresh(exam)

    return ExamSummaryOut(
        id=exam.id,
        title=exam.title,
        description=exam.description,
        duration_minutes=exam.duration_minutes,
        passing_score=exam.passing_score,
        require_webcam=exam.require_webcam,
        require_fullscreen=exam.require_fullscreen,
        shuffle_questions=exam.shuffle_questions,
        shuffle_options=exam.shuffle_options,
        question_count=len(exam.questions),
        total_points=sum(q.points for q in exam.questions),
    )
