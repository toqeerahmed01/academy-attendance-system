"""Flask application factory and extension setup."""

from datetime import datetime, timezone

from flask import Flask
from flask_login import LoginManager
from flask_migrate import Migrate
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect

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
    if app.config.get("ACADEMY_LAN_SUBNET"):
        import ipaddress
        ipaddress.ip_network(app.config["ACADEMY_LAN_SUBNET"], strict=False)
    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    csrf.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message_category = "warning"

    from app import models  # noqa: F401
    from app.admin import bp as admin_bp
    from app.auth import bp as auth_bp
    from app.api import bp as api_bp
    from app.student import bp as student_bp
    from app.teacher import bp as teacher_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(admin_bp, url_prefix="/admin")
    app.register_blueprint(teacher_bp, url_prefix="/teacher")
    app.register_blueprint(student_bp, url_prefix="/student")
    app.register_blueprint(api_bp, url_prefix="/api")

    @app.template_filter("localtime")
    def localtime(value, fmt="%Y-%m-%d %H:%M"):
        return value.strftime(fmt) if value else "—"

    @app.errorhandler(403)
    def forbidden(_error):
        return "You do not have permission to access this page.", 403

    return app


@login_manager.user_loader
def load_user(user_id):
    from app.models import User

    return db.session.get(User, int(user_id))
