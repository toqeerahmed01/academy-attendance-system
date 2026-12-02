import pytest

from app import create_app, db


@pytest.fixture
def app(tmp_path):
    application = create_app({
        "TESTING": True,
        "WTF_CSRF_ENABLED": False,
        "SECRET_KEY": "test-key",
        "SQLALCHEMY_DATABASE_URI": "sqlite://",
        "ACADEMY_UPLOAD_FOLDER": str(tmp_path / "uploads"),
        "ACADEMY_PROFILE_UPLOAD_FOLDER": str(tmp_path / "profile-uploads"),
        "ATTENDANCE_CODE_MINUTES": 10,
        "LATE_AFTER_MINUTES": 5,
    })
    with application.app_context():
        db.create_all()
        yield application
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()
