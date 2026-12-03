"""Finance, examinations, timetables, parent access, and announcements."""

from datetime import date, time, timedelta
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from flask import abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError

from app import db, utcnow
from app.academic import bp
from app.fee_billing import generate_due_fee_plan_invoices, invoice_status as _invoice_status
from app.fee_billing import invoice_totals as _invoice_totals
from app.image_uploads import remove_image
from app.models import (
    AcademyClass, Announcement, AttendanceRecord, AuditLog, Enrollment, Exam, ExamResult,
    FeeCashReceiptRequest, FeeInvoice, FeePayment, FeePlan, HomeworkAssignment,
    LearningMaterial, PaymentChannel, ReceiptSequence, Student, Subject, Teacher,
    TimetableEntry, User, log_action,
)
from app.notifications import (
    notify_users, student_and_parent_user_ids, user_ids_with_permission,
)
from app.security import admin_required, parent_required, permission_required

WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
ANNOUNCEMENT_AUDIENCES = ("all", "student", "teacher", "parent", "staff")
CASH_CHANNEL_NAME = "Cash received at academy"


def _decimal_value(raw, label):
    try:
        raw_value = Decimal(raw)
        value = raw_value.quantize(Decimal("0.01"))
    except (InvalidOperation, TypeError):
        raise ValueError(f"Enter a valid {label}.") from None
    if not raw_value.is_finite():
        raise ValueError(f"Enter a valid {label}.")
    if value != raw_value:
        raise ValueError(f"{label.capitalize()} can have at most two decimal places.")
    return value


def _amount(raw, label):
    value = _decimal_value(raw, label)
    if not value.is_finite() or value <= 0 or value >= Decimal("100000000"):
        raise ValueError(f"{label.capitalize()} must be greater than zero.")
    return value


def _student_for_user(user):
    return Student.query.filter_by(user_id=user.id).first()


def _can_manage(permission):
    return current_user.role == "admin" or (
        current_user.role == "staff" and current_user.has_permission(permission)
    )


def _teacher_can_access_class(teacher, class_id):
    return teacher is not None and any(item.id == class_id for item in teacher.classes)


def _student_ids_for_user(user):
    if user.role == "student":
        student = _student_for_user(user)
        return [student.id] if student else []
    if user.role == "parent":
        return [student.id for student in user.children]
    return []


def _currency_value(raw):
    currency = (raw or "").strip().upper()
    if len(currency) != 3 or not currency.isascii() or not currency.isalpha():
        raise ValueError("Enter a three-letter currency code, such as USD.")
    return currency


def _cash_channel():
    channel = PaymentChannel.query.filter_by(name=CASH_CHANNEL_NAME).first()
    if channel:
        return channel

    channel = PaymentChannel(
        name=CASH_CHANNEL_NAME,
        instructions="Recorded by academy finance staff when cash is received in person.",
    )
    try:
        with db.session.begin_nested():
            db.session.add(channel)
            db.session.flush()
    except IntegrityError:
        channel = PaymentChannel.query.filter_by(name=CASH_CHANNEL_NAME).first()
        if channel is None:
            raise
    return channel


def _assign_receipt_number(payment):
    sequence = ReceiptSequence.query.filter_by(id=1).with_for_update().first()
    if sequence is None:
        largest_receipt = db.session.query(
            func.max(FeePayment.receipt_number)
        ).scalar() or 0
        sequence = ReceiptSequence(id=1, next_number=largest_receipt + 1)
        db.session.add(sequence)
        db.session.flush()
    payment.receipt_number = sequence.next_number
    sequence.next_number += 1


def _fee_plan_values(form):
    title = form.get("title", "").strip()
    fee_type = form.get("fee_type", "").strip()
    amount = _amount(form.get("amount", ""), "fee amount")
    currency = _currency_value(form.get("currency", ""))
    if not title or len(title) > 160:
        raise ValueError("Enter a fee description of at most 160 characters.")

    if fee_type == "monthly":
        class_id = form.get("class_id", type=int)
        academy_class = db.session.get(AcademyClass, class_id) if class_id else None
        due_day_raw = form.get("due_day", "").strip()
        try:
            due_day = int(due_day_raw)
        except ValueError:
            raise ValueError("Enter a monthly due day from 1 to 28.") from None
        if not academy_class:
            raise ValueError("Choose a valid class.")
        if not 1 <= due_day <= 28:
            raise ValueError("The monthly due day must be between 1 and 28.")
        return {
            "title": title, "fee_type": fee_type, "class_id": academy_class.id,
            "exam_id": None, "amount": amount, "currency": currency, "due_day": due_day,
        }

    if fee_type == "exam":
        exam_id = form.get("exam_id", type=int)
        exam = db.session.get(Exam, exam_id) if exam_id else None
        if not exam:
            raise ValueError("Choose a valid exam.")
        return {
            "title": title, "fee_type": fee_type, "class_id": exam.class_id,
            "exam_id": exam.id, "amount": amount, "currency": currency, "due_day": None,
        }

    raise ValueError("Choose monthly tuition or an exam fee.")


def _fee_plan_values_valid_for_update(plan, values):
    if plan.invoice_links:
        identity_fields = ("fee_type", "class_id", "exam_id")
        if any(getattr(plan, field) != values[field] for field in identity_fields):
            raise ValueError("A fee plan with issued invoices cannot change its type, class, or exam.")
    return values


@bp.route("/fees", methods=["GET", "POST"])
@permission_required("manage_finance")
def fees():
    if request.method == "POST":
        try:
            student_id = request.form.get("student_id", type=int)
            student = db.session.get(Student, student_id) if student_id else None
            title = request.form.get("title", "").strip()
            currency = _currency_value(request.form.get("currency", ""))
            due_date_raw = request.form.get("due_date", "").strip()
            amount = _amount(request.form.get("amount", ""), "invoice amount")
            if not student:
                raise ValueError("Choose a valid student.")
            if not title or len(title) > 160:
                raise ValueError("Enter an invoice title of at most 160 characters.")
            due_date = date.fromisoformat(due_date_raw) if due_date_raw else None
            invoice = FeeInvoice(
                invoice_number=f"INV-{uuid4().hex[:12].upper()}",
                student=student,
                title=title,
                amount=amount,
                currency=currency,
                due_date=due_date,
            )
            db.session.add(invoice)
            db.session.flush()
            notify_users(
                student_and_parent_user_ids([student.id]),
                "fees", f"invoice-{invoice.id}", "New fee invoice",
                f"{invoice.title}{' · due ' + due_date.isoformat() if due_date else ''}",
                url_for("academic.my_fees"),
            )
            log_action(current_user, "created fee invoice", f"student={student.id}, amount={amount} {currency}")
            db.session.commit()
            flash(f"Invoice {invoice.invoice_number} created.", "success")
            return redirect(url_for("academic.fees"))
        except (ValueError, InvalidOperation) as error:
            db.session.rollback()
            flash(str(error), "danger")
        except IntegrityError:
            db.session.rollback()
            flash("The invoice could not be saved because a record conflicts.", "danger")

    generate_due_fee_plan_invoices()
    db.session.commit()
    invoices = FeeInvoice.query.order_by(FeeInvoice.created_at.desc()).limit(200).all()
    students = Student.query.join(User).order_by(User.name).all()
    payments = FeePayment.query.filter_by(status="pending").order_by(FeePayment.created_at).all()
    receipt_pagination = FeePayment.query.filter(
        FeePayment.status.in_(("paid", "voided")),
    ).order_by(FeePayment.receipt_number.asc()).paginate(
        page=request.args.get("receipts_page", 1, type=int),
        per_page=50,
        error_out=False,
    )
    return render_template(
        "academic/fees.html", invoices=invoices, students=students, payments=payments,
        receipt_pagination=receipt_pagination,
        invoice_status=_invoice_status, invoice_totals=_invoice_totals,
        cash_tokens={invoice.id: uuid4().hex for invoice in invoices},
    )


@bp.route("/fee-plans", methods=["GET", "POST"])
@permission_required("manage_finance")
def fee_plans():
    if request.method == "POST":
        try:
            values = _fee_plan_values(request.form)
            plan = FeePlan(**values, created_by=current_user)
            db.session.add(plan)
            log_action(current_user, "created fee plan", f"type={plan.fee_type}, title={plan.title}")
            db.session.commit()
            flash("Fee plan created.", "success")
            return redirect(url_for("academic.fee_plans"))
        except ValueError as error:
            db.session.rollback()
            flash(str(error), "danger")
        except IntegrityError:
            db.session.rollback()
            flash("The fee plan could not be saved because a record conflicts.", "danger")

    plans = FeePlan.query.order_by(FeePlan.created_at.desc()).all()
    classes = AcademyClass.query.order_by(AcademyClass.name).all()
    exams = Exam.query.filter(Exam.exam_date >= utcnow().date()).order_by(
        Exam.exam_date, Exam.title
    ).all()
    return render_template("academic/fee_plans.html", plans=plans, classes=classes, exams=exams)


@bp.post("/fee-plans/<int:plan_id>/update")
@permission_required("manage_finance")
def update_fee_plan(plan_id):
    plan = db.session.get(FeePlan, plan_id)
    if plan is None:
        abort(404)
    try:
        values = _fee_plan_values_valid_for_update(plan, _fee_plan_values(request.form))
        for field, value in values.items():
            setattr(plan, field, value)
        log_action(current_user, "updated fee plan", f"plan={plan.id}")
        db.session.commit()
        flash("Fee plan updated. Previously issued invoices were left unchanged.", "success")
    except ValueError as error:
        db.session.rollback()
        flash(str(error), "danger")
    except IntegrityError:
        db.session.rollback()
        flash("The fee plan could not be updated because a record conflicts.", "danger")
    return redirect(url_for("academic.fee_plans"))


@bp.get("/fee-plans/<int:plan_id>/edit")
@permission_required("manage_finance")
def edit_fee_plan(plan_id):
    plan = db.session.get(FeePlan, plan_id)
    if plan is None:
        abort(404)
    classes = AcademyClass.query.order_by(AcademyClass.name).all()
    exams = Exam.query.filter(
        (Exam.exam_date >= utcnow().date()) | (Exam.id == plan.exam_id)
    ).order_by(Exam.exam_date, Exam.title).all()
    return render_template(
        "academic/edit_fee_plan.html", plan=plan, classes=classes, exams=exams
    )


@bp.post("/fee-plans/<int:plan_id>/toggle")
@permission_required("manage_finance")
def toggle_fee_plan(plan_id):
    plan = db.session.get(FeePlan, plan_id)
    if plan is None:
        abort(404)
    plan.is_active = not plan.is_active
    log_action(current_user, "changed fee plan state", f"plan={plan.id}, active={plan.is_active}")
    db.session.commit()
    flash("Fee plan status updated.", "success")
    return redirect(url_for("academic.fee_plans"))


@bp.post("/fee-plans/<int:plan_id>/delete")
@permission_required("manage_finance")
def delete_fee_plan(plan_id):
    plan = db.session.get(FeePlan, plan_id)
    if plan is None:
        abort(404)
    plan_title = plan.title
    db.session.delete(plan)
    log_action(current_user, "deleted fee plan", f"plan={plan.id}, title={plan_title}")
    db.session.commit()
    flash("Fee plan deleted. Existing invoices and receipts were preserved.", "success")
    return redirect(url_for("academic.fee_plans"))


@bp.route("/invoices/<int:invoice_id>/edit", methods=["GET", "POST"])
@permission_required("manage_finance")
def edit_invoice(invoice_id):
    invoice = FeeInvoice.query.filter_by(id=invoice_id).with_for_update().first_or_404()
    if invoice.payments:
        flash("Invoices with payment history cannot be edited.", "danger")
        return redirect(url_for("academic.fees"))
    if request.method == "POST":
        try:
            title = request.form.get("title", "").strip()
            amount = _amount(request.form.get("amount", ""), "invoice amount")
            currency = _currency_value(request.form.get("currency", ""))
            due_date_raw = request.form.get("due_date", "").strip()
            if not title or len(title) > 160:
                raise ValueError("Enter a description of at most 160 characters.")
            invoice.title = title
            invoice.amount = amount
            invoice.currency = currency
            invoice.due_date = date.fromisoformat(due_date_raw) if due_date_raw else None
            log_action(current_user, "updated fee invoice", f"invoice={invoice.id}")
            db.session.commit()
            flash("Invoice updated.", "success")
            return redirect(url_for("academic.fees"))
        except (ValueError, InvalidOperation) as error:
            db.session.rollback()
            flash(str(error), "danger")
    return render_template("academic/edit_invoice.html", invoice=invoice)


@bp.post("/invoices/<int:invoice_id>/delete")
@permission_required("manage_finance")
def delete_invoice(invoice_id):
    invoice = FeeInvoice.query.filter_by(id=invoice_id).with_for_update().first_or_404()
    if invoice.payments:
        flash("Invoices with payment history cannot be deleted.", "danger")
        return redirect(url_for("academic.fees"))
    plan_link = invoice.plan_link
    if plan_link:
        plan_link.invoice = None
        plan_link.is_dismissed = True
        db.session.flush()
    invoice_number = invoice.invoice_number
    db.session.delete(invoice)
    log_action(current_user, "deleted fee invoice", invoice_number)
    db.session.commit()
    flash("Invoice deleted. Payment history is never removed.", "success")
    return redirect(url_for("academic.fees"))


@bp.route("/payment-channels", methods=["GET", "POST"])
@permission_required("manage_finance")
def payment_channels():
    if request.method == "POST":
        action = request.form.get("action", "create")
        channel_id = request.form.get("channel_id", type=int)
        channel = db.session.get(PaymentChannel, channel_id) if action == "toggle" and channel_id else None
        if action == "toggle":
            if not channel or channel.name == CASH_CHANNEL_NAME:
                abort(404)
            channel.is_active = not channel.is_active
            log_action(current_user, "changed payment channel state", f"channel={channel.id}, active={channel.is_active}")
            db.session.commit()
            flash("Payment channel updated.", "success")
            return redirect(url_for("academic.payment_channels"))

        name = request.form.get("name", "").strip()
        instructions = request.form.get("instructions", "").strip()
        if not name or len(name) > 80 or not instructions or len(instructions) > 1000:
            flash("Enter a channel name and payment instructions (up to 1,000 characters).", "danger")
        elif name.casefold() == CASH_CHANNEL_NAME.casefold():
            flash("That channel name is reserved for cash payments recorded by finance staff.", "danger")
        else:
            db.session.add(PaymentChannel(name=name, instructions=instructions))
            log_action(current_user, "created payment channel", name)
            try:
                db.session.commit()
                flash("Payment channel added.", "success")
                return redirect(url_for("academic.payment_channels"))
            except IntegrityError:
                db.session.rollback()
                flash("A payment channel with that name already exists.", "danger")
    channels = PaymentChannel.query.filter(PaymentChannel.name != CASH_CHANNEL_NAME).order_by(
        PaymentChannel.name
    ).all()
    edit_channel_id = request.args.get("edit", type=int)
    edit_channel = db.session.get(PaymentChannel, edit_channel_id) if edit_channel_id else None
    return render_template(
        "academic/payment_channels.html", channels=channels, edit_channel=edit_channel,
    )


@bp.post("/payment-channels/<int:channel_id>/update")
@permission_required("manage_finance")
def update_payment_channel(channel_id):
    channel = db.session.get(PaymentChannel, channel_id)
    if channel is None or channel.name == CASH_CHANNEL_NAME:
        abort(404)
    name = request.form.get("name", "").strip()
    instructions = request.form.get("instructions", "").strip()
    if not name or len(name) > 80 or not instructions or len(instructions) > 1000:
        flash("Enter a channel name and payment instructions (up to 1,000 characters).", "danger")
        return redirect(url_for("academic.payment_channels", edit=channel.id))
    if name.casefold() == CASH_CHANNEL_NAME.casefold():
        flash("That channel name is reserved for cash payments recorded by finance staff.", "danger")
        return redirect(url_for("academic.payment_channels", edit=channel.id))
    channel.name = name
    channel.instructions = instructions
    log_action(current_user, "updated payment channel", f"channel={channel.id}")
    try:
        db.session.commit()
        flash("Payment channel updated.", "success")
    except IntegrityError:
        db.session.rollback()
        flash("A payment channel with that name already exists.", "danger")
        return redirect(url_for("academic.payment_channels", edit=channel.id))
    return redirect(url_for("academic.payment_channels"))


@bp.get("/my-fees")
@login_required
def my_fees():
    student_ids = _student_ids_for_user(current_user)
    if current_user.role not in ("student", "parent"):
        abort(403)
    if student_ids:
        generate_due_fee_plan_invoices(student_ids=student_ids)
        db.session.commit()
    invoices = FeeInvoice.query.filter(FeeInvoice.student_id.in_(student_ids)).order_by(
        FeeInvoice.due_date, FeeInvoice.created_at.desc()
    ).all() if student_ids else []
    today = utcnow().date()
    fee_balances = {}
    fee_balance_totals = {}
    due_reminders = []
    for invoice in invoices:
        paid, _pending, _available = _invoice_totals(invoice)
        balance = max(invoice.amount - paid, Decimal("0.00"))
        fee_balances[invoice.id] = balance
        if balance:
            fee_balance_totals[invoice.currency] = (
                fee_balance_totals.get(invoice.currency, Decimal("0.00")) + balance
            )
        if balance and invoice.due_date and invoice.due_date <= today + timedelta(days=7):
            due_reminders.append(invoice)
    channels = PaymentChannel.query.filter(
        PaymentChannel.is_active.is_(True),
        PaymentChannel.name != CASH_CHANNEL_NAME,
    ).order_by(PaymentChannel.name).all()
    return render_template(
        "academic/my_fees.html", invoices=invoices, channels=channels,
        invoice_status=_invoice_status, invoice_totals=_invoice_totals,
        fee_balances=fee_balances, fee_balance_totals=fee_balance_totals,
        due_reminders=due_reminders, today=today,
    )


@bp.post("/invoices/<int:invoice_id>/payments")
@login_required
def submit_payment(invoice_id):
    invoice = db.session.get(FeeInvoice, invoice_id)
    if invoice is None:
        abort(404)
    student_ids = _student_ids_for_user(current_user)
    if current_user.role not in ("student", "parent") or invoice.student_id not in student_ids:
        abort(403)
    channel_id = request.form.get("channel_id", type=int)
    channel = db.session.get(PaymentChannel, channel_id) if channel_id else None
    reference = request.form.get("reference", "").strip()
    try:
        amount = _amount(request.form.get("amount", ""), "payment amount")
        if not channel or not channel.is_active or channel.name.casefold() == CASH_CHANNEL_NAME.casefold():
            raise ValueError("Choose an active payment channel.")
        if not reference or len(reference) > 120:
            raise ValueError("Enter a payment reference of at most 120 characters.")
        invoice = FeeInvoice.query.filter_by(id=invoice_id).with_for_update().first_or_404()
        _paid, _pending, outstanding = _invoice_totals(invoice)
        if amount > outstanding:
            raise ValueError("The submitted payment exceeds the remaining invoice balance.")
        payment = FeePayment(
            invoice=invoice, channel=channel, amount=amount, reference=reference,
            submitted_by=current_user,
        )
        db.session.add(payment)
        db.session.flush()
        notify_users(
            user_ids_with_permission("manage_finance"),
            "fees", f"payment-submitted-{payment.id}", "Payment needs review",
            f"{invoice.invoice_number} · {amount} {invoice.currency}",
            url_for("academic.fees"),
        )
        log_action(current_user, "submitted fee payment", f"invoice={invoice.id}, amount={amount}")
        db.session.commit()
        flash("Payment submitted for academy verification.", "success")
    except ValueError as error:
        db.session.rollback()
        flash(str(error), "danger")
    return redirect(url_for("academic.my_fees"))


@bp.post("/invoices/<int:invoice_id>/cash")
@permission_required("manage_finance")
def record_cash_payment(invoice_id):
    token = request.form.get("idempotency_token", "").strip()
    if len(token) != 32 or any(character not in "0123456789abcdef" for character in token.lower()):
        flash("The cash receipt form expired. Reload the fee page and try again.", "danger")
        return redirect(url_for("academic.fees"))

    existing = db.session.get(FeeCashReceiptRequest, token)
    if existing:
        if existing.invoice_id != invoice_id:
            abort(409)
        return redirect(url_for("academic.payment_receipt", payment_id=existing.payment_id))

    invoice = FeeInvoice.query.filter_by(id=invoice_id).with_for_update().first_or_404()
    existing = FeeCashReceiptRequest.query.filter_by(token=token).with_for_update().first()
    if existing:
        if existing.invoice_id != invoice_id:
            abort(409)
        return redirect(url_for("academic.payment_receipt", payment_id=existing.payment_id))

    try:
        amount = _amount(request.form.get("amount", ""), "cash payment amount")
        _paid, _pending, available = _invoice_totals(invoice)
        if amount > available:
            raise ValueError("The cash amount exceeds the remaining invoice balance.")
        channel = _cash_channel()
        payment = FeePayment(
            invoice=invoice,
            channel=channel,
            amount=amount,
            reference=f"CASH-{uuid4().hex[:12].upper()}",
            status="paid",
            submitted_by=current_user,
            reviewed_by=current_user,
            reviewed_at=utcnow(),
        )
        db.session.add(payment)
        _assign_receipt_number(payment)
        db.session.flush()
        db.session.add(FeeCashReceiptRequest(
            token=token,
            invoice_id=invoice.id,
            payment_id=payment.id,
        ))
        notify_users(
            student_and_parent_user_ids([invoice.student_id]),
            "fees", f"payment-reviewed-{payment.id}", "Cash payment recorded",
            f"{invoice.invoice_number} · {amount} {invoice.currency}",
            url_for("academic.my_fees"),
        )
        log_action(
            current_user, "recorded cash fee payment",
            f"invoice={invoice.id}, payment={payment.id}, amount={amount}",
        )
        db.session.commit()
        flash("Cash payment recorded and receipt created.", "success")
        return redirect(url_for("academic.payment_receipt", payment_id=payment.id))
    except ValueError as error:
        db.session.rollback()
        flash(str(error), "danger")
    except IntegrityError:
        db.session.rollback()
        existing = FeeCashReceiptRequest.query.filter_by(token=token).with_for_update().first()
        if existing and existing.invoice_id == invoice_id:
            return redirect(url_for("academic.payment_receipt", payment_id=existing.payment_id))
        flash("The cash payment could not be saved. Check the invoice balance and try again.", "danger")
    return redirect(url_for("academic.fees"))


@bp.post("/payments/<int:payment_id>/review")
@permission_required("manage_finance")
def review_payment(payment_id):
    payment = FeePayment.query.filter_by(id=payment_id).with_for_update().first_or_404()
    action = request.form.get("action")
    if payment.status != "pending" or action not in ("approve", "reject"):
        abort(400)
    if action == "approve":
        invoice = FeeInvoice.query.filter_by(id=payment.invoice_id).with_for_update().first_or_404()
        paid = sum(
            (entry.amount for entry in invoice.payments if entry.status == "paid"),
            Decimal("0.00"),
        )
        if paid + payment.amount > invoice.amount:
            flash("This payment would overpay the invoice; reject it and contact the student.", "danger")
            return redirect(url_for("academic.fees"))
        payment.status = "paid"
        _assign_receipt_number(payment)
    else:
        payment.status = "rejected"
    payment.reviewed_by = current_user
    payment.reviewed_at = utcnow()
    notify_users(
        student_and_parent_user_ids([payment.invoice.student_id]),
        "fees", f"payment-reviewed-{payment.id}", "Payment status updated",
        f"{payment.invoice.invoice_number} · {payment.status}",
        url_for("academic.my_fees"),
    )
    log_action(current_user, f"{action} fee payment", f"payment={payment.id}")
    db.session.commit()
    flash("Payment review saved.", "success")
    return redirect(url_for("academic.fees"))


@bp.get("/payments/<int:payment_id>/receipt")
@permission_required("manage_finance")
def payment_receipt(payment_id):
    payment = db.session.get(FeePayment, payment_id)
    if payment is None or payment.status not in ("paid", "voided"):
        abort(404)
    return render_template("academic/payment_receipt.html", payment=payment)


@bp.route("/payments/<int:payment_id>/edit", methods=["GET", "POST"])
@permission_required("manage_finance")
def edit_payment(payment_id):
    payment = FeePayment.query.filter_by(id=payment_id).with_for_update().first_or_404()
    if payment.status != "paid":
        abort(404)
    channels = PaymentChannel.query.order_by(PaymentChannel.name).all()
    if request.method == "POST":
        try:
            amount = _amount(request.form.get("amount", ""), "payment amount")
            reference = request.form.get("reference", "").strip()
            channel = db.session.get(PaymentChannel, request.form.get("channel_id", type=int))
            if not channel or (not channel.is_active and channel.id != payment.channel_id):
                raise ValueError("Choose an active payment channel.")
            if not reference or len(reference) > 120:
                raise ValueError("Enter a payment reference of at most 120 characters.")
            other_paid = sum(
                (entry.amount for entry in payment.invoice.payments
                 if entry.status == "paid" and entry.id != payment.id),
                Decimal("0.00"),
            )
            if amount + other_paid > payment.invoice.amount:
                raise ValueError("The edited payment exceeds the remaining invoice balance.")
            previous = (
                f"amount={payment.amount}, channel={payment.channel.name}, "
                f"reference={payment.reference}"
            )
            payment.amount = amount
            payment.reference = reference
            payment.channel = channel
            log_action(
                current_user, "edited payment receipt",
                f"payment={payment.id}; receipt={payment.receipt_number}; "
                f"before=({previous}); after=(amount={amount}, "
                f"channel={channel.name}, reference={reference})",
            )
            db.session.commit()
            flash("Payment and receipt details updated. The receipt number was preserved.", "success")
            return redirect(url_for("academic.payment_receipt", payment_id=payment.id))
        except ValueError as error:
            db.session.rollback()
            flash(str(error), "danger")
    return render_template(
        "academic/edit_payment.html", payment=payment, channels=channels,
    )


@bp.post("/payments/<int:payment_id>/void")
@permission_required("manage_finance")
def void_payment(payment_id):
    payment = FeePayment.query.filter_by(id=payment_id).with_for_update().first_or_404()
    reason = request.form.get("reason", "").strip()
    if payment.status != "paid" or len(reason) < 5 or len(reason) > 300:
        flash("Only confirmed payments can be voided. Enter a reason of 5 to 300 characters.", "danger")
        return redirect(url_for("academic.fees"))
    payment.status = "voided"
    payment.reviewed_by = current_user
    payment.reviewed_at = utcnow()
    log_action(
        current_user, "voided payment receipt",
        f"payment={payment.id}; receipt={payment.receipt_number}; reason={reason}",
    )
    db.session.commit()
    flash("Payment voided. Its receipt number and audit history have been preserved.", "success")
    return redirect(url_for("academic.fees"))


@bp.route("/exams", methods=["GET", "POST"])
@login_required
def exams():
    can_manage = _can_manage("manage_exams")
    if request.method == "POST":
        if not can_manage:
            abort(403)
        try:
            academy_class = db.session.get(AcademyClass, request.form.get("class_id", type=int))
            subject = db.session.get(Subject, request.form.get("subject_id", type=int))
            title = request.form.get("title", "").strip()
            exam_date = date.fromisoformat(request.form.get("exam_date", ""))
            total_marks = _amount(request.form.get("total_marks", ""), "total marks")
            if not academy_class or not subject:
                raise ValueError("Choose a valid class and subject.")
            if not Enrollment.query.filter_by(class_id=academy_class.id, subject_id=subject.id).first():
                raise ValueError("The selected class has no enrollment for this subject.")
            if not title or len(title) > 160:
                raise ValueError("Enter an exam title of at most 160 characters.")
            exam = Exam(
                academy_class=academy_class, subject=subject, title=title,
                exam_date=exam_date, total_marks=total_marks, created_by=current_user,
            )
            db.session.add(exam)
            db.session.flush()
            student_ids = [
                student_id for (student_id,) in db.session.query(Enrollment.student_id).filter_by(
                    class_id=academy_class.id, subject_id=subject.id,
                ).all()
            ]
            notify_users(
                student_and_parent_user_ids(student_ids),
                "exams", f"exam-{exam.id}", "Exam scheduled",
                f"{exam.title} · {exam.exam_date.isoformat()}",
                url_for("academic.exams"),
            )
            log_action(current_user, "created exam", title)
            db.session.commit()
            flash("Exam scheduled.", "success")
            return redirect(url_for("academic.exams"))
        except ValueError as error:
            db.session.rollback()
            flash(str(error), "danger")

    query = Exam.query
    if current_user.role == "teacher":
        teacher = Teacher.query.filter_by(user_id=current_user.id).first()
        class_ids = [item.id for item in teacher.classes] if teacher else []
        query = query.filter(Exam.class_id.in_(class_ids))
    elif current_user.role == "student":
        student = _student_for_user(current_user)
        enrolled = [(item.class_id, item.subject_id) for item in student.enrollments] if student else []
        query = query.filter(or_(*[
            (Exam.class_id == class_id) & (Exam.subject_id == subject_id)
            for class_id, subject_id in enrolled
        ])) if enrolled else query.filter(Exam.id == -1)
    elif current_user.role == "parent":
        enrolled = {
            (item.class_id, item.subject_id)
            for child in current_user.children for item in child.enrollments
        }
        query = query.filter(or_(*[
            (Exam.class_id == class_id) & (Exam.subject_id == subject_id)
            for class_id, subject_id in enrolled
        ])) if enrolled else query.filter(Exam.id == -1)
    elif current_user.role == "staff" and not can_manage:
        abort(403)
    elif current_user.role not in ("admin", "staff"):
        abort(403)
    items = query.order_by(Exam.exam_date.desc()).all()
    return render_template(
        "academic/exams.html", exams=items, can_manage=can_manage,
        classes=AcademyClass.query.order_by(AcademyClass.name).all(),
        subjects=Subject.query.order_by(Subject.name).all(),
    )


@bp.route("/exams/<int:exam_id>/results", methods=["GET", "POST"])
@login_required
def exam_results(exam_id):
    exam = db.session.get(Exam, exam_id)
    if exam is None:
        abort(404)
    teacher = Teacher.query.filter_by(user_id=current_user.id).first() if current_user.role == "teacher" else None
    can_manage = _can_manage("manage_exams") or (
        current_user.role == "teacher" and _teacher_can_access_class(teacher, exam.class_id)
    )
    if not can_manage:
        abort(403)
    enrollments = Enrollment.query.filter_by(
        class_id=exam.class_id, subject_id=exam.subject_id
    ).all()
    students = sorted((item.student for item in enrollments), key=lambda student: student.user.name.lower())
    if request.method == "POST":
        try:
            for student in students:
                raw_marks = request.form.get(f"marks_{student.id}", "").strip()
                if not raw_marks:
                    continue
                marks = _decimal_value(raw_marks, f"mark for {student.user.name}")
                if marks < 0 or marks > exam.total_marks:
                    raise ValueError(f"Marks must be between 0 and {exam.total_marks} for {student.user.name}.")
            for student in students:
                raw_marks = request.form.get(f"marks_{student.id}", "").strip()
                if not raw_marks:
                    continue
                result = ExamResult.query.filter_by(exam_id=exam.id, student_id=student.id).first()
                if result is None:
                    result = ExamResult(
                        exam=exam, student=student, updated_by=current_user,
                        marks_obtained=_decimal_value(raw_marks, f"mark for {student.user.name}"),
                    )
                    db.session.add(result)
                else:
                    result.marks_obtained = _decimal_value(raw_marks, f"mark for {student.user.name}")
                    result.updated_by = current_user
                result.remarks = request.form.get(f"remarks_{student.id}", "").strip()[:500] or None
                notify_users(
                    student_and_parent_user_ids([student.id]),
                    "exams", f"exam-result-{exam.id}-{student.id}", "Exam result available",
                    f"{exam.title} · {result.marks_obtained} / {exam.total_marks}",
                    url_for("academic.my_results"),
                )
            log_action(current_user, "updated exam results", f"exam={exam.id}")
            db.session.commit()
            flash("Exam results saved.", "success")
            return redirect(url_for("academic.exam_results", exam_id=exam.id))
        except (InvalidOperation, ValueError) as error:
            db.session.rollback()
            flash(str(error) or "Enter valid marks.", "danger")
    results = {result.student_id: result for result in exam.results}
    return render_template("academic/exam_results.html", exam=exam, students=students, results=results)


@bp.get("/my-results")
@login_required
def my_results():
    student_ids = _student_ids_for_user(current_user)
    if current_user.role not in ("student", "parent"):
        abort(403)
    results = ExamResult.query.filter(ExamResult.student_id.in_(student_ids)).order_by(
        ExamResult.updated_at.desc()
    ).all() if student_ids else []
    return render_template("academic/my_results.html", results=results)


@bp.route("/timetable", methods=["GET", "POST"])
@login_required
def timetable():
    can_manage = _can_manage("manage_timetable")
    if request.method == "POST":
        if not can_manage:
            abort(403)
        try:
            class_id = request.form.get("class_id", type=int)
            subject_id = request.form.get("subject_id", type=int)
            teacher_id = request.form.get("teacher_id", type=int)
            weekday = request.form.get("weekday", type=int)
            start_time = time.fromisoformat(request.form.get("start_time", ""))
            end_time = time.fromisoformat(request.form.get("end_time", ""))
            if (
                not class_id or not subject_id
                or not db.session.get(AcademyClass, class_id)
                or not db.session.get(Subject, subject_id)
            ):
                raise ValueError("Choose a valid class and subject.")
            teacher = db.session.get(Teacher, teacher_id) if teacher_id else None
            if not teacher or not _teacher_can_access_class(teacher, class_id):
                raise ValueError("The selected teacher must be assigned to this class.")
            if weekday not in range(7) or start_time >= end_time:
                raise ValueError("Choose a weekday and a valid time range.")
            if not Enrollment.query.filter_by(class_id=class_id, subject_id=subject_id).first():
                raise ValueError("The selected class has no enrollment for this subject.")
            room = request.form.get("room", "").strip()[:80] or None
            conflict_conditions = [
                TimetableEntry.class_id == class_id,
                TimetableEntry.teacher_id == teacher_id,
            ]
            if room:
                conflict_conditions.append(TimetableEntry.room == room)
            overlap = TimetableEntry.query.filter(
                TimetableEntry.weekday == weekday,
                TimetableEntry.start_time < end_time,
                TimetableEntry.end_time > start_time,
                or_(*conflict_conditions),
            ).first()
            if overlap:
                raise ValueError("That class, teacher, or room already has a timetable entry at this time.")
            entry = TimetableEntry(
                class_id=class_id, subject_id=subject_id, teacher_id=teacher_id,
                weekday=weekday, start_time=start_time, end_time=end_time,
                room=room,
            )
            db.session.add(entry)
            log_action(current_user, "created timetable entry", f"class={class_id}, weekday={weekday}")
            db.session.commit()
            flash("Timetable entry added.", "success")
            return redirect(url_for("academic.timetable"))
        except ValueError as error:
            db.session.rollback()
            flash(str(error), "danger")

    query = TimetableEntry.query
    if current_user.role == "teacher":
        teacher = Teacher.query.filter_by(user_id=current_user.id).first()
        query = query.filter_by(teacher_id=teacher.id if teacher else -1)
    elif current_user.role == "student":
        student = _student_for_user(current_user)
        enrolled = {(item.class_id, item.subject_id) for item in student.enrollments} if student else set()
        query = query.filter(or_(*[
            (TimetableEntry.class_id == class_id) & (TimetableEntry.subject_id == subject_id)
            for class_id, subject_id in enrolled
        ])) if enrolled else query.filter(TimetableEntry.id == -1)
    elif current_user.role == "parent":
        enrolled = {
            (enrollment.class_id, enrollment.subject_id)
            for child in current_user.children for enrollment in child.enrollments
        }
        query = query.filter(or_(*[
            (TimetableEntry.class_id == class_id) & (TimetableEntry.subject_id == subject_id)
            for class_id, subject_id in enrolled
        ])) if enrolled else query.filter(TimetableEntry.id == -1)
    elif current_user.role == "staff" and not can_manage:
        abort(403)
    elif current_user.role not in ("admin", "staff"):
        abort(403)
    entries = query.order_by(TimetableEntry.weekday, TimetableEntry.start_time).all()
    return render_template(
        "academic/timetable.html", entries=entries, can_manage=can_manage, weekdays=WEEKDAYS,
        classes=AcademyClass.query.order_by(AcademyClass.name).all(),
        subjects=Subject.query.order_by(Subject.name).all(),
        teachers=Teacher.query.join(User).order_by(User.name).all(),
    )


@bp.route("/parents", methods=["GET", "POST"])
@permission_required("manage_parents")
def parents():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        student_ids = {int(value) for value in request.form.getlist("student_ids") if value.isdigit()}
        students = Student.query.filter(Student.id.in_(student_ids)).all() if student_ids else []
        if not name or len(name) > 120 or not username or len(username) > 64:
            flash("Enter a parent name and username within the length limits.", "danger")
        elif len(password) < 10:
            flash("Use a temporary password with at least 10 characters.", "danger")
        elif User.query.filter_by(username=username).first():
            flash("That username is already in use.", "danger")
        elif not students or len(students) != len(student_ids):
            flash("Link the parent to at least one valid student.", "danger")
        else:
            parent = User(name=name, username=username, role="parent", must_change_password=True)
            parent.set_password(password)
            parent.children = students
            db.session.add(parent)
            try:
                db.session.flush()
                log_action(
                    current_user, "created parent account",
                    f"parent_id={parent.id}; username={username}",
                )
                db.session.commit()
                flash("Parent account created and linked to students.", "success")
                return redirect(url_for("academic.parents"))
            except IntegrityError:
                db.session.rollback()
                flash("The parent account could not be created.", "danger")
    parent_accounts = User.query.filter_by(role="parent").order_by(User.name).all()
    students = Student.query.join(User).order_by(User.name).all()
    removed_parent_ids = {
        parent.id for parent in parent_accounts
        if not parent.is_active and parent.username.startswith(f"removed-parent-{parent.id}-")
    }
    return render_template(
        "academic/parents.html", parents=parent_accounts, students=students,
        removed_parent_ids=removed_parent_ids,
    )


@bp.post("/parents/<int:parent_id>/delete")
@admin_required
def delete_parent(parent_id):
    parent = User.query.filter_by(id=parent_id, role="parent").first_or_404()
    if not parent.is_active and parent.username.startswith(f"removed-parent-{parent.id}-"):
        flash("This parent account was already removed.", "warning")
        return redirect(url_for("academic.parents"))

    original_username = parent.username
    profile_image = parent.profile.image_filename if parent.profile else None
    parent.children = []
    parent.name = f"Removed parent account #{parent.id}"
    parent.username = f"removed-parent-{parent.id}-{uuid4().hex}"
    parent.email = None
    parent.is_active = False
    parent.must_change_password = False
    parent.set_password(uuid4().hex)
    if parent.profile:
        db.session.delete(parent.profile)
    creation_audit = AuditLog.query.filter_by(
        action="created parent account",
        details=f"parent_id={parent.id}; username={original_username}",
    ).order_by(AuditLog.id.desc()).first()
    if creation_audit is None:
        creation_audit = AuditLog.query.filter_by(
            action="created parent account", details=original_username,
        ).order_by(AuditLog.id.desc()).first()
    if creation_audit:
        creation_audit.details = f"parent_id={parent.id}; username removed"
    log_action(
        current_user, "deleted parent account",
        f"parent_id={parent.id}; access removed; historical records retained",
    )
    db.session.commit()
    remove_image(current_app.config["ACADEMY_PROFILE_UPLOAD_FOLDER"], profile_image, "profile-")
    flash(
        "Parent access was removed and student links cleared. Payment and audit history were retained.",
        "success",
    )
    return redirect(url_for("academic.parents"))


@bp.get("/parent")
@parent_required
def parent_portal():
    children = current_user.children
    student_ids = [child.id for child in children]
    if student_ids:
        generate_due_fee_plan_invoices(student_ids=student_ids)
        db.session.commit()
    invoices = FeeInvoice.query.filter(FeeInvoice.student_id.in_(student_ids)).order_by(
        FeeInvoice.due_date
    ).all() if student_ids else []
    fee_balance_totals = {}
    for invoice in invoices:
        paid, _pending, _available = _invoice_totals(invoice)
        balance = max(invoice.amount - paid, Decimal("0.00"))
        if balance:
            fee_balance_totals[invoice.currency] = (
                fee_balance_totals.get(invoice.currency, Decimal("0.00")) + balance
            )
    results = ExamResult.query.filter(ExamResult.student_id.in_(student_ids)).order_by(
        ExamResult.updated_at.desc()
    ).limit(50).all() if student_ids else []
    records = AttendanceRecord.query.filter(AttendanceRecord.student_id.in_(student_ids)).order_by(
        AttendanceRecord.id.desc()
    ).limit(50).all() if student_ids else []
    enrollments = [
        enrollment for child in children for enrollment in child.enrollments
    ]
    enrolled_pairs = {(item.class_id, item.subject_id) for item in enrollments}
    pair_filters = [
        (Exam.class_id == class_id) & (Exam.subject_id == subject_id)
        for class_id, subject_id in enrolled_pairs
    ]
    upcoming_exams = Exam.query.filter(
        or_(*pair_filters), Exam.exam_date >= utcnow().date(),
    ).order_by(Exam.exam_date, Exam.title).limit(10).all() if pair_filters else []
    learning_filters = [
        (HomeworkAssignment.class_id == class_id)
        & (HomeworkAssignment.subject_id == subject_id)
        for class_id, subject_id in enrolled_pairs
    ]
    assignments = HomeworkAssignment.query.filter(
        or_(*learning_filters),
    ).order_by(HomeworkAssignment.due_date, HomeworkAssignment.created_at.desc()).limit(20).all() if learning_filters else []
    materials = LearningMaterial.query.filter(
        or_(*[
            (LearningMaterial.class_id == class_id)
            & (LearningMaterial.subject_id == subject_id)
            for class_id, subject_id in enrolled_pairs
        ]),
    ).order_by(LearningMaterial.created_at.desc()).limit(20).all() if enrolled_pairs else []
    announcements = Announcement.query.filter(
        Announcement.is_published.is_(True),
        Announcement.audience.in_(("all", "parent")),
    ).order_by(Announcement.created_at.desc()).limit(10).all()
    return render_template(
        "academic/parent_portal.html", children=children, invoices=invoices,
        results=results, records=records, invoice_status=_invoice_status,
        fee_balance_totals=fee_balance_totals, upcoming_exams=upcoming_exams,
        assignments=assignments, materials=materials, announcements=announcements,
    )


@bp.route("/announcements", methods=["GET", "POST"])
@login_required
def announcements():
    can_manage = _can_manage("manage_announcements")
    if request.method == "POST":
        if not can_manage:
            abort(403)
        title = request.form.get("title", "").strip()
        body = request.form.get("body", "").strip()
        audience = request.form.get("audience", "")
        if not title or len(title) > 160 or not body or len(body) > 5000:
            flash("Enter a title and announcement text (up to 5,000 characters).", "danger")
        elif audience not in ANNOUNCEMENT_AUDIENCES:
            flash("Choose a valid announcement audience.", "danger")
        else:
            announcement = Announcement(
                title=title, body=body, audience=audience, created_by=current_user,
            )
            db.session.add(announcement)
            db.session.flush()
            recipients = {
                user.id for user in User.query.filter_by(is_active=True).all()
                if audience == "all" or user.role == audience
            }
            recipients.discard(current_user.id)
            notify_users(
                recipients, "announcements", f"announcement-{announcement.id}",
                "Academy announcement", title,
                url_for("academic.announcements"),
            )
            log_action(current_user, "published announcement", title)
            db.session.commit()
            flash("Announcement published.", "success")
            return redirect(url_for("academic.announcements"))
    query = Announcement.query.filter_by(is_published=True)
    if current_user.role not in ("admin", "staff"):
        query = query.filter(Announcement.audience.in_(("all", current_user.role)))
    elif not can_manage:
        query = query.filter(Announcement.audience.in_(("all", current_user.role)))
    items = query.order_by(Announcement.created_at.desc()).all()
    return render_template(
        "academic/announcements.html", announcements=items, can_manage=can_manage,
        audiences=ANNOUNCEMENT_AUDIENCES,
    )
