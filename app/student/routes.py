"""Student portal for code submission and personal attendance history."""

from flask import flash, redirect, render_template, request, url_for
from flask_login import current_user
from calendar import monthcalendar
from datetime import date, timedelta
from decimal import Decimal
from sqlalchemy import or_

from app import db, utcnow
from app.attendance import close_expired_sessions, submit_code
from app.fee_billing import generate_due_fee_plan_invoices, invoice_totals
from app.models import (
    Announcement, AttendanceRecord, AttendanceSession, Exam, ExamResult,
    FeeInvoice, HomeworkAssignment, LearningMaterial, Student, TimetableEntry,
)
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
    fee_invoices = []
    fee_balance_totals = {}
    fee_reminder = None
    fee_reminder_days = None
    results = []
    assignments = []
    materials = []
    announcements = Announcement.query.filter(
        Announcement.is_published.is_(True),
        Announcement.audience.in_(("all", "student")),
    ).order_by(Announcement.created_at.desc()).limit(5).all()
    if student:
        generate_due_fee_plan_invoices(student_ids=[student.id])
        db.session.commit()
        fee_invoices = FeeInvoice.query.filter_by(student_id=student.id).order_by(
            FeeInvoice.due_date, FeeInvoice.created_at.desc()
        ).all()
        reminder_limit = utcnow().date() + timedelta(days=7)
        for invoice in fee_invoices:
            paid, _pending, _available = invoice_totals(invoice)
            balance = max(invoice.amount - paid, Decimal("0.00"))
            if balance:
                fee_balance_totals[invoice.currency] = (
                    fee_balance_totals.get(invoice.currency, Decimal("0.00")) + balance
                )
            if balance and invoice.due_date and invoice.due_date <= reminder_limit:
                if fee_reminder is None or invoice.due_date < fee_reminder.due_date:
                    fee_reminder = invoice
        if fee_reminder:
            fee_reminder_days = (fee_reminder.due_date - utcnow().date()).days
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
            assignment_filters = [
                (HomeworkAssignment.class_id == class_id)
                & (HomeworkAssignment.subject_id == subject_id)
                for class_id, subject_id in enrolled
            ]
            assignments = HomeworkAssignment.query.filter(
                or_(*assignment_filters),
            ).order_by(
                HomeworkAssignment.due_date, HomeworkAssignment.created_at.desc(),
            ).limit(5).all()
            material_filters = [
                (LearningMaterial.class_id == class_id)
                & (LearningMaterial.subject_id == subject_id)
                for class_id, subject_id in enrolled
            ]
            materials = LearningMaterial.query.filter(
                or_(*material_filters),
            ).order_by(LearningMaterial.created_at.desc()).limit(5).all()
        results = ExamResult.query.filter_by(student_id=student.id).order_by(
            ExamResult.updated_at.desc(),
        ).limit(5).all()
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
                           timetable_entries=timetable_entries, fee_balance_totals=fee_balance_totals,
                           fee_reminder=fee_reminder, fee_reminder_days=fee_reminder_days,
                           results=results, assignments=assignments, materials=materials,
                           announcements=announcements)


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
