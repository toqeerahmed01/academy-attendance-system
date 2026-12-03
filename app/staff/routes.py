"""Staff self-service, attendance, and task workflows."""

from datetime import date, datetime
from sqlalchemy.exc import IntegrityError

from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from app import db, utcnow
from app.models import (
    Announcement, Staff, StaffAttendance, StaffTask, Teacher, User, log_action,
)
from app.notifications import notify_users
from app.security import permission_required, staff_required
from app.staff import bp


@bp.get("/")
@staff_required
def dashboard():
    today = utcnow().date()
    attendance = StaffAttendance.query.filter_by(
        user_id=current_user.id, attendance_date=today,
    ).first()
    recent_attendance = StaffAttendance.query.filter_by(
        user_id=current_user.id,
    ).order_by(StaffAttendance.attendance_date.desc()).limit(7).all()
    tasks = StaffTask.query.filter_by(assigned_to_id=current_user.id).order_by(
        StaffTask.status, StaffTask.due_date, StaffTask.created_at.desc()
    ).limit(8).all()
    announcements = Announcement.query.filter(
        Announcement.is_published.is_(True),
        Announcement.audience.in_(("all", "staff")),
    ).order_by(Announcement.created_at.desc()).limit(5).all()
    staff_profile = Staff.query.filter_by(user_id=current_user.id).first()
    responsibilities = [
        grant.permission for grant in current_user.permissions if grant.allowed
    ]
    return render_template(
        "staff/dashboard.html", today=today, attendance=attendance,
        recent_attendance=recent_attendance, tasks=tasks,
        announcements=announcements, staff_profile=staff_profile,
        responsibilities=responsibilities,
    )


@bp.post("/attendance/check-in")
@staff_required
def check_in():
    today = utcnow().date()
    attendance = StaffAttendance.query.filter_by(
        user_id=current_user.id, attendance_date=today,
    ).first()
    if attendance:
        flash("Your attendance is already checked in for today.", "info")
        return redirect(url_for("staff.dashboard"))
    attendance = StaffAttendance(
        user_id=current_user.id, attendance_date=today, check_in=utcnow(),
    )
    db.session.add(attendance)
    log_action(current_user, "staff checked in", today.isoformat())
    try:
        db.session.commit()
        flash("Your check-in has been recorded.", "success")
    except IntegrityError:
        db.session.rollback()
        flash("Your attendance was already recorded for today.", "info")
    return redirect(url_for("staff.dashboard"))


@bp.post("/attendance/check-out")
@staff_required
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
        log_action(current_user, "staff checked out", today.isoformat())
        db.session.commit()
        flash("Your check-out has been recorded.", "success")
    return redirect(url_for("staff.dashboard"))


@bp.get("/attendance")
@permission_required("manage_staff")
def attendance():
    start_raw = request.args.get("start", "")
    end_raw = request.args.get("end", "")
    query = StaffAttendance.query.join(User)
    try:
        start = date.fromisoformat(start_raw) if start_raw else None
        end = date.fromisoformat(end_raw) if end_raw else None
    except ValueError:
        flash("Choose valid start and end dates.", "danger")
        return redirect(url_for("staff.attendance"))
    if start and end and start > end:
        flash("The start date must be on or before the end date.", "danger")
        return redirect(url_for("staff.attendance"))
    if start:
        query = query.filter(StaffAttendance.attendance_date >= start)
    if end:
        query = query.filter(StaffAttendance.attendance_date <= end)
    records = query.order_by(
        StaffAttendance.attendance_date.desc(), User.name,
    ).limit(250).all()
    return render_template(
        "staff/attendance.html", records=records,
        start=start_raw, end=end_raw,
    )


@bp.route("/teachers/attendance", methods=["GET", "POST"])
@permission_required("manage_teacher_attendance")
def teacher_attendance():
    date_raw = request.values.get("attendance_date", utcnow().date().isoformat())
    try:
        attendance_date = date.fromisoformat(date_raw)
    except ValueError:
        flash("Choose a valid attendance date.", "danger")
        return redirect(url_for("staff.teacher_attendance"))
    if attendance_date > utcnow().date():
        flash("Teacher attendance cannot be recorded for a future date.", "danger")
        return redirect(url_for("staff.teacher_attendance"))

    teachers = Teacher.query.join(User).filter(
        User.role == "teacher", User.is_active.is_(True),
    ).order_by(User.name).all()
    records = {
        record.user_id: record
        for record in StaffAttendance.query.filter_by(
            attendance_date=attendance_date,
        ).all()
    }

    if request.method == "POST":
        try:
            changed = 0
            for teacher in teachers:
                user_id = teacher.user_id
                check_in_raw = request.form.get(f"check_in_{user_id}", "").strip()
                check_out_raw = request.form.get(f"check_out_{user_id}", "").strip()
                if not check_in_raw and not check_out_raw:
                    continue
                record = records.get(user_id)
                if not record and not check_in_raw:
                    raise ValueError(f"Enter a check-in time for {teacher.user.name}.")
                check_in_time = (
                    datetime.strptime(check_in_raw, "%H:%M").time()
                    if check_in_raw else record.check_in.time()
                )
                check_out_time = (
                    datetime.strptime(check_out_raw, "%H:%M").time()
                    if check_out_raw else (record.check_out.time() if record and record.check_out else None)
                )
                check_in = datetime.combine(attendance_date, check_in_time)
                check_out = (
                    datetime.combine(attendance_date, check_out_time)
                    if check_out_time else None
                )
                if check_out and check_out <= check_in:
                    raise ValueError(f"Check-out must be later than check-in for {teacher.user.name}.")
                if record is None:
                    record = StaffAttendance(
                        user_id=user_id, attendance_date=attendance_date,
                        check_in=check_in,
                    )
                    db.session.add(record)
                    records[user_id] = record
                    action = "recorded teacher attendance"
                else:
                    action = "corrected teacher attendance"
                    record.check_in = check_in
                record.check_out = check_out
                log_action(
                    current_user, action,
                    f"teacher={teacher.user.name}; date={attendance_date.isoformat()}; "
                    f"check_in={check_in.strftime('%H:%M')}; "
                    f"check_out={check_out.strftime('%H:%M') if check_out else 'open'}",
                )
                changed += 1
            db.session.commit()
            flash(
                f"Attendance saved for {changed} teacher{'s' if changed != 1 else ''}.",
                "success",
            )
            return redirect(url_for(
                "staff.teacher_attendance", attendance_date=attendance_date.isoformat(),
            ))
        except ValueError as error:
            db.session.rollback()
            flash(str(error), "danger")
        except IntegrityError:
            db.session.rollback()
            flash("Attendance changed in another request. Reload the date and try again.", "warning")

    return render_template(
        "staff/teacher_attendance.html", teachers=teachers, records=records,
        attendance_date=attendance_date, today=utcnow().date(),
    )


@bp.route("/tasks", methods=["GET", "POST"])
@login_required
def tasks():
    if current_user.must_change_password:
        return redirect(url_for("auth.change_password"))
    if current_user.role not in ("admin", "staff"):
        abort(403)
    can_manage = current_user.role == "admin" or current_user.has_permission("manage_staff")
    if request.method == "POST":
        if not can_manage:
            abort(403)
        assignee = User.query.filter_by(
            id=request.form.get("assigned_to_id", type=int),
            role="staff", is_active=True,
        ).first()
        title = request.form.get("title", "").strip()
        description = request.form.get("description", "").strip()
        due_date_raw = request.form.get("due_date", "")
        try:
            due_date = date.fromisoformat(due_date_raw) if due_date_raw else None
        except ValueError:
            due_date = None
            flash("Choose a valid task due date.", "danger")
        if (
            not title or len(title) > 160
            or not description or len(description) > 2000
        ):
            flash("Enter a task title and description within the length limits.", "danger")
        elif not assignee:
            flash("Choose an active staff member for this task.", "danger")
        elif due_date_raw and due_date is None:
            pass
        else:
            task = StaffTask(
                assigned_to=assignee, assigned_by=current_user, title=title,
                description=description, due_date=due_date,
            )
            db.session.add(task)
            db.session.flush()
            notify_users(
                [assignee.id], "staff_tasks", f"staff-task-{task.id}",
                "A new task was assigned",
                f"{title}{' · due ' + due_date.isoformat() if due_date else ''}",
                url_for("staff.tasks"),
            )
            log_action(current_user, "assigned staff task", f"task={task.id}; staff={assignee.id}")
            db.session.commit()
            flash("Task assigned.", "success")
            return redirect(url_for("staff.tasks"))

    if can_manage:
        task_items = StaffTask.query.join(
            User, User.id == StaffTask.assigned_to_id,
        ).order_by(StaffTask.status, StaffTask.due_date, StaffTask.created_at.desc()).all()
        staff_users = User.query.filter_by(role="staff", is_active=True).order_by(User.name).all()
    else:
        task_items = StaffTask.query.filter_by(assigned_to_id=current_user.id).order_by(
            StaffTask.status, StaffTask.due_date, StaffTask.created_at.desc(),
        ).all()
        staff_users = []
    return render_template(
        "staff/tasks.html", tasks=task_items, staff_users=staff_users,
        can_manage=can_manage,
    )


@bp.post("/tasks/<int:task_id>/status")
@login_required
def update_task_status(task_id):
    if current_user.must_change_password:
        return redirect(url_for("auth.change_password"))
    task = db.session.get(StaffTask, task_id)
    if task is None:
        abort(404)
    can_manage = current_user.role == "admin" or (
        current_user.role == "staff" and current_user.has_permission("manage_staff")
    )
    if not can_manage and (
        current_user.role != "staff" or task.assigned_to_id != current_user.id
    ):
        abort(403)
    status = request.form.get("status", "")
    if status not in ("pending", "in_progress", "completed"):
        abort(400)
    task.status = status
    log_action(current_user, "updated staff task", f"task={task.id}; status={status}")
    db.session.commit()
    flash("Task status updated.", "success")
    return redirect(url_for("staff.tasks"))
