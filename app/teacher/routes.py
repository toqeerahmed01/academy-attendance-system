"""Teacher portal: assigned classes, sessions, live attendance, and history."""

from datetime import date, datetime, time, timedelta

from flask import abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy.exc import IntegrityError

from app import db, utcnow
from app.attendance import close_expired_sessions, close_session, generate_unique_code
from app.models import (
    AttendanceRecord, AttendanceSession, Enrollment, Exam, HomeworkAssignment,
    ManualAttendanceSheet, StaffAttendance, Student, Subject, Teacher,
    TimetableEntry, User, log_action,
)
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
    enrollments = Enrollment.query.join(Student).join(User).filter(
        Enrollment.class_id.in_([item.id for item in classes])
    ).order_by(Enrollment.class_id, Enrollment.subject_id, User.name).all() if classes else []
    manual_options = []
    seen_pairs = set()
    for enrollment in enrollments:
        pair = (enrollment.class_id, enrollment.subject_id)
        if pair not in seen_pairs:
            manual_options.append(enrollment)
            seen_pairs.add(pair)
    class_subject_pairs = {(item.class_id, item.subject_id) for item in manual_options}
    active_sessions = AttendanceSession.query.filter_by(
        teacher_id=teacher.id, status="open"
    ).all() if teacher else []
    today = utcnow().date()
    attendance = StaffAttendance.query.filter_by(
        user_id=current_user.id, attendance_date=today,
    ).first()
    timetable_entries = TimetableEntry.query.filter_by(
        teacher_id=teacher.id, weekday=today.weekday(),
    ).order_by(TimetableEntry.start_time).all() if teacher else []
    upcoming_exams = Exam.query.filter(
        Exam.class_id.in_([item.id for item in classes]),
        Exam.exam_date >= today,
    ).order_by(Exam.exam_date, Exam.title).limit(5).all() if classes else []
    assignments = HomeworkAssignment.query.filter(
        *[
            (HomeworkAssignment.class_id == class_id)
            & (HomeworkAssignment.subject_id == subject_id)
            for class_id, subject_id in class_subject_pairs
        ],
    ).order_by(HomeworkAssignment.due_date, HomeworkAssignment.created_at.desc()).limit(5).all() if class_subject_pairs else []
    return render_template(
        "teacher/dashboard.html", classes=classes, sessions=active_sessions,
        manual_options=manual_options, today=today, attendance=attendance,
        timetable_entries=timetable_entries,
        upcoming_exams=upcoming_exams, assignments=assignments,
        assigned_student_count=len({item.student_id for item in enrollments}),
    )


@bp.post("/attendance/check-in")
@teacher_required
def check_in():
    today = utcnow().date()
    attendance = StaffAttendance.query.filter_by(
        user_id=current_user.id, attendance_date=today,
    ).first()
    if attendance:
        flash("Your attendance is already checked in for today.", "info")
        return redirect(url_for("teacher.dashboard"))
    db.session.add(StaffAttendance(
        user_id=current_user.id, attendance_date=today, check_in=utcnow(),
    ))
    log_action(current_user, "teacher checked in", today.isoformat())
    try:
        db.session.commit()
        flash("Your check-in has been recorded.", "success")
    except IntegrityError:
        db.session.rollback()
        flash("Your attendance was already recorded for today.", "info")
    return redirect(url_for("teacher.dashboard"))


@bp.post("/attendance/check-out")
@teacher_required
def check_out():
    today = utcnow().date()
    attendance = StaffAttendance.query.filter_by(
        user_id=current_user.id, attendance_date=today,
    ).first()
    if not attendance:
        flash("Check in before checking out.", "warning")
    elif attendance.check_out:
        flash("Your attendance is already checked out for today.", "info")
    else:
        attendance.check_out = utcnow()
        log_action(current_user, "teacher checked out", today.isoformat())
        db.session.commit()
        flash("Your check-out has been recorded.", "success")
    return redirect(url_for("teacher.dashboard"))


def _manual_roster(teacher, class_id, subject_id):
    academy_class = next(
        (item for item in teacher.classes if item.id == class_id), None
    ) if teacher else None
    if not academy_class:
        abort(403)
    subject = db.session.get(Subject, subject_id)
    if not subject:
        abort(404)
    enrollments = Enrollment.query.filter_by(
        class_id=class_id, subject_id=subject_id
    ).join(Student).join(User).order_by(User.name).all()
    if not enrollments:
        abort(404)
    return academy_class, subject, enrollments


@bp.route("/attendance/manual", methods=["GET", "POST"])
@teacher_required
def manual_attendance():
    if request.method == "GET":
        pair = request.args.get("class_subject", "")
        parts = pair.split(":")
        if len(parts) != 2 or not all(part.isdigit() for part in parts):
            flash("Choose an assigned class and subject for the manual roll call.", "danger")
            return redirect(url_for("teacher.dashboard"))
        class_id, subject_id = (int(part) for part in parts)
        date_value = request.args.get("attendance_date", "")
    else:
        class_id = request.form.get("class_id", type=int)
        subject_id = request.form.get("subject_id", type=int)
        date_value = request.form.get("attendance_date", "")
        if not class_id or not subject_id:
            abort(400)

    try:
        attendance_date = date.fromisoformat(date_value)
    except ValueError:
        flash("Choose a valid attendance date.", "danger")
        return redirect(url_for("teacher.dashboard"))
    if attendance_date > utcnow().date():
        flash("Manual attendance cannot be recorded for a future date.", "danger")
        return redirect(url_for("teacher.dashboard"))

    teacher = _teacher()
    academy_class, subject, enrollments = _manual_roster(teacher, class_id, subject_id)
    day_start = datetime.combine(attendance_date, time.min)
    day_end = day_start + timedelta(days=1)
    existing_session = AttendanceSession.query.filter(
        AttendanceSession.class_id == class_id,
        AttendanceSession.subject_id == subject_id,
        AttendanceSession.start_time < day_end,
        AttendanceSession.end_time > day_start,
    ).order_by(AttendanceSession.start_time.desc()).first()
    if existing_session:
        if existing_session.teacher_id != teacher.id:
            flash("Another teacher already opened an attendance session for this class and date.", "warning")
            return redirect(url_for("teacher.dashboard"))
        flash(
            "An attendance session already exists for this class and date. "
            "Use its roster below to mark students directly without a code.",
            "info",
        )
        return redirect(url_for("teacher.session_detail", session_id=existing_session.id))

    statuses = {
        enrollment.student_id: request.form.get(f"status_{enrollment.student_id}", "")
        for enrollment in enrollments
    }
    if request.method == "POST":
        invalid = [enrollment for enrollment in enrollments
                   if statuses[enrollment.student_id] not in ("present", "late", "absent")]
        if invalid:
            flash(f"Choose an attendance status for every student. Missing: {invalid[0].student.user.name}.", "danger")
            return render_template(
                "teacher/manual_attendance.html", academy_class=academy_class, subject=subject,
                enrollments=enrollments, attendance_date=attendance_date, statuses=statuses,
            )

        now = utcnow()
        session = AttendanceSession(
            class_id=class_id,
            subject_id=subject_id,
            teacher_id=teacher.id,
            code=generate_unique_code(),
            start_time=day_start,
            end_time=day_end,
            closed_at=now,
            status="closed",
        )
        db.session.add(session)
        db.session.flush()
        db.session.add(ManualAttendanceSheet(
            session_id=session.id,
            class_id=class_id,
            subject_id=subject_id,
            attendance_date=attendance_date,
            recorded_by_id=current_user.id,
        ))
        for enrollment in enrollments:
            db.session.add(AttendanceRecord(
                session_id=session.id,
                student_id=enrollment.student_id,
                status=statuses[enrollment.student_id],
                timestamp=now,
                edited_by=current_user.id,
                edit_reason="Manual teacher roll call",
            ))
        log_action(
            current_user, "recorded manual attendance",
            f"class={class_id}, subject={subject_id}, date={attendance_date.isoformat()}",
        )
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            duplicate = ManualAttendanceSheet.query.filter_by(
                class_id=class_id, subject_id=subject_id, attendance_date=attendance_date
            ).first()
            if duplicate:
                if duplicate.session.teacher_id != teacher.id:
                    flash("Another teacher already recorded attendance for this class and date.", "warning")
                    return redirect(url_for("teacher.dashboard"))
                flash("A manual roll call was saved for this class and date. You can update it from its roster.", "info")
                return redirect(url_for("teacher.session_detail", session_id=duplicate.session_id))
            raise
        flash("Manual attendance saved. Students did not need to enter a code.", "success")
        return redirect(url_for("teacher.session_detail", session_id=session.id))

    return render_template(
        "teacher/manual_attendance.html", academy_class=academy_class, subject=subject,
        enrollments=enrollments, attendance_date=attendance_date, statuses=statuses,
    )


@bp.route("/sessions/start", methods=["POST"])
@teacher_required
def start_session():
    teacher = _teacher()
    class_subject = request.form.get("class_subject", "")
    if class_subject:
        try:
            class_id, subject_id = (int(value) for value in class_subject.split(":", 1))
        except (TypeError, ValueError):
            flash("Choose an enrolled class and subject.", "danger")
            return redirect(url_for("teacher.dashboard"))
    else:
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
    enrollments = Enrollment.query.filter_by(
        class_id=session.class_id, subject_id=session.subject_id
    ).join(Student).join(User).order_by(User.name).all()
    records_by_student = {record.student_id: record for record in session.records}
    return render_template(
        "teacher/session.html", attendance_session=session, enrollments=enrollments,
        records_by_student=records_by_student,
    )


@bp.post("/sessions/<int:session_id>/attendance")
@teacher_required
def record_attendance(session_id):
    teacher = _teacher()
    session = AttendanceSession.query.filter_by(
        id=session_id, teacher_id=teacher.id if teacher else -1
    ).first_or_404()
    close_expired_sessions()
    db.session.commit()
    status = request.form.get("status", "")
    if status not in ("present", "late", "absent"):
        flash("Choose Present, Late, or Absent.", "danger")
        return redirect(url_for("teacher.session_detail", session_id=session.id))

    student_id = request.form.get("student_id", type=int)
    enrollment = Enrollment.query.filter_by(
        student_id=student_id or -1, class_id=session.class_id, subject_id=session.subject_id
    ).first()
    if not enrollment:
        abort(404)

    now = utcnow()
    record = AttendanceRecord.query.filter_by(
        session_id=session.id, student_id=student_id
    ).first()
    if record:
        record.status = status
        record.timestamp = now
        record.edited_by = current_user.id
        record.edit_reason = "Teacher manually marked attendance"
    else:
        record = AttendanceRecord(
            session_id=session.id, student_id=student_id, status=status, timestamp=now,
            edited_by=current_user.id, edit_reason="Teacher manually marked attendance",
        )
        db.session.add(record)
    log_action(
        current_user, "manually marked attendance",
        f"session={session.id}, student={student_id}, status={status}",
    )
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        record = AttendanceRecord.query.filter_by(
            session_id=session.id, student_id=student_id
        ).first()
        if not record:
            raise
        record.status = status
        record.timestamp = now
        record.edited_by = current_user.id
        record.edit_reason = "Teacher manually marked attendance"
        log_action(
            current_user, "manually marked attendance",
            f"session={session.id}, student={student_id}, status={status}",
        )
        db.session.commit()
    flash(f"{enrollment.student.user.name}'s attendance saved as {status}.", "success")
    return redirect(url_for("teacher.session_detail", session_id=session.id))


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
