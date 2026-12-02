"""Authentication, first-login password changes, and sign-out."""

import os

from email_validator import EmailNotValidError, validate_email
from flask import (
    abort, current_app, flash, redirect, render_template, request, send_from_directory, url_for,
)
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app import db
from app.auth import bp
from app.image_uploads import image_path, remove_image, save_image_upload
from app.models import (
    AcademyClass, Enrollment, Exam, HomeworkAssignment, Staff, Student, Teacher,
    User, UserProfile, log_action,
)


@bp.route("/", methods=["GET"])
def home():
    if current_user.is_authenticated:
        if current_user.must_change_password:
            return redirect(url_for("auth.change_password"))
        if current_user.role == "staff":
            return redirect(url_for("staff.dashboard"))
        endpoint = {
            "admin": "admin.dashboard",
            "teacher": "teacher.dashboard",
            "student": "student.dashboard",
            "parent": "academic.parent_portal",
        }.get(current_user.role, "auth.login")
        return redirect(url_for(endpoint))
    return render_template("auth/home.html")


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("auth.home"))
    if request.method == "POST":
        identifier = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        email_identifier = identifier.lower() if "@" in identifier else None
        if email_identifier:
            user = User.query.filter(or_(
                User.username == identifier,
                func.lower(User.email) == email_identifier,
            )).first()
        else:
            user = User.query.filter_by(username=identifier).first()
        if user and user.is_active and user.check_password(password):
            login_user(user, remember=False, fresh=True)
            from flask import session
            session.permanent = True
            log_action(user, "login")
            db.session.commit()
            if user.must_change_password:
                return redirect(url_for("auth.change_password"))
            return redirect(url_for("auth.home"))
        flash("Invalid username or password, or the account is inactive.", "danger")
    return render_template("auth/login.html")


@bp.route("/register/<role>", methods=["GET", "POST"])
def register(role):
    if role not in ("student", "teacher", "staff"):
        abort(404)
    if current_user.is_authenticated:
        return redirect(url_for("auth.home"))

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm", "")
        email = request.form.get("email", "").strip()
        phone = request.form.get("phone", "").strip()
        title = request.form.get("title", "").strip() if role == "staff" else ""
        roll_no = request.form.get("roll_no", "").strip() if role == "student" else ""
        image_upload = request.files.get("profile_image")
        image_filename = None

        try:
            if not name or not username:
                raise ValueError("Name and username are required.")
            if len(name) > 120 or len(username) > 64:
                raise ValueError("Name or username is too long.")
            if not email:
                raise ValueError("An email address is required.")
            if len(password) < 10:
                raise ValueError("Use a password with at least 10 characters.")
            if password != confirm:
                raise ValueError("The passwords do not match.")
            if len(phone) > 30:
                raise ValueError("Phone number is too long.")
            normalized_email = None
            try:
                normalized_email = validate_email(
                    email, check_deliverability=False
                ).normalized
            except EmailNotValidError as error:
                raise ValueError(f"Invalid email address: {error}") from error
            if len(normalized_email) > 160:
                raise ValueError("Email address is too long.")
            if User.query.filter_by(username=username).first():
                raise ValueError("That username is already in use.")
            if User.query.filter(func.lower(User.email) == normalized_email.lower()).first():
                raise ValueError("That email address is already in use.")
            if len(title) > 80:
                raise ValueError("Job title is too long.")
            if role == "student":
                if not roll_no or len(roll_no) > 40:
                    raise ValueError("Enter a roll number of at most 40 characters.")
                if Student.query.filter_by(roll_no=roll_no).first():
                    raise ValueError("That roll number is already in use.")
            user = User(
                name=name,
                username=username,
                email=normalized_email,
                role=role,
                is_active=(role == "student"),
            )
            user.set_password(password)
            db.session.add(user)
            db.session.flush()
            if role == "student":
                db.session.add(Student(user_id=user.id, roll_no=roll_no, phone=phone or None))
            elif role == "teacher":
                db.session.add(Teacher(user_id=user.id, phone=phone or None))
            else:
                db.session.add(Staff(user_id=user.id, title=title or None))
            if image_upload and image_upload.filename:
                image_filename = save_image_upload(
                    image_upload, current_app.config["ACADEMY_PROFILE_UPLOAD_FOLDER"], "profile-"
                )
                db.session.add(UserProfile(user=user, image_filename=image_filename))
            db.session.commit()
        except ValueError as error:
            db.session.rollback()
            remove_image(current_app.config["ACADEMY_PROFILE_UPLOAD_FOLDER"], image_filename, "profile-")
            flash(str(error), "danger")
        except IntegrityError:
            db.session.rollback()
            remove_image(current_app.config["ACADEMY_PROFILE_UPLOAD_FOLDER"], image_filename, "profile-")
            flash("That username, email, or roll number is already in use.", "danger")
        except OSError:
            db.session.rollback()
            remove_image(current_app.config["ACADEMY_PROFILE_UPLOAD_FOLDER"], image_filename, "profile-")
            current_app.logger.exception("Could not save the uploaded profile image.")
            flash("The profile image could not be saved. Check the upload folder permissions.", "danger")
        except SQLAlchemyError:
            db.session.rollback()
            remove_image(current_app.config["ACADEMY_PROFILE_UPLOAD_FOLDER"], image_filename, "profile-")
            raise
        else:
            if role in ("teacher", "staff"):
                flash("Your account was created and is awaiting admin approval.", "success")
            else:
                flash("Your account was created. Sign in, then ask the academy to enroll you in your classes.", "success")
            return redirect(url_for("auth.login"))

    return render_template("auth/register.html", role=role)


@bp.get("/profile/<int:user_id>/image")
@login_required
def profile_image(user_id):
    user = db.session.get(User, user_id)
    if user is None or user.profile is None:
        abort(404)

    is_linked_parent = (
        current_user.role == "parent"
        and user.student_profile is not None
        and user.student_profile in current_user.children
    )
    managed_permissions = {
        "student": ("manage_students", "manage_finance"),
        "teacher": ("manage_teachers",),
        "staff": ("manage_staff",),
    }.get(user.role, ())
    is_account_manager = current_user.role == "staff" and any(
        current_user.has_permission(permission) for permission in managed_permissions
    )
    if not (
        current_user.role == "admin"
        or current_user.id == user.id
        or is_linked_parent
        or is_account_manager
    ):
        abort(403)

    filename = user.profile.image_filename
    profile_folder = current_app.config["ACADEMY_PROFILE_UPLOAD_FOLDER"]
    path = image_path(profile_folder, filename, "profile-")
    if path is None or not os.path.isfile(path):
        abort(404)
    response = send_from_directory(profile_folder, filename, max_age=0)
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@bp.route("/profile", methods=["GET", "POST"])
@login_required
def edit_profile():
    if current_user.must_change_password:
        return redirect(url_for("auth.change_password"))
    profile = UserProfile.query.filter_by(user_id=current_user.id).first()
    account_profile = (
        current_user.student_profile if current_user.role == "student"
        else current_user.teacher_profile if current_user.role == "teacher"
        else None
    )
    saved_image = None
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip()
        phone = request.form.get("phone", "").strip()
        upload = request.files.get("profile_image")
        has_upload = bool(upload and upload.filename)
        remove_current_image = request.form.get("remove_profile_image") == "on"
        try:
            if not name or len(name) > 120:
                raise ValueError("Enter a name of at most 120 characters.")
            if len(phone) > 30:
                raise ValueError("Phone number must be at most 30 characters.")
            normalized_email = None
            if email:
                try:
                    normalized_email = validate_email(
                        email, check_deliverability=False,
                    ).normalized
                except EmailNotValidError as error:
                    raise ValueError(f"Invalid email address: {error}") from error
                if len(normalized_email) > 160:
                    raise ValueError("Email address is too long.")
                duplicate = User.query.filter(
                    func.lower(User.email) == normalized_email.lower(),
                    User.id != current_user.id,
                ).first()
                if duplicate:
                    raise ValueError("That email address is already in use.")
            if has_upload and remove_current_image:
                raise ValueError("Choose a new profile image or remove the current image, not both.")
            if has_upload:
                saved_image = save_image_upload(
                    upload, current_app.config["ACADEMY_PROFILE_UPLOAD_FOLDER"], "profile-",
                )

            old_image = profile.image_filename if profile else None
            current_user.name = name
            current_user.email = normalized_email
            if account_profile is not None:
                account_profile.phone = phone or None
            if has_upload:
                if profile is None:
                    profile = UserProfile(user=current_user, image_filename=saved_image)
                    db.session.add(profile)
                else:
                    profile.image_filename = saved_image
            elif remove_current_image and profile:
                db.session.delete(profile)
                profile = None

            log_action(current_user, "updated own profile")
            db.session.commit()
        except ValueError as error:
            db.session.rollback()
            remove_image(current_app.config["ACADEMY_PROFILE_UPLOAD_FOLDER"], saved_image, "profile-")
            flash(str(error), "danger")
        except IntegrityError:
            db.session.rollback()
            remove_image(current_app.config["ACADEMY_PROFILE_UPLOAD_FOLDER"], saved_image, "profile-")
            flash("The profile could not be saved because the email is already in use.", "danger")
        except OSError:
            db.session.rollback()
            remove_image(current_app.config["ACADEMY_PROFILE_UPLOAD_FOLDER"], saved_image, "profile-")
            current_app.logger.exception("Could not save the uploaded profile image.")
            flash("The profile image could not be saved. Check the upload folder permissions.", "danger")
        except SQLAlchemyError:
            db.session.rollback()
            remove_image(current_app.config["ACADEMY_PROFILE_UPLOAD_FOLDER"], saved_image, "profile-")
            raise
        else:
            if old_image and (has_upload or remove_current_image):
                remove_image(current_app.config["ACADEMY_PROFILE_UPLOAD_FOLDER"], old_image, "profile-")
            flash("Your profile has been updated.", "success")
            return redirect(url_for("auth.edit_profile"))

    return render_template(
        "auth/profile.html", profile=profile, account_profile=account_profile,
    )


@bp.route("/change-password", methods=["GET", "POST"])
@login_required
def change_password():
    if request.method == "POST":
        if not current_user.must_change_password:
            current_password = request.form.get("current_password", "")
            if not current_user.check_password(current_password):
                flash("Your current password is incorrect.", "danger")
                return render_template("auth/change_password.html")

        password = request.form.get("password", "")
        confirm = request.form.get("confirm", "")
        if len(password) < 10:
            flash("Use a password with at least 10 characters.", "danger")
        elif current_user.check_password(password):
            flash("Choose a password different from your current password.", "danger")
        elif password != confirm:
            flash("The passwords do not match.", "danger")
        else:
            current_user.set_password(password)
            current_user.must_change_password = False
            log_action(current_user, "changed password")
            db.session.commit()
            flash("Password updated.", "success")
            return redirect(url_for("auth.home"))
    return render_template("auth/change_password.html")


@bp.get("/search")
@login_required
def search():
    if current_user.must_change_password:
        return redirect(url_for("auth.change_password"))
    term = request.args.get("q", "").strip()[:80]
    results = []
    if len(term) >= 2:
        def can_manage(permission):
            return current_user.role == "admin" or (
                current_user.role == "staff" and current_user.has_permission(permission)
            )

        def add(category, label, detail, endpoint, **values):
            results.append({
                "category": category, "label": label, "detail": detail,
                "url": url_for(endpoint, **values),
            })

        can_manage_students = can_manage("manage_students")
        can_manage_teachers = can_manage("manage_teachers")
        can_manage_staff = can_manage("manage_staff")
        if can_manage_students:
            students = Student.query.join(User).filter(
                User.name.contains(term, autoescape=True)
            ).limit(10).all()
            for student in students:
                add("Student", student.user.name, f"Roll number {student.roll_no}", "admin.manage", entity="students")
        if can_manage_teachers:
            teachers = Teacher.query.join(User).filter(
                User.name.contains(term, autoescape=True)
            ).limit(10).all()
            for teacher in teachers:
                add("Teacher", teacher.user.name, "Teacher account", "admin.manage", entity="teachers")
        if can_manage_staff:
            staff_members = Staff.query.join(User).filter(
                User.name.contains(term, autoescape=True)
            ).limit(10).all()
            for staff in staff_members:
                add("Staff", staff.user.name, staff.title or "Staff account", "admin.manage", entity="staff")

        if can_manage("manage_classes"):
            classes = AcademyClass.query.filter(
                AcademyClass.name.contains(term, autoescape=True)
            ).limit(10).all()
            for academy_class in classes:
                add("Class", academy_class.name, "Academy class", "admin.manage", entity="classes")

        pairs = set()
        if current_user.role == "teacher":
            teacher = Teacher.query.filter_by(user_id=current_user.id).first()
            class_ids = [item.id for item in teacher.classes] if teacher else []
            if class_ids:
                pairs = set(db.session.query(
                    Enrollment.class_id, Enrollment.subject_id,
                ).filter(Enrollment.class_id.in_(class_ids)).all())
        elif current_user.role == "student":
            pairs = {
                (item.class_id, item.subject_id)
                for item in (current_user.student_profile.enrollments if current_user.student_profile else [])
            }
        elif current_user.role == "parent":
            pairs = {
                (item.class_id, item.subject_id)
                for child in current_user.children for item in child.enrollments
            }
        elif can_manage("manage_exams") or can_manage("manage_learning"):
            pairs = set(db.session.query(Enrollment.class_id, Enrollment.subject_id).all())

        if current_user.role == "teacher" and pairs:
            class_ids = {class_id for class_id, _subject_id in pairs}
            roster = Student.query.join(User).join(Enrollment).filter(
                Enrollment.class_id.in_(class_ids),
                User.name.contains(term, autoescape=True),
            ).distinct().limit(10).all()
            for student in roster:
                add(
                    "Student", student.user.name, f"Roll number {student.roll_no}",
                    "teacher.dashboard",
                )
        elif current_user.role == "parent":
            for child in current_user.children:
                if term.casefold() in child.user.name.casefold():
                    add(
                        "Linked student", child.user.name, f"Roll number {child.roll_no}",
                        "academic.parent_portal",
                    )
        elif current_user.role == "student" and term.casefold() in current_user.name.casefold():
            add("My profile", current_user.name, "Your account profile", "auth.edit_profile")

        can_search_learning = current_user.role in ("teacher", "student", "parent") or can_manage("manage_learning")
        can_search_exams = current_user.role in ("teacher", "student", "parent") or can_manage("manage_exams")
        if pairs and can_search_learning:
            from sqlalchemy import or_

            assignment_filters = [
                (HomeworkAssignment.class_id == class_id)
                & (HomeworkAssignment.subject_id == subject_id)
                for class_id, subject_id in pairs
            ]
            assignments = HomeworkAssignment.query.filter(
                HomeworkAssignment.title.contains(term, autoescape=True),
                or_(*assignment_filters),
            ).limit(10).all()
            for assignment in assignments:
                add(
                    "Assignment", assignment.title,
                    f"{assignment.academy_class.name} · {assignment.subject.name}",
                    "academic.learning",
                )
        if pairs and can_search_exams:
            from sqlalchemy import or_

            exam_filters = [
                (Exam.class_id == class_id) & (Exam.subject_id == subject_id)
                for class_id, subject_id in pairs
            ]
            exams = Exam.query.filter(
                Exam.title.contains(term, autoescape=True), or_(*exam_filters),
            ).limit(10).all()
            for exam in exams:
                add("Exam", exam.title, f"{exam.academy_class.name} · {exam.subject.name}", "academic.exams")

    return render_template("auth/search.html", query=term, results=results)


@bp.route("/logout", methods=["POST"])
@login_required
def logout():
    log_action(current_user, "logout")
    db.session.commit()
    logout_user()
    flash("You have been signed out.", "info")
    return redirect(url_for("auth.home"))
