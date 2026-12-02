"""Student portal for code submission and personal attendance history."""

from flask import flash, redirect, render_template, request, url_for
from flask_login import current_user
from calendar import monthcalendar
from datetime import date
from sqlalchemy import or_

from app import db
from app.attendance import close_expired_sessions, submit_code
from app.models import AttendanceRecord, AttendanceSession, Exam, Student, TimetableEntry
from app.security import student_required
from app.student import bp


def _student():
    return Student.query.filter_by(user_id=current_user.id).first()


@bp.route("/")
@student_required
def dashboard():
    close_expired_sessions()
    db.session.commit()
    student = _student()
    sessions = []
    enrollments = student.enrollments if student else []
    upcoming_exams = []
    timetable_entries = []
    if student:
        enrolled = {(item.class_id, item.subject_id) for item in student.enrollments}
        enrollment_filters = [
            (Exam.class_id == class_id) & (Exam.subject_id == subject_id)
            for class_id, subject_id in enrolled
        ]
        if enrollment_filters:
            upcoming_exams = Exam.query.filter(
                or_(*enrollment_filters), Exam.exam_date >= date.today()
            ).order_by(Exam.exam_date, Exam.title).limit(5).all()
            timetable_filters = [
                (TimetableEntry.class_id == class_id) & (TimetableEntry.subject_id == subject_id)
                for class_id, subject_id in enrolled
            ]
            timetable_entries = TimetableEntry.query.filter(
                or_(*timetable_filters)
            ).order_by(TimetableEntry.weekday, TimetableEntry.start_time).all()
        sessions = [
            session for session in AttendanceSession.query.filter_by(status="open").all()
            if (session.class_id, session.subject_id) in enrolled
        ]
    records = AttendanceRecord.query.filter_by(student_id=student.id).order_by(
        AttendanceRecord.id.desc()
    ).limit(100).all() if student else []
    subject_totals = {}
    if student:
        for record in AttendanceRecord.query.filter_by(student_id=student.id).all():
            subject_name = record.session.subject.name
            totals = subject_totals.setdefault(subject_name, [0, 0])
            totals[1] += 1
            totals[0] += record.status in ("present", "late")
    current_month = date.today()
    month_days = monthcalendar(current_month.year, current_month.month)
    calendar_records = {}
    if student:
        for record in AttendanceRecord.query.filter_by(student_id=student.id).all():
            record_date = record.session.start_time.date()
            if record_date.year == current_month.year and record_date.month == current_month.month:
                calendar_records.setdefault(record_date.day, []).append(record.status)
    return render_template("student/dashboard.html", student=student, sessions=sessions,
                           records=records, subject_totals=subject_totals, month_days=month_days,
                           calendar_records=calendar_records, current_month=current_month,
                           enrollments=enrollments, upcoming_exams=upcoming_exams,
                           timetable_entries=timetable_entries)


@bp.route("/submit", methods=["POST"])
@student_required
def submit():
    code = request.form.get("code", "").strip()
    if len(code) != 6 or not code.isdigit():
        flash("Enter the six-digit code shown by your teacher.", "danger")
    else:
        _record, message, category = submit_code(
            current_user, code, request.remote_addr
        )
        flash(message, category)
    return redirect(url_for("student.dashboard"))


@bp.route("/history")
@student_required
def history():
    student = _student()
    records = AttendanceRecord.query.filter_by(student_id=student.id).order_by(
        AttendanceRecord.id.desc()
    ).all() if student else []
    return render_template("student/history.html", records=records)
