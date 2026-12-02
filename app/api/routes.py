"""Small JSON endpoints for polling; never expose active attendance codes."""

from flask import jsonify
from flask_login import current_user

from app import db
from app.attendance import close_expired_sessions
from app.models import AttendanceSession, Teacher
from app.security import teacher_required
from app.api import bp


@bp.get("/teacher/sessions/<int:session_id>/live")
@teacher_required
def teacher_live(session_id):
    close_expired_sessions()
    db.session.commit()
    teacher = Teacher.query.filter_by(user_id=current_user.id).first()
    session = AttendanceSession.query.filter_by(
        id=session_id, teacher_id=teacher.id if teacher else -1
    ).first_or_404()
    return jsonify({
        "status": session.status,
        "records": [
            {"name": record.student.user.name, "roll_no": record.student.roll_no, "status": record.status}
            for record in session.records
        ],
    })
