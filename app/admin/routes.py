"""Administrative dashboards, data maintenance, permissions, and reports."""

import csv
import io
import json
import os
import sqlite3
import tempfile
from datetime import date, datetime, time, timedelta

from flask import (
    abort, current_app, flash, make_response, redirect, render_template, request,
    send_file, send_from_directory, url_for,
)
from flask_login import current_user, login_required
from email_validator import EmailNotValidError, validate_email
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app import db, utcnow
from app.image_uploads import image_path, remove_image, save_image_upload
from app.models import (
    AcademyClass, Announcement, AttendanceRecord, AttendanceSession, AuditLog, Batch,
    Enrollment, Exam, FeeInvoice, Permission, Setting, Staff, Student, Subject, Teacher, User,
    UserPermission, UserProfile, log_action,
)
from app.permissions import PERMISSIONS
from app.security import admin_required, permission_required
from app.theme import (
    DEFAULT_ACCENT_COLOR, DEFAULT_PRIMARY_COLOR, normalize_hex_color, safe_hex_color,
)
from app.admin import bp

BACKUP_FORMAT = "academy-attendance-backup"

SCHEMAS = {
    "students": ("Students", [("name", "Name"), ("username", "Username"), ("password", "Temporary password"),
        ("email", "Email"), ("roll_no", "Roll number"), ("batch_id", "Batch ID"), ("phone", "Phone"), ("guardian", "Guardian")]),
    "teachers": ("Teachers", [("name", "Name"), ("username", "Username"), ("password", "Temporary password"),
        ("email", "Email"), ("phone", "Phone"), ("class_ids", "Assigned classes")]),
    "staff": ("Staff", [("name", "Name"), ("username", "Username"), ("password", "Temporary password"),
        ("email", "Email"), ("title", "Job title")]),
    "classes": ("Classes", [("name", "Name"), ("code", "Code")]),
    "subjects": ("Subjects", [("name", "Name"), ("code", "Code")]),
    "batches": ("Batches", [("name", "Name"), ("time_label", "Timing")]),
    "enrollments": ("Enrollments", [("student_id", "Student ID"), ("class_id", "Class ID"), ("subject_id", "Subject ID")]),
}
SINGULAR = {
    "students": "Student",
    "teachers": "Teacher",
    "staff": "Staff",
    "classes": "Class",
    "subjects": "Subject",
    "batches": "Batch",
    "enrollments": "Enrollment",
}


def _require(permission):
    if current_user.role != "admin" and (
        current_user.role != "staff" or not current_user.has_permission(permission)
    ):
        abort(403)


def _entries(entity):
    return {
        "students": Student.query,
        "teachers": Teacher.query,
        "staff": Staff.query,
        "classes": AcademyClass.query,
        "subjects": Subject.query,
        "batches": Batch.query,
        "enrollments": Enrollment.query,
    }[entity]


def _label(entity, item):
    if entity in ("students", "teachers"):
        return item.user.name
    if entity == "staff":
        return f"{item.user.name} — {item.title}" if item.title else item.user.name
    if entity == "enrollments":
        return f"{item.student.roll_no} — {item.academy_class.name} — {item.subject.name}"
    return item.name


def _logo_path(filename):
    return image_path(current_app.config["ACADEMY_UPLOAD_FOLDER"], filename)


def _save_setting(key, value):
    setting = Setting.query.filter_by(key=key).first()
    if setting is None:
        db.session.add(Setting(key=key, value=value))
    else:
        setting.value = value


@bp.get("/branding/logo/<filename>")
def academy_logo(filename):
    if not _logo_path(filename) or Setting.get_value("academy_logo") != filename:
        abort(404)
    return send_from_directory(
        current_app.config["ACADEMY_UPLOAD_FOLDER"], filename, max_age=3600,
    )


@bp.route("/settings/branding", methods=["GET", "POST"])
@admin_required
def branding_settings():
    current_name = Setting.get_value("academy_name", current_app.config["ACADEMY_NAME"])
    current_logo = Setting.get_value("academy_logo", "")
    default_primary = safe_hex_color(
        current_app.config.get("ACADEMY_PRIMARY_COLOR"), DEFAULT_PRIMARY_COLOR
    )
    default_accent = safe_hex_color(
        current_app.config.get("ACADEMY_ACCENT_COLOR"), DEFAULT_ACCENT_COLOR
    )
    current_primary = safe_hex_color(
        Setting.get_value("academy_primary_color", default_primary), default_primary
    )
    current_accent = safe_hex_color(
        Setting.get_value("academy_accent_color", default_accent), default_accent
    )

    if request.method == "POST":
        name = request.form.get("academy_name", "").strip()
        upload = request.files.get("logo")
        has_upload = bool(upload and upload.filename)
        remove_logo = request.form.get("remove_logo") == "on"
        try:
            primary_color = normalize_hex_color(
                request.form.get("academy_primary_color", current_primary)
            )
            accent_color = normalize_hex_color(
                request.form.get("academy_accent_color", current_accent)
            )
        except ValueError as error:
            flash(str(error), "danger")
            return render_template(
                "admin/branding.html", academy_name_value=name or current_name,
                current_logo=current_logo, primary_color=current_primary,
                accent_color=current_accent,
            )

        if not name or len(name) > 120:
            flash("Enter an academy name of 1 to 120 characters.", "danger")
            return render_template(
                "admin/branding.html", academy_name_value=name, current_logo=current_logo,
                primary_color=primary_color, accent_color=accent_color,
            )
        elif has_upload and remove_logo:
            flash("Choose a new logo or remove the current logo, not both.", "danger")
            return render_template(
                "admin/branding.html", academy_name_value=name, current_logo=current_logo,
                primary_color=primary_color, accent_color=accent_color,
            )

        try:
            new_logo = save_image_upload(
                upload, current_app.config["ACADEMY_UPLOAD_FOLDER"]
            ) if has_upload else None
        except ValueError as error:
            flash(str(error), "danger")
            return render_template(
                "admin/branding.html", academy_name_value=name, current_logo=current_logo,
                primary_color=primary_color, accent_color=accent_color,
            )
        except OSError:
            current_app.logger.exception("Could not save the uploaded academy logo.")
            flash("The logo could not be saved. Check the upload folder permissions.", "danger")
            return render_template(
                "admin/branding.html", academy_name_value=name, current_logo=current_logo,
                primary_color=primary_color, accent_color=accent_color,
            ), 500

        logo_value = new_logo if has_upload else ("" if remove_logo else current_logo)
        try:
            _save_setting("academy_name", name)
            _save_setting("academy_primary_color", primary_color)
            _save_setting("academy_accent_color", accent_color)
            if has_upload or remove_logo:
                _save_setting("academy_logo", logo_value)
            log_action(current_user, "updated academy branding", name)
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            remove_image(current_app.config["ACADEMY_UPLOAD_FOLDER"], new_logo)
            raise

        if current_logo and current_logo != logo_value:
            remove_image(current_app.config["ACADEMY_UPLOAD_FOLDER"], current_logo)
        flash("Academy branding and portal colors updated.", "success")
        return redirect(url_for("admin.branding_settings"))

    return render_template(
        "admin/branding.html", academy_name_value=current_name, current_logo=current_logo,
        primary_color=current_primary, accent_color=current_accent,
    )


def _mysql_backup():
    """Serialize a consistent logical backup for the configured SQL database."""
    data = {
        "format": BACKUP_FORMAT,
        "version": 1,
        "tables": {},
    }
    for table in db.metadata.sorted_tables:
        rows = db.session.execute(table.select()).mappings()
        data["tables"][table.name] = [dict(row) for row in rows]
    output = io.BytesIO(json.dumps(
        data,
        default=lambda value: value.isoformat() if hasattr(value, "isoformat") else str(value),
    ).encode("utf-8"))
    output.seek(0)
    return output


def _decode_backup_value(column, value):
    if value is None or isinstance(value, bool):
        return value
    if isinstance(column.type, db.DateTime):
        return datetime.fromisoformat(value)
    if isinstance(column.type, db.Date):
        return date.fromisoformat(value)
    if isinstance(column.type, db.Time):
        return time.fromisoformat(value)
    if isinstance(column.type, db.Boolean):
        if value not in (0, 1, "0", "1", True, False):
            raise ValueError(f"Invalid boolean value for {column.name}.")
        return bool(int(value))
    return value


def _restore_mysql_backup(file_storage):
    """Validate a logical backup and atomically replace rows in dependency order."""
    payload = json.load(file_storage.stream)
    if not isinstance(payload, dict):
        raise ValueError("The uploaded file is not a valid attendance backup.")
    tables = payload.get("tables")
    expected_tables = set(db.metadata.tables)
    if (
        payload.get("format") != BACKUP_FORMAT
        or payload.get("version") != 1
        or not isinstance(tables, dict)
        or not set(tables).issubset(expected_tables)
        or not {"user", "attendance_session", "attendance_record"}.issubset(tables)
    ):
        raise ValueError("The uploaded file is not a compatible attendance database backup.")

    decoded_rows = {}
    for table in db.metadata.sorted_tables:
        rows = tables.get(table.name, [])
        if not isinstance(rows, list):
            raise ValueError(f"Invalid rows for table {table.name}.")
        columns = {column.name: column for column in table.columns}
        decoded_rows[table.name] = []
        for row in rows:
            if not isinstance(row, dict) or not set(row).issubset(columns):
                raise ValueError(f"Invalid columns in table {table.name}.")
            decoded_rows[table.name].append({
                key: _decode_backup_value(columns[key], value) for key, value in row.items()
            })

    db.session.remove()
    try:
        for table in reversed(db.metadata.sorted_tables):
            db.session.execute(table.delete())
        for table in db.metadata.sorted_tables:
            if decoded_rows[table.name]:
                db.session.execute(table.insert(), decoded_rows[table.name])
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        raise


@bp.get("/")
@permission_required("view_reports")
def dashboard():
    from sqlalchemy import func

    today = utcnow().date()
    students, teachers, classes = Student.query.count(), Teacher.query.count(), AcademyClass.query.count()
    records = AttendanceRecord.query.join(AttendanceSession).filter(
        func.date(AttendanceSession.start_time) == today.isoformat()
    ).all()
    attended = sum(record.status in ("present", "late") for record in records)
    percentage = round(attended * 100 / len(records), 1) if records else 0
    can_manage_finance = current_user.role == "admin" or current_user.has_permission("manage_finance")
    can_manage_exams = current_user.role == "admin" or current_user.has_permission("manage_exams")
    can_manage_parents = current_user.role == "admin" or current_user.has_permission("manage_parents")
    return render_template("admin/dashboard.html", students=students, teachers=teachers,
                           classes=classes, percentage=percentage, attendance_count=len(records),
                           today_label=today.strftime("%A, %B %d, %Y"),
                           invoice_count=FeeInvoice.query.count() if can_manage_finance else None,
                           exam_count=Exam.query.count() if can_manage_exams else None,
                           parent_count=User.query.filter_by(role="parent").count() if can_manage_parents else None,
                           announcement_count=Announcement.query.count()
                           if current_user.role == "admin" or current_user.has_permission("manage_announcements")
                           else None)


@bp.route("/manage/<entity>", methods=["GET", "POST"])
@login_required
def manage(entity):
    if current_user.must_change_password:
        return redirect(url_for("auth.change_password"))
    if entity not in SCHEMAS:
        abort(404)
    _require({"students": "manage_students", "teachers": "manage_teachers",
              "staff": "manage_staff"}.get(entity, "manage_classes"))
    title, fields = SCHEMAS[entity]
    item_id = request.args.get("edit", type=int)
    item = _entries(entity).filter_by(id=item_id).first() if item_id else None
    if item_id and item is None:
        abort(404)
    profile_image_upload = request.files.get("profile_image")
    saved_profile_image = None
    old_profile_image = (
        item.user.profile.image_filename
        if item and entity in ("students", "teachers", "staff") and item.user.profile
        else None
    )

    if request.method == "POST":
        creating = item is None
        try:
            if entity in ("students", "teachers", "staff"):
                has_profile_image = bool(profile_image_upload and profile_image_upload.filename)
                remove_profile_image = request.form.get("remove_profile_image") == "on"
                if has_profile_image and remove_profile_image:
                    raise ValueError("Choose a new profile image or remove the current image, not both.")
                name = request.form.get("name", "").strip()
                username = request.form.get("username", "").strip()
                password = request.form.get("password", "")
                if not name or not username or (creating and len(password) < 10):
                    raise ValueError("Name, username, and a 10-character temporary password are required.")
                if len(name) > 120 or len(username) > 64:
                    raise ValueError("Name or username is too long.")
                user = item.user if item else User(
                    role={"students": "student", "teachers": "teacher", "staff": "staff"}[entity]
                )
                user.name, user.username = name, username
                email = request.form.get("email", "").strip()
                try:
                    user.email = validate_email(email, check_deliverability=False).normalized if email else None
                except EmailNotValidError as error:
                    raise ValueError(f"Invalid email address: {error}") from error
                if password and not creating:
                    if len(password) < 10:
                        raise ValueError("Temporary password must contain at least 10 characters.")
                    user.set_password(password)
                    user.must_change_password = True
                if creating:
                    user.set_password(password)
                    user.must_change_password = True
                    db.session.add(user)
                    db.session.flush()
                if entity == "students":
                    profile = item or Student(user_id=user.id)
                    profile.roll_no = request.form.get("roll_no", "").strip()
                    if not profile.roll_no or len(profile.roll_no) > 40:
                        raise ValueError("Enter a roll number of at most 40 characters.")
                    profile.batch_id = request.form.get("batch_id", type=int) or None
                    profile.phone = request.form.get("phone", "").strip()
                    profile.guardian = request.form.get("guardian", "").strip()
                    db.session.add(profile)
                elif entity == "teachers":
                    profile = item or Teacher(user_id=user.id)
                    profile.phone = request.form.get("phone", "").strip()
                    class_tokens = request.form.getlist("class_ids")
                    if len(class_tokens) == 1 and "," in class_tokens[0]:
                        class_tokens = class_tokens[0].split(",")
                    class_tokens = [value.strip() for value in class_tokens if value.strip()]
                    if any(not value.isdigit() for value in class_tokens):
                        raise ValueError("Choose valid classes for this teacher.")
                    ids = {int(value) for value in class_tokens}
                    assigned_classes = AcademyClass.query.filter(AcademyClass.id.in_(ids)).all() if ids else []
                    if len(assigned_classes) != len(ids):
                        raise ValueError("One or more assigned class IDs do not exist.")
                    profile.classes = assigned_classes
                    db.session.add(profile)
                else:
                    profile = item or Staff(user_id=user.id)
                    profile.title = request.form.get("title", "").strip()
                    db.session.add(profile)
                if has_profile_image:
                    saved_profile_image = save_image_upload(
                        profile_image_upload,
                        current_app.config["ACADEMY_PROFILE_UPLOAD_FOLDER"],
                        "profile-",
                    )
                    user_profile = user.profile or UserProfile(user=user)
                    user_profile.image_filename = saved_profile_image
                    db.session.add(user_profile)
                elif remove_profile_image and user.profile:
                    db.session.delete(user.profile)
            elif entity == "classes":
                item = item or AcademyClass()
                item.name = request.form.get("name", "").strip()
                if not item.name:
                    raise ValueError("Class name is required.")
                item.code = request.form.get("code", "").strip() or None
                db.session.add(item)
            elif entity == "subjects":
                item = item or Subject()
                item.name = request.form.get("name", "").strip()
                if not item.name:
                    raise ValueError("Subject name is required.")
                item.code = request.form.get("code", "").strip() or None
                db.session.add(item)
            elif entity == "batches":
                item = item or Batch()
                item.name = request.form.get("name", "").strip()
                if not item.name:
                    raise ValueError("Batch name is required.")
                item.time_label = request.form.get("time_label", "").strip()
                db.session.add(item)
            else:
                item = item or Enrollment()
                item.student_id = request.form.get("student_id", type=int)
                item.class_id = request.form.get("class_id", type=int)
                item.subject_id = request.form.get("subject_id", type=int)
                if not item.student_id or not item.class_id or not item.subject_id:
                    raise ValueError("Student, class, and subject IDs are required.")
                db.session.add(item)
            description = username if entity in ("students", "teachers", "staff") else str(item_id or item.id)
            log_action(current_user, f"{'created' if creating else 'updated'} {entity}", description)
            db.session.commit()
            if old_profile_image and old_profile_image != saved_profile_image:
                remove_image(
                    current_app.config["ACADEMY_PROFILE_UPLOAD_FOLDER"], old_profile_image, "profile-"
                )
            flash(f"{SINGULAR[entity]} {'created' if creating else 'updated'}.", "success")
            return redirect(url_for("admin.manage", entity=entity))
        except ValueError as error:
            db.session.rollback()
            remove_image(
                current_app.config["ACADEMY_PROFILE_UPLOAD_FOLDER"], saved_profile_image, "profile-"
            )
            flash(str(error), "danger")
        except IntegrityError:
            db.session.rollback()
            remove_image(
                current_app.config["ACADEMY_PROFILE_UPLOAD_FOLDER"], saved_profile_image, "profile-"
            )
            flash("That value conflicts with an existing record or a related record prevents the change.", "danger")
        except OSError:
            db.session.rollback()
            remove_image(
                current_app.config["ACADEMY_PROFILE_UPLOAD_FOLDER"], saved_profile_image, "profile-"
            )
            current_app.logger.exception("Could not save the uploaded profile image.")
            flash("The profile image could not be saved. Check the upload folder permissions.", "danger")
        except SQLAlchemyError:
            db.session.rollback()
            remove_image(
                current_app.config["ACADEMY_PROFILE_UPLOAD_FOLDER"], saved_profile_image, "profile-"
            )
            raise

    query = _entries(entity)
    search = request.args.get("q", "").strip()
    sort = request.args.get("sort", "id")
    if entity in ("students", "teachers", "staff") and (search or sort == "name"):
        query = query.join(User)
    if search:
        if entity in ("students", "teachers", "staff"):
            query = query.filter(or_(User.name.ilike(f"%{search}%"), User.username.ilike(f"%{search}%")))
        elif entity == "enrollments":
            query = query.join(Student).filter(Student.roll_no.ilike(f"%{search}%"))
        else:
            query = query.filter(getattr({"classes": AcademyClass, "subjects": Subject, "batches": Batch}[entity],
                                         "name").ilike(f"%{search}%"))
    if sort == "name":
        if entity in ("students", "teachers", "staff"):
            query = query.order_by(User.name.asc())
        elif entity == "enrollments":
            query = query.join(Student).order_by(Student.roll_no.asc())
        else:
            entity_class = query.column_descriptions[0]["entity"]
            query = query.order_by(entity_class.name.asc())
    else:
        entity_class = query.column_descriptions[0]["entity"]
        query = query.order_by(entity_class.id.desc())
    pagination = query.paginate(page=request.args.get("page", 1, type=int), per_page=20, error_out=False)
    return render_template("admin/manage.html", entity=entity, title=title, fields=fields,
                           item=item, pagination=pagination, search=search, sort=sort, label_func=_label,
                           singular=SINGULAR[entity],
                           batches=Batch.query.order_by(Batch.name).all(),
                           classes=AcademyClass.query.order_by(AcademyClass.name).all())


@bp.post("/manage/<entity>/<int:item_id>/delete")
@login_required
def delete_item(entity, item_id):
    if current_user.must_change_password:
        return redirect(url_for("auth.change_password"))
    if entity not in SCHEMAS:
        abort(404)
    _require({"students": "manage_students", "teachers": "manage_teachers",
              "staff": "manage_staff"}.get(entity, "manage_classes"))
    item = _entries(entity).filter_by(id=item_id).first_or_404()
    profile_image_filename = None
    try:
        if entity in ("students", "teachers", "staff"):
            user = item.user
            profile_image_filename = user.profile.image_filename if user.profile else None
            db.session.delete(item)
            db.session.delete(user)
        else:
            db.session.delete(item)
        log_action(current_user, f"deleted {entity}", str(item_id))
        db.session.commit()
        remove_image(
            current_app.config["ACADEMY_PROFILE_UPLOAD_FOLDER"], profile_image_filename, "profile-"
        )
        flash("Record deleted.", "success")
    except IntegrityError:
        db.session.rollback()
        flash("This record is in use and cannot be deleted.", "danger")
    return redirect(url_for("admin.manage", entity=entity))


@bp.route("/users/<int:user_id>/security", methods=["POST"])
@admin_required
def user_security(user_id):
    user = db.session.get(User, user_id)
    if user is None:
        abort(404)
    entity = {"student": "students", "teacher": "teachers", "staff": "staff"}.get(user.role)
    return_url = url_for("admin.manage", entity=entity) if entity else url_for("admin.dashboard")
    action = request.form.get("action")
    if action == "toggle":
        user.is_active = not user.is_active
        log_action(current_user, "changed account active state", f"user={user.username}, active={user.is_active}")
    elif action == "reset":
        password = request.form.get("password", "")
        if len(password) < 10:
            flash("Temporary password must contain at least 10 characters.", "danger")
            return redirect(return_url)
        user.set_password(password)
        user.must_change_password = True
        log_action(current_user, "reset password", f"user={user.username}")
    else:
        abort(400)
    db.session.commit()
    flash("Account updated.", "success")
    return redirect(return_url)


@bp.route("/staff/<int:user_id>/permissions", methods=["GET", "POST"])
@admin_required
def staff_permissions(user_id):
    user = User.query.filter_by(id=user_id, role="staff").first_or_404()
    if request.method == "POST":
        for name in PERMISSIONS:
            permission = Permission.query.filter_by(name=name).first()
            grant = UserPermission.query.filter_by(user_id=user.id, permission_id=permission.id).first()
            enabled = name in request.form.getlist("permissions")
            if enabled and grant is None:
                db.session.add(UserPermission(user_id=user.id, permission_id=permission.id, allowed=True))
            elif grant:
                grant.allowed = enabled
        log_action(current_user, "updated staff permissions", user.username)
        db.session.commit()
        flash("Permissions saved.", "success")
        return redirect(url_for("admin.manage", entity="staff"))
    return render_template("admin/permissions.html", user=user,
                           permissions=Permission.query.order_by(Permission.name).all())


@bp.post("/attendance/<int:record_id>/edit")
@login_required
def edit_attendance(record_id):
    _require("edit_attendance")
    record = AttendanceRecord.query.get_or_404(record_id)
    reason = request.form.get("reason", "").strip()
    status = request.form.get("status", "")
    if status not in ("present", "late", "absent") or len(reason) < 5:
        flash("Choose a valid status and provide a reason of at least five characters.", "danger")
    else:
        record.status = status
        record.edited_by = current_user.id
        record.edit_reason = reason
        if status != "absent" and record.timestamp is None:
            record.timestamp = utcnow()
        log_action(current_user, "overrode attendance",
                   f"record={record.id}; status={status}; reason={reason}")
        db.session.commit()
        flash("Attendance record updated.", "success")
    return redirect(url_for("admin.reports"))


@bp.get("/reports")
@permission_required("view_reports")
def reports():
    query = AttendanceRecord.query.join(AttendanceSession)
    from_date, to_date = request.args.get("from", ""), request.args.get("to", "")
    class_id, student_id = request.args.get("class_id", type=int), request.args.get("student_id", type=int)
    try:
        if from_date:
            query = query.filter(AttendanceSession.start_time >= datetime.combine(
                datetime.strptime(from_date, "%Y-%m-%d").date(), time.min))
        if to_date:
            end_date = datetime.strptime(to_date, "%Y-%m-%d").date() + timedelta(days=1)
            query = query.filter(AttendanceSession.start_time < datetime.combine(
                end_date, time.min))
    except ValueError:
        flash("Dates must use YYYY-MM-DD format.", "danger")
    if class_id:
        query = query.filter(AttendanceSession.class_id == class_id)
    if student_id:
        query = query.filter(AttendanceRecord.student_id == student_id)
    rows = query.order_by(AttendanceSession.start_time.desc()).limit(2000).all()
    export = request.args.get("export")
    if export == "csv":
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["Date", "Student", "Roll number", "Class", "Subject", "Status", "Timestamp", "Reason"])
        for row in rows:
            writer.writerow([row.session.start_time.isoformat(), row.student.user.name, row.student.roll_no,
                             row.session.academy_class.name, row.session.subject.name, row.status,
                             row.timestamp.isoformat() if row.timestamp else "", row.edit_reason or ""])
        response = make_response(output.getvalue())
        response.headers["Content-Disposition"] = "attachment; filename=attendance-report.csv"
        response.headers["Content-Type"] = "text/csv; charset=utf-8"
        return response
    if export == "pdf":
        try:
            from reportlab.lib.pagesizes import landscape, letter
            from reportlab.pdfgen import canvas
        except ImportError:
            flash("PDF export requires reportlab. Install the packages in requirements.txt.", "danger")
            return redirect(url_for("admin.reports"))
        output = io.BytesIO()
        pdf = canvas.Canvas(output, pagesize=landscape(letter))
        pdf.setFont("Helvetica-Bold", 14)
        pdf.drawString(40, 560, "Academy Attendance Report")
        y = 530
        pdf.setFont("Helvetica", 8)
        for row in rows:
            line = (f"{row.session.start_time:%Y-%m-%d} | {row.student.roll_no} {row.student.user.name} | "
                    f"{row.session.academy_class.name} / {row.session.subject.name} | {row.status}")
            pdf.drawString(40, y, line[:130])
            y -= 13
            if y < 35:
                pdf.showPage()
                y = 560
                pdf.setFont("Helvetica", 8)
        pdf.save()
        output.seek(0)
        return send_file(output, mimetype="application/pdf", as_attachment=True,
                         download_name="attendance-report.pdf")
    report_args = request.args.to_dict(flat=True)
    report_args.pop("export", None)
    csv_args, pdf_args = dict(report_args, export="csv"), dict(report_args, export="pdf")
    return render_template("admin/reports.html", rows=rows,
                           classes=AcademyClass.query.order_by(AcademyClass.name).all(),
                           students=Student.query.join(User).order_by(User.name).all(),
                           csv_url=url_for("admin.reports", **csv_args),
                           pdf_url=url_for("admin.reports", **pdf_args))


@bp.get("/backup")
@admin_required
def backup():
    """Download a consistent snapshot of the configured database."""
    if db.engine.dialect.name != "sqlite":
        output = _mysql_backup()
        return send_file(output, mimetype="application/json", as_attachment=True,
                         download_name="academy-attendance-backup.json")
    handle, path = tempfile.mkstemp(suffix=".sqlite")
    os.close(handle)
    source = db.engine.raw_connection()
    target = sqlite3.connect(path)
    try:
        source.backup(target)
        target.close()
        source.close()
        with open(path, "rb") as database_file:
            output = io.BytesIO(database_file.read())
    finally:
        try:
            target.close()
            source.close()
        finally:
            os.unlink(path)
    output.seek(0)
    return send_file(output, mimetype="application/vnd.sqlite3", as_attachment=True,
                     download_name="academy-attendance-backup.sqlite")


@bp.route("/restore", methods=["GET", "POST"])
@admin_required
def restore():
    if request.method == "GET":
        return render_template("admin/restore.html")
    uploaded = request.files.get("database")
    if request.form.get("confirm_restore") != "yes" or not uploaded or not uploaded.filename:
        flash("Choose a backup file and confirm that it will replace the current database.", "danger")
        return redirect(url_for("admin.restore"))

    if db.engine.dialect.name != "sqlite":
        actor_id = current_user.id
        try:
            _restore_mysql_backup(uploaded)
            restored_actor = db.session.get(User, actor_id)
            if restored_actor:
                log_action(restored_actor, "restored database backup", uploaded.filename[:160])
                db.session.commit()
            flash("Database restored. Review the current records and sign in again if required.", "success")
            return redirect(url_for("admin.dashboard"))
        except (OSError, ValueError, json.JSONDecodeError, SQLAlchemyError) as error:
            db.session.rollback()
            flash(f"Database restore failed: {error}", "danger")
            return redirect(url_for("admin.restore"))

    upload_handle, upload_path = tempfile.mkstemp(suffix=".sqlite")
    backup_handle, backup_path = tempfile.mkstemp(suffix=".sqlite")
    os.close(upload_handle)
    os.close(backup_handle)
    try:
        uploaded.save(upload_path)
        candidate = sqlite3.connect(upload_path)
        try:
            integrity = candidate.execute("PRAGMA integrity_check").fetchone()
            tables = {row[0] for row in candidate.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )}
            if integrity[0] != "ok" or not {"user", "attendance_session", "attendance_record"}.issubset(tables):
                raise ValueError("The uploaded file is not a valid attendance database backup.")
        finally:
            candidate.close()

        database_path = db.engine.url.database
        if not database_path or database_path == ":memory:":
            raise ValueError("Restore is available only when using a file-based SQLite database.")
        actor_id = current_user.id
        db.session.remove()
        engine = db.engine
        engine.dispose()
        old_database = sqlite3.connect(database_path)
        old_backup = sqlite3.connect(backup_path)
        try:
            old_database.backup(old_backup)
        finally:
            old_backup.close()
            old_database.close()
        source = sqlite3.connect(upload_path)
        destination = sqlite3.connect(database_path)
        try:
            source.backup(destination)
            check = destination.execute("PRAGMA integrity_check").fetchone()
            if check[0] != "ok":
                raise sqlite3.DatabaseError("Restored database failed its integrity check.")
        except sqlite3.Error:
            source.close()
            destination.close()
            restore_source = sqlite3.connect(backup_path)
            restore_target = sqlite3.connect(database_path)
            try:
                restore_source.backup(restore_target)
            finally:
                restore_source.close()
                restore_target.close()
            raise
        finally:
            source.close()
            destination.close()
        engine.dispose()
        db.session.remove()
        db.create_all()
        restored_actor = db.session.get(User, actor_id)
        if restored_actor:
            log_action(restored_actor, "restored database backup", uploaded.filename[:160])
            db.session.commit()
        flash("Database restored. Review the current records and sign in again if required.", "success")
        return redirect(url_for("admin.dashboard"))
    except (OSError, sqlite3.Error, ValueError, SQLAlchemyError) as error:
        db.session.rollback()
        flash(f"Database restore failed: {error}", "danger")
        return redirect(url_for("admin.restore"))
    finally:
        for path in (upload_path, backup_path):
            if os.path.exists(path):
                os.unlink(path)


@bp.get("/audit")
@admin_required
def audit():
    pagination = AuditLog.query.order_by(AuditLog.created_at.desc()).paginate(
        page=request.args.get("page", 1, type=int), per_page=50, error_out=False)
    return render_template("admin/audit.html", pagination=pagination)
