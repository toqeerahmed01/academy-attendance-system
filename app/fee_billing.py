"""Fee invoice calculations and recurring-plan billing."""

from datetime import date
from decimal import Decimal
from uuid import uuid4

from sqlalchemy.exc import IntegrityError

from app import db, utcnow
from app.models import Enrollment, FeeInvoice, FeePlan, FeePlanInvoice
from app.notifications import student_and_parent_user_ids, notify_users


def invoice_totals(invoice):
    paid = sum(
        (payment.amount for payment in invoice.payments if payment.status == "paid"),
        Decimal("0.00"),
    )
    pending = sum(
        (payment.amount for payment in invoice.payments if payment.status == "pending"),
        Decimal("0.00"),
    )
    return paid, pending, max(invoice.amount - paid - pending, Decimal("0.00"))


def invoice_status(invoice):
    paid, pending, _outstanding = invoice_totals(invoice)
    if paid >= invoice.amount:
        return "Paid"
    if pending:
        return "Payment review"
    if invoice.due_date and invoice.due_date < utcnow().date():
        return "Overdue"
    return "Part-paid" if paid else "Unpaid"


def generate_due_fee_plan_invoices(as_of=None, student_ids=None):
    """Create this month's class invoices and upcoming exam invoices once."""
    today = as_of or utcnow().date()
    student_filter = set(student_ids) if student_ids is not None else None
    plans = FeePlan.query.filter_by(is_active=True).order_by(FeePlan.id).all()
    created = 0

    for plan in plans:
        if plan.fee_type == "monthly":
            due_date = date(today.year, today.month, plan.due_day or 1)
            if due_date > today or (
                plan.created_at and due_date < plan.created_at.date()
            ):
                continue
            period = today.strftime("%Y-%m")
            student_query = db.session.query(Enrollment.student_id).filter_by(
                class_id=plan.class_id
            ).distinct()
        else:
            exam = plan.exam
            if not exam or exam.exam_date < today:
                continue
            due_date = exam.exam_date
            period = "exam"
            student_query = db.session.query(Enrollment.student_id).filter_by(
                class_id=exam.class_id,
                subject_id=exam.subject_id,
            ).distinct()

        if student_filter is not None:
            if not student_filter:
                continue
            student_query = student_query.filter(Enrollment.student_id.in_(student_filter))

        for (student_id,) in student_query.all():
            link_key = (plan.id, student_id, period)
            if db.session.get(FeePlanInvoice, link_key) is not None:
                continue
            invoice = FeeInvoice(
                invoice_number=f"INV-{uuid4().hex[:12].upper()}",
                student_id=student_id,
                title=plan.title,
                amount=plan.amount,
                currency=plan.currency,
                due_date=due_date,
            )
            link = FeePlanInvoice(
                plan_id=plan.id,
                student_id=student_id,
                period=period,
                invoice=invoice,
            )
            try:
                with db.session.begin_nested():
                    db.session.add_all([invoice, link])
                    db.session.flush()
                    notify_users(
                        student_and_parent_user_ids([student_id]),
                        "fees", f"invoice-{invoice.id}", "New fee invoice",
                        f"{invoice.title} · due {due_date.isoformat()}",
                        "/academic/my-fees",
                    )
            except IntegrityError:
                existing_link = FeePlanInvoice.query.filter_by(
                    plan_id=plan.id, student_id=student_id, period=period
                ).with_for_update().first()
                if existing_link is not None:
                    continue
                raise
            created += 1

    return created
