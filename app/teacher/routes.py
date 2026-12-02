"""Teacher portal: assigned classes, sessions, live attendance, and history."""

from datetime import timedelta

from flask import current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user

from app import db, utcnow
from app.attendance import close_expired_sessions, close_session, generate_unique_code
from app.models import AttendanceSession, Enrollment, Subject, Teacher, log_action
from app.security import teacher_required
from app.teacher import bp


def _teacher():
    return Teacher.query.filter_by(user_id=current_user.id).first()


@bp.route("/")
@teacher_required
def dashboard():
    close_expired_sessions()
    db.session.commit()
    teacher = _teacher()
    classes = teacher.classes if teacher else []
    active_sessions = AttendanceSession.query.filter_by(
        teacher_id=teacher.id, status="open"
    ).all() if teacher else []
    subjects = Subject.query.order_by(Subject.name).all()
    return render_template("teacher/dashboard.html", classes=classes, subjects=subjects, sessions=active_sessions)


@bp.route("/sessions/start", methods=["POST"])
@teacher_required
def start_session():
    teacher = _teacher()
    class_id = request.form.get("class_id", type=int)
    subject_id = request.form.get("subject_id", type=int)
    academy_class = next((item for item in teacher.classes if item.id == class_id), None) if teacher else None
    if not academy_class or not subject_id:
        flash("Choose one of your assigned classes and a subject.", "danger")
        return redirect(url_for("teacher.dashboard"))
    if not Enrollment.query.filter_by(class_id=class_id, subject_id=subject_id).first():
        flash("That subject is not enrolled for this class.", "danger")
        return redirect(url_for("teacher.dashboard"))
    close_expired_sessions()
    active = AttendanceSession.query.filter_by(class_id=class_id, subject_id=subject_id, status="open").first()
    if active:
        flash("There is already an open session for this class and subject.", "warning")
        return redirect(url_for("teacher.dashboard"))
    default_minutes = current_app.config["ATTENDANCE_CODE_MINUTES"]
    minutes = max(1, min(120, request.form.get("minutes", type=int) or default_minutes))
    session = AttendanceSession(
        class_id=class_id,
        subject_id=subject_id,
        teacher_id=teacher.id,
        code=generate_unique_code(),
        start_time=utcnow(),
        end_time=utcnow() + timedelta(minutes=minutes),
    )
    db.session.add(session)
    log_action(current_user, "started attendance session", f"class={class_id}, subject={subject_id}")
    db.session.commit()
    flash("Attendance session started.", "success")
    return redirect(url_for("teacher.session_detail", session_id=session.id))


@bp.route("/sessions/<int:session_id>")
@teacher_required
def session_detail(session_id):
    close_expired_sessions()
    db.session.commit()
    teacher = _teacher()
    session = AttendanceSession.query.filter_by(id=session_id, teacher_id=teacher.id if teacher else -1).first_or_404()
    return render_template("teacher/session.html", attendance_session=session)


@bp.route("/sessions/<int:session_id>/close", methods=["POST"])
@teacher_required
def end_session(session_id):
    teacher = _teacher()
    session = AttendanceSession.query.filter_by(id=session_id, teacher_id=teacher.id if teacher else -1).first_or_404()
    close_session(session, current_user)
    log_action(current_user, "closed attendance session", str(session.id))
    db.session.commit()
    flash("Session closed; missing students were marked absent.", "success")
    return redirect(url_for("teacher.session_detail", session_id=session.id))


@bp.route("/history")
@teacher_required
def history():
    teacher = _teacher()
    sessions = AttendanceSession.query.filter_by(teacher_id=teacher.id).order_by(
        AttendanceSession.start_time.desc()
    ).limit(100).all() if teacher else []
    return render_template("teacher/history.html", sessions=sessions)
