"""Learning resources, expenses, and notification workflows."""

from datetime import date

from flask import abort, current_app, flash, redirect, render_template, request, send_from_directory, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app import db, utcnow
from app.academic import bp
from app.academic.routes import _amount, _currency_value
from app.learning_uploads import remove_learning_upload, save_learning_upload
from app.models import (
    Announcement, Enrollment, Expense, HomeworkAssignment, LearningMaterial,
    Notification, Teacher, User, log_action,
)
from app.notifications import notify_users, student_and_parent_user_ids
from app.security import permission_required


def _learning_manager(user):
    return user.role == "admin" or (
        user.role == "staff" and user.has_permission("manage_learning")
    )


def _learning_pairs(user):
    if _learning_manager(user):
        enrollments = Enrollment.query.all()
    elif user.role == "teacher":
        teacher_profile = Teacher.query.filter_by(user_id=user.id).first()
        class_ids = [item.id for item in teacher_profile.classes] if teacher_profile else []
        enrollments = Enrollment.query.filter(Enrollment.class_id.in_(class_ids)).all() if class_ids else []
    elif user.role == "student":
        student = user.student_profile
        enrollments = student.enrollments if student else []
    elif user.role == "parent":
        enrollments = [
            enrollment for child in user.children for enrollment in child.enrollments
        ]
    else:
        enrollments = []
    return {(enrollment.class_id, enrollment.subject_id) for enrollment in enrollments}


def _pair_conditions(pairs, model):
    return [
        (model.class_id == class_id) & (model.subject_id == subject_id)
        for class_id, subject_id in pairs
    ]


def _validated_pair(raw, allowed_pairs):
    try:
        class_id_raw, subject_id_raw = raw.split(":", 1)
        pair = (int(class_id_raw), int(subject_id_raw))
    except (AttributeError, TypeError, ValueError):
        raise ValueError("Choose a valid class and subject.") from None
    if pair not in allowed_pairs:
        abort(403)
    if not Enrollment.query.filter_by(class_id=pair[0], subject_id=pair[1]).first():
        raise ValueError("Choose a class and subject with enrolled students.")
    return pair


def _notify_learning_recipients(student_ids, event_type, event_key, title, message):
    notify_users(
        student_and_parent_user_ids(student_ids), event_type, event_key,
        title, message, url_for("academic.learning"),
    )


@bp.route("/learning", methods=["GET", "POST"])
@login_required
def learning():
    if current_user.must_change_password:
        return redirect(url_for("auth.change_password"))
    if current_user.role not in ("admin", "staff", "teacher", "student", "parent"):
        abort(403)
    can_manage = _learning_manager(current_user) or current_user.role == "teacher"
    if current_user.role == "staff" and not can_manage:
        abort(403)
    pairs = _learning_pairs(current_user)

    if request.method == "POST":
        if not can_manage:
            abort(403)
        action = request.form.get("action")
        if action == "assignment":
            try:
                class_id, subject_id = _validated_pair(request.form.get("class_subject"), pairs)
                title = request.form.get("title", "").strip()
                instructions = request.form.get("instructions", "").strip()
                due_raw = request.form.get("due_date", "").strip()
                due_date = date.fromisoformat(due_raw) if due_raw else None
                if not title or len(title) > 160 or not instructions or len(instructions) > 5000:
                    raise ValueError("Enter an assignment title and instructions within the length limits.")
                assignment = HomeworkAssignment(
                    class_id=class_id,
                    subject_id=subject_id,
                    created_by=current_user,
                    title=title,
                    instructions=instructions,
                    due_date=due_date,
                )
                db.session.add(assignment)
                db.session.flush()
                student_ids = [
                    student_id for (student_id,) in db.session.query(Enrollment.student_id).filter_by(
                        class_id=class_id, subject_id=subject_id,
                    ).all()
                ]
                _notify_learning_recipients(
                    student_ids, "assignments", f"assignment-{assignment.id}",
                    "New assignment", f"{title} · {assignment.academy_class.name}",
                )
                log_action(current_user, "created homework assignment", f"assignment={assignment.id}")
                db.session.commit()
                flash("Assignment published to enrolled students and their linked parents.", "success")
                return redirect(url_for("academic.learning"))
            except ValueError as error:
                db.session.rollback()
                flash(str(error), "danger")
        elif action == "material":
            storage_name = None
            try:
                class_id, subject_id = _validated_pair(request.form.get("class_subject"), pairs)
                title = request.form.get("title", "").strip()
                description = request.form.get("description", "").strip()
                if not title or len(title) > 160 or len(description) > 500:
                    raise ValueError("Enter a material title and a description of at most 500 characters.")
                upload = request.files.get("material_file")
                storage_name, download_name, content_type, file_size = save_learning_upload(
                    upload, current_app.config["ACADEMY_MATERIAL_UPLOAD_FOLDER"],
                )
                material = LearningMaterial(
                    class_id=class_id, subject_id=subject_id, uploaded_by=current_user,
                    title=title, description=description or None,
                    storage_filename=storage_name, download_name=download_name,
                    content_type=content_type, file_size=file_size,
                )
                db.session.add(material)
                db.session.flush()
                student_ids = [
                    student_id for (student_id,) in db.session.query(Enrollment.student_id).filter_by(
                        class_id=class_id, subject_id=subject_id,
                    ).all()
                ]
                _notify_learning_recipients(
                    student_ids, "assignments", f"material-{material.id}",
                    "New learning material", f"{title} · {material.academy_class.name}",
                )
                log_action(current_user, "uploaded learning material", f"material={material.id}")
                db.session.commit()
                flash("Learning material shared with enrolled students and their linked parents.", "success")
                return redirect(url_for("academic.learning"))
            except ValueError as error:
                db.session.rollback()
                remove_learning_upload(
                    current_app.config["ACADEMY_MATERIAL_UPLOAD_FOLDER"], storage_name,
                )
                flash(str(error), "danger")
            except IntegrityError:
                db.session.rollback()
                remove_learning_upload(
                    current_app.config["ACADEMY_MATERIAL_UPLOAD_FOLDER"], storage_name,
                )
                flash("The material could not be saved because a record conflicts.", "danger")
            except OSError:
                db.session.rollback()
                remove_learning_upload(
                    current_app.config["ACADEMY_MATERIAL_UPLOAD_FOLDER"], storage_name,
                )
                current_app.logger.exception("Could not save the learning-material upload.")
                flash("The learning material could not be stored. Check the private upload folder permissions.", "danger")
            except SQLAlchemyError:
                db.session.rollback()
                remove_learning_upload(
                    current_app.config["ACADEMY_MATERIAL_UPLOAD_FOLDER"], storage_name,
                )
                raise
        else:
            abort(400)

    conditions = _pair_conditions(pairs, HomeworkAssignment)
    assignment_query = HomeworkAssignment.query.filter(
        or_(*conditions) if conditions else HomeworkAssignment.id == -1
    )
    material_conditions = _pair_conditions(pairs, LearningMaterial)
    material_query = LearningMaterial.query.filter(
        or_(*material_conditions) if material_conditions else LearningMaterial.id == -1
    )
    assignments = assignment_query.order_by(
        HomeworkAssignment.due_date.is_(None), HomeworkAssignment.due_date,
        HomeworkAssignment.created_at.desc(),
    ).limit(100).all()
    materials = material_query.order_by(LearningMaterial.created_at.desc()).limit(100).all()
    pair_options = []
    for class_id, subject_id in sorted(pairs):
        enrollment = Enrollment.query.filter_by(class_id=class_id, subject_id=subject_id).first()
        if enrollment:
            pair_options.append(enrollment)
    return render_template(
        "academic/learning.html", assignments=assignments, materials=materials,
        can_manage=can_manage, pair_options=pair_options,
    )


@bp.get("/learning/materials/<int:material_id>/download")
@login_required
def download_learning_material(material_id):
    if current_user.must_change_password:
        return redirect(url_for("auth.change_password"))
    material = db.session.get(LearningMaterial, material_id)
    if material is None:
        abort(404)
    if (material.class_id, material.subject_id) not in _learning_pairs(current_user):
        abort(404)
    response = send_from_directory(
        current_app.config["ACADEMY_MATERIAL_UPLOAD_FOLDER"],
        material.storage_filename,
        as_attachment=True,
        download_name=material.download_name,
        mimetype="application/octet-stream",
    )
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@bp.post("/learning/assignments/<int:assignment_id>/delete")
@login_required
def delete_assignment(assignment_id):
    if current_user.must_change_password:
        return redirect(url_for("auth.change_password"))
    assignment = db.session.get(HomeworkAssignment, assignment_id)
    if assignment is None:
        abort(404)
    if not _learning_manager(current_user) and (
        current_user.role != "teacher" or assignment.created_by_id != current_user.id
        or (assignment.class_id, assignment.subject_id) not in _learning_pairs(current_user)
    ):
        abort(403)
    db.session.query(Notification).filter(
        Notification.event_key == f"assignment-{assignment.id}",
    ).update({Notification.target_url: url_for("academic.learning")})
    log_action(current_user, "deleted homework assignment", f"assignment={assignment.id}")
    db.session.delete(assignment)
    db.session.commit()
    flash("Assignment removed.", "success")
    return redirect(url_for("academic.learning"))


@bp.post("/learning/materials/<int:material_id>/delete")
@login_required
def delete_learning_material(material_id):
    if current_user.must_change_password:
        return redirect(url_for("auth.change_password"))
    material = db.session.get(LearningMaterial, material_id)
    if material is None:
        abort(404)
    if not _learning_manager(current_user) and (
        current_user.role != "teacher" or material.uploaded_by_id != current_user.id
        or (material.class_id, material.subject_id) not in _learning_pairs(current_user)
    ):
        abort(403)
    storage_name = material.storage_filename
    db.session.query(Notification).filter(
        Notification.event_key == f"material-{material.id}",
    ).update({Notification.target_url: url_for("academic.learning")})
    log_action(current_user, "deleted learning material", f"material={material.id}")
    db.session.delete(material)
    db.session.commit()
    remove_learning_upload(
        current_app.config["ACADEMY_MATERIAL_UPLOAD_FOLDER"], storage_name,
    )
    flash("Learning material removed.", "success")
    return redirect(url_for("academic.learning"))


@bp.route("/expenses", methods=["GET", "POST"])
@permission_required("manage_finance")
def expenses():
    if request.method == "POST":
        category = request.form.get("category", "").strip()
        description = request.form.get("description", "").strip()
        try:
            amount = _amount(request.form.get("amount", ""), "expense amount")
            currency = _currency_value(request.form.get("currency", ""))
            spent_on = date.fromisoformat(request.form.get("spent_on", ""))
            if not category or len(category) > 80:
                raise ValueError("Enter an expense category of at most 80 characters.")
            if not description or len(description) > 500:
                raise ValueError("Enter an expense description of at most 500 characters.")
            expense = Expense(
                category=category, description=description, amount=amount,
                currency=currency, spent_on=spent_on, created_by=current_user,
            )
            db.session.add(expense)
            db.session.flush()
            log_action(current_user, "recorded academy expense", f"expense={expense.id}")
            db.session.commit()
            flash("Expense recorded.", "success")
            return redirect(url_for("academic.expenses"))
        except ValueError as error:
            db.session.rollback()
            flash(str(error), "danger")
        except IntegrityError:
            db.session.rollback()
            flash("The expense could not be recorded.", "danger")
    expense_records = Expense.query.order_by(Expense.spent_on.desc(), Expense.id.desc()).limit(250).all()
    return render_template(
        "academic/expenses.html", expenses=expense_records,
        now_date=utcnow().date().isoformat(),
    )


@bp.post("/expenses/<int:expense_id>/void")
@permission_required("manage_finance")
def void_expense(expense_id):
    expense = db.session.get(Expense, expense_id)
    if expense is None:
        abort(404)
    if expense.is_voided:
        flash("This expense is already voided.", "info")
        return redirect(url_for("academic.expenses"))
    expense.is_voided = True
    log_action(current_user, "voided academy expense", f"expense={expense.id}")
    db.session.commit()
    flash("Expense voided; the financial record was retained.", "success")
    return redirect(url_for("academic.expenses"))


@bp.get("/notifications")
@login_required
def notifications():
    if current_user.must_change_password:
        return redirect(url_for("auth.change_password"))
    items = Notification.query.filter_by(recipient_id=current_user.id).order_by(
        Notification.created_at.desc(),
    ).limit(100).all()
    return render_template("academic/notifications.html", notifications=items)


@bp.post("/notifications/<int:notification_id>/read")
@login_required
def mark_notification_read(notification_id):
    if current_user.must_change_password:
        return redirect(url_for("auth.change_password"))
    notification = Notification.query.filter_by(
        id=notification_id, recipient_id=current_user.id,
    ).first_or_404()
    if notification.read_at is None:
        notification.read_at = utcnow()
        db.session.commit()
    if (
        not notification.target_url.startswith("/")
        or notification.target_url.startswith("//")
        or "\\" in notification.target_url
    ):
        abort(400)
    return redirect(notification.target_url)


@bp.post("/notifications/read-all")
@login_required
def mark_all_notifications_read():
    if current_user.must_change_password:
        return redirect(url_for("auth.change_password"))
    now = utcnow()
    unread = Notification.query.filter_by(
        recipient_id=current_user.id, read_at=None,
    ).all()
    for notification in unread:
        notification.read_at = now
    db.session.commit()
    flash("All notifications marked as read.", "success")
    return redirect(url_for("academic.notifications"))
