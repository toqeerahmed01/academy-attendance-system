"""Create missing tables and permissions without seeding sample accounts."""

from sqlalchemy import Index, func, inspect, text

from app import create_app, db
from app.models import FeePayment, Permission, ReceiptSequence
from app.permissions import PERMISSIONS


def upgrade():
    app = create_app()
    with app.app_context():
        db.create_all()
        inspector = inspect(db.engine)
        teacher_columns = {column["name"] for column in inspector.get_columns("teacher")}
        payment_columns = {column["name"] for column in inspector.get_columns("fee_payment")}
        with db.engine.begin() as connection:
            if "title" not in teacher_columns:
                connection.execute(text("ALTER TABLE teacher ADD COLUMN title VARCHAR(80)"))
            if "receipt_number" not in payment_columns:
                connection.execute(text(
                    "ALTER TABLE fee_payment ADD COLUMN receipt_number INTEGER"
                ))
        inspector = inspect(db.engine)
        has_receipt_unique = any(
            set(constraint.get("column_names") or ()) == {"receipt_number"}
            for constraint in inspector.get_unique_constraints("fee_payment")
        ) or any(
            index.get("unique") and set(index.get("column_names") or ()) == {"receipt_number"}
            for index in inspector.get_indexes("fee_payment")
        )
        if not has_receipt_unique:
            Index(
                "uq_fee_payment_receipt_number",
                FeePayment.receipt_number,
                unique=True,
            ).create(bind=db.engine, checkfirst=True)
        latest = db.session.query(func.max(FeePayment.receipt_number)).scalar() or 0
        for payment in FeePayment.query.filter(
            FeePayment.status.in_(("paid", "voided")),
            FeePayment.receipt_number.is_(None),
        ).order_by(FeePayment.id):
            latest += 1
            payment.receipt_number = latest
        latest = db.session.query(func.max(FeePayment.receipt_number)).scalar() or latest
        sequence = db.session.get(ReceiptSequence, 1)
        if sequence is None:
            db.session.add(ReceiptSequence(id=1, next_number=latest + 1))
        else:
            sequence.next_number = max(sequence.next_number, latest + 1)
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
