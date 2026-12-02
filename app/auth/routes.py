"""Authentication, first-login password changes, and sign-out."""

from email_validator import EmailNotValidError, validate_email
from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError

from app import db
from app.auth import bp
from app.models import Staff, Student, Teacher, User, log_action


@bp.route("/", methods=["GET"])
def home():
    if current_user.is_authenticated:
        if current_user.must_change_password:
            return redirect(url_for("auth.change_password"))
        if current_user.role == "staff":
            destinations = [
                ("view_reports", "admin.dashboard", {}),
                ("manage_finance", "academic.fees", {}),
                ("manage_exams", "academic.exams", {}),
                ("manage_timetable", "academic.timetable", {}),
                ("manage_parents", "academic.parents", {}),
                ("manage_announcements", "academic.announcements", {}),
                ("manage_students", "admin.manage", {"entity": "students"}),
                ("manage_teachers", "admin.manage", {"entity": "teachers"}),
                ("manage_staff", "admin.manage", {"entity": "staff"}),
                ("manage_classes", "admin.manage", {"entity": "classes"}),
            ]
            for permission, endpoint, values in destinations:
                if current_user.has_permission(permission):
                    return redirect(url_for(endpoint, **values))
            return render_template("auth/staff_access.html")
        endpoint = {
            "admin": "admin.dashboard",
            "teacher": "teacher.dashboard",
            "student": "student.dashboard",
            "parent": "academic.parent_portal",
        }.get(current_user.role, "auth.login")
        return redirect(url_for(endpoint))
    return redirect(url_for("auth.login"))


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
            db.session.commit()
        except ValueError as error:
            db.session.rollback()
            flash(str(error), "danger")
        except IntegrityError:
            db.session.rollback()
            flash("That username, email, or roll number is already in use.", "danger")
        else:
            if role in ("teacher", "staff"):
                flash("Your account was created and is awaiting admin approval.", "success")
            else:
                flash("Your account was created. Sign in, then ask the academy to enroll you in your classes.", "success")
            return redirect(url_for("auth.login"))

    return render_template("auth/register.html", role=role)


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


@bp.route("/logout", methods=["POST"])
@login_required
def logout():
    log_action(current_user, "logout")
    db.session.commit()
    logout_user()
    flash("You have been signed out.", "info")
    return redirect(url_for("auth.login"))
