"""Flask application factory and extension setup."""

import os
from datetime import datetime, timezone

from flask import Flask, jsonify
from flask_login import LoginManager
from flask_login import current_user
from flask_migrate import Migrate
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.theme import (
    DEFAULT_ACCENT_COLOR, DEFAULT_PRIMARY_COLOR, accessible_color_ink, primary_text_color,
    safe_hex_color,
)

db = SQLAlchemy()
migrate = Migrate()
login_manager = LoginManager()
csrf = CSRFProtect()


def utcnow():
    """Return a naive UTC timestamp, suitable for SQLite DateTime columns."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def create_app(test_config=None):
    """Create and configure the Flask application."""
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object("config.Config")
    if test_config:
        app.config.update(test_config)
    if not app.config.get("ACADEMY_UPLOAD_FOLDER"):
        app.config["ACADEMY_UPLOAD_FOLDER"] = os.path.join(app.static_folder, "uploads")
    if not app.config.get("ACADEMY_PROFILE_UPLOAD_FOLDER"):
        app.config["ACADEMY_PROFILE_UPLOAD_FOLDER"] = os.path.join(app.instance_path, "profile_uploads")
    if not app.config.get("ACADEMY_MATERIAL_UPLOAD_FOLDER"):
        app.config["ACADEMY_MATERIAL_UPLOAD_FOLDER"] = os.path.join(
            app.instance_path, "learning_materials"
        )
    if app.config.get("ACADEMY_LAN_SUBNET"):
        import ipaddress
        ipaddress.ip_network(app.config["ACADEMY_LAN_SUBNET"], strict=False)
    if app.config.get("TRUST_PROXY"):
        from werkzeug.middleware.proxy_fix import ProxyFix
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)
    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    csrf.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message_category = "warning"

    from app import models  # noqa: F401
    from app.admin import bp as admin_bp
    from app.academic import bp as academic_bp
    from app.auth import bp as auth_bp
    from app.api import bp as api_bp
    from app.student import bp as student_bp
    from app.staff import bp as staff_bp
    from app.teacher import bp as teacher_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(admin_bp, url_prefix="/admin")
    app.register_blueprint(academic_bp, url_prefix="/academic")
    app.register_blueprint(staff_bp, url_prefix="/staff")
    app.register_blueprint(teacher_bp, url_prefix="/teacher")
    app.register_blueprint(student_bp, url_prefix="/student")
    app.register_blueprint(api_bp, url_prefix="/api")

    @app.get("/health")
    def health():
        try:
            db.session.execute(text("SELECT 1"))
        except SQLAlchemyError:
            db.session.rollback()
            app.logger.exception("Database health check failed.")
            return jsonify(status="unhealthy"), 503
        return jsonify(status="ok")

    @app.template_filter("localtime")
    def localtime(value, fmt="%Y-%m-%d %H:%M"):
        return value.strftime(fmt) if value else "—"

    @app.context_processor
    def inject_academy_branding():
        from app.models import Notification, Setting

        settings = {
            setting.key: setting.value
            for setting in Setting.query.filter(
                Setting.key.in_((
                    "academy_name", "academy_logo", "academy_primary_color",
                    "academy_accent_color",
                ))
            ).all()
        }
        unread_notifications = (
            Notification.query.filter_by(
                recipient_id=current_user.id, read_at=None,
            ).count()
            if current_user.is_authenticated else 0
        )
        primary_color = safe_hex_color(
            settings.get("academy_primary_color", app.config.get("ACADEMY_PRIMARY_COLOR")),
            DEFAULT_PRIMARY_COLOR,
        )
        accent_color = safe_hex_color(
            settings.get("academy_accent_color", app.config.get("ACADEMY_ACCENT_COLOR")),
            DEFAULT_ACCENT_COLOR,
        )
        return {
            "academy_name": settings.get("academy_name") or app.config["ACADEMY_NAME"],
            "academy_logo": settings.get("academy_logo", ""),
            "academy_primary_color": primary_color,
            "academy_accent_color": accent_color,
            "academy_primary_text": primary_text_color(primary_color),
            "academy_primary_ink": accessible_color_ink(primary_color),
            "academy_accent_ink": accessible_color_ink(accent_color),
            "unread_notifications": unread_notifications,
        }

    @app.errorhandler(403)
    def forbidden(_error):
        return "You do not have permission to access this page.", 403

    return app


@login_manager.user_loader
def load_user(user_id):
    from app.models import User

    return db.session.get(User, int(user_id))
