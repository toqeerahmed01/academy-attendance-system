"""Create missing tables and permissions without seeding sample accounts."""

from app import create_app, db
from app.models import Permission
from app.permissions import PERMISSIONS


def upgrade():
    app = create_app()
    with app.app_context():
        db.create_all()
        for name, description in PERMISSIONS.items():
            permission = Permission.query.filter_by(name=name).first()
            if permission is None:
                db.session.add(Permission(name=name, description=description))
            elif permission.description != description:
                permission.description = description
        db.session.commit()
        print("Database tables and permissions are up to date.")


if __name__ == "__main__":
    upgrade()
