"""Attendance code generation, verification, expiry, and session closure."""

import ipaddress
import secrets
from datetime import timedelta

from flask import current_app
from sqlalchemy.exc import IntegrityError

from app import db, utcnow
from app.models import (
    AttendanceAttempt,
    AttendanceRecord,
    AttendanceSession,
    Enrollment,
)


def generate_code():
    """Return a cryptographically secure, zero-padded six-digit code."""
    return f"{secrets.randbelow(1_000_000):06d}"


def generate_unique_code():
    """Choose a code not currently used by any open attendance session."""
    for _ in range(100):
        code = generate_code()
        if not AttendanceSession.query.filter_by(code=code, status="open").first():
            return code
    raise RuntimeError("Unable to allocate a unique attendance code; try again.")


def close_session(session, actor=None):
    """Close a session once and mark every enrolled non-attendee absent."""
    if session.status == "closed":
        return
    enrolled = Enrollment.query.filter_by(
        class_id=session.class_id, subject_id=session.subject_id
    ).all()
    existing = {record.student_id for record in session.records}
    for enrollment in enrolled:
        if enrollment.student_id not in existing:
            db.session.add(
                AttendanceRecord(
                    session_id=session.id,
                    student_id=enrollment.student_id,
                    status="absent",
                )
            )
    session.status = "closed"
    session.closed_at = utcnow()


def close_expired_sessions():
    """Close expired open sessions; caller controls transaction commit."""
    now = utcnow()
    for session in AttendanceSession.query.filter_by(status="open").filter(
        AttendanceSession.end_time <= now
    ).all():
        close_session(session)


def submit_code(user, code, ip_address=None):
    """Verify one student's code submission; return (record, message, category)."""
    from app.models import Student

    close_expired_sessions()
    db.session.commit()
    now = utcnow()
    attempt = AttendanceAttempt.query.filter_by(user_id=user.id).first()
    if attempt and attempt.locked_until and attempt.locked_until > now:
        return None, "Too many incorrect codes. Try again after the lockout.", "danger"

    student = Student.query.filter_by(user_id=user.id).first()
    session = AttendanceSession.query.filter_by(code=code, status="open").first()
    if not session or session.end_time <= now:
        if attempt is None:
            attempt = AttendanceAttempt(user_id=user.id, failures=0)
            db.session.add(attempt)
        attempt.failures += 1
        if attempt.failures >= current_app.config["FAILED_ATTEMPTS"]:
            attempt.failures = 0
            attempt.locked_until = now + timedelta(minutes=current_app.config["ATTEMPT_LOCK_MINUTES"])
        db.session.commit()
        return None, "That code is incorrect, expired, or its session is closed.", "danger"

    enrolled = Enrollment.query.filter_by(
        student_id=student.id if student else -1,
        class_id=session.class_id,
        subject_id=session.subject_id,
    ).first()
    if not student or not enrolled:
        return None, "This session is not for one of your enrolled classes.", "danger"
    if AttendanceRecord.query.filter_by(session_id=session.id, student_id=student.id).first():
        return None, "Your attendance has already been recorded for this session.", "warning"

    late_after = current_app.config["LATE_AFTER_MINUTES"]
    status = "late" if now > session.start_time + timedelta(minutes=late_after) else "present"
    subnet = current_app.config.get("ACADEMY_LAN_SUBNET")
    ip_flagged = bool(
        subnet and ip_address and ipaddress.ip_address(ip_address) not in ipaddress.ip_network(subnet, strict=False)
    )
    record = AttendanceRecord(
        session_id=session.id,
        student_id=student.id,
        status=status,
        timestamp=now,
        ip_address=ip_address,
        ip_flagged=ip_flagged,
    )
    db.session.add(record)
    if attempt:
        attempt.failures = 0
        attempt.locked_until = None
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        existing = AttendanceRecord.query.filter_by(session_id=session.id, student_id=student.id).first()
        if existing:
            return None, "Your attendance has already been recorded for this session.", "warning"
        raise
    message = f"Attendance recorded as {status}."
    if ip_flagged:
        message += " Your device appears to be outside the configured academy network."
    return record, message, "warning" if ip_flagged else "success"
