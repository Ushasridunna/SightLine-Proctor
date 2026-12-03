from __future__ import annotations

from sqlalchemy.orm import Session, selectinload

from app.models import Exam, ExamSession


def grade_session(db: Session, session: ExamSession) -> None:
    """Grade a candidate session, mapping shuffled option indices back to canonical answers."""
    exam = (
        db.query(Exam)
        .options(selectinload(Exam.questions))
        .filter(Exam.id == session.exam_id)
        .one()
    )
    answers_by_qid = {a.question_id: a.selected_index for a in session.answers}
    option_orders = session.option_orders or {}

    total_points = sum(q.points for q in exam.questions)
    earned_points = 0
    for q in exam.questions:
        selected = answers_by_qid.get(q.id)
        if selected is None:
            continue
        perm = option_orders.get(str(q.id))
        canonical = perm[selected] if perm and 0 <= selected < len(perm) else selected
        if canonical == q.correct_index:
            earned_points += q.points

    score_percent = round((earned_points / total_points) * 100.0, 2) if total_points > 0 else 0.0
    session.earned_points = earned_points
    session.total_points = total_points
    session.score_percent = score_percent
    session.passed = score_percent >= exam.passing_score
