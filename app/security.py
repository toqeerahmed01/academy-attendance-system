"""Reusable role and permission guards."""

from functools import wraps

from flask import abort
from flask_login import current_user, login_required


def _role_required(*roles):
    def decorate(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if current_user.role not in roles:
                abort(403)
            if current_user.must_change_password:
                from flask import redirect, url_for
                return redirect(url_for("auth.change_password"))
            return view(*args, **kwargs)
        return wrapped
    return decorate


admin_required = _role_required("admin")
teacher_required = _role_required("teacher")
student_required = _role_required("student")
parent_required = _role_required("parent")
staff_required = _role_required("staff")


def permission_required(permission):
    def decorate(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if current_user.role not in ("admin", "staff") or not current_user.has_permission(permission):
                abort(403)
            if current_user.must_change_password:
                from flask import redirect, url_for
                return redirect(url_for("auth.change_password"))
            return view(*args, **kwargs)
        return wrapped
    return decorate
