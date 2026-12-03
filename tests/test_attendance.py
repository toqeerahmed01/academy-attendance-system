from io import BytesIO
from datetime import date, datetime, timedelta
import os
import re
import struct
import zlib

import pytest

from app import db, utcnow
from app.admin.routes import _mysql_backup, _restore_mysql_backup
from app.attendance import close_expired_sessions, close_session, generate_code, submit_code
from app.fee_billing import generate_due_fee_plan_invoices
from app.image_uploads import save_image_upload
from app.models import (
    AcademicYear, AcademyClass, Announcement, AuditLog, AttendanceRecord,
    AttendanceSession, Enrollment, Exam, ExamResult, FeeCashReceiptRequest,
    Expense, FeeInvoice, FeePayment, FeePlan, FeePlanInvoice, HomeworkAssignment,
    Notification, PaymentChannel, Permission, Setting, Staff, StaffAttendance,
    Student, Subject, Teacher, TimetableEntry, User, UserPermission, UserProfile,
)
from app.permissions import PERMISSIONS
from werkzeug.datastructures import FileStorage


def png_image():
    def png_chunk(kind, data):
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)

    return (
        b"\x89PNG\r\n\x1a\n"
        + png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
        + png_chunk(b"IDAT", zlib.compress(b"\x00\x00\x00\x00\x00"))
        + png_chunk(b"IEND", b"")
    )


def create_academy():
    admin = User(name="Admin", username="admin", role="admin")
    admin.set_password("AdminPassword123!")
    teacher_user = User(name="Teacher", username="teacher", role="teacher")
    teacher_user.set_password("TeacherPassword123!")
    student_user = User(name="Student", username="student", role="student")
    student_user.set_password("StudentPassword123!")
    academy_class = AcademyClass(name="Class A")
    subject = Subject(name="Science")
    db.session.add_all([admin, teacher_user, student_user, academy_class, subject])
    db.session.flush()
    teacher = Teacher(user=teacher_user, classes=[academy_class])
    student = Student(user=student_user, roll_no="A-1")
    db.session.add_all([teacher, student])
    db.session.flush()
    enrollment = Enrollment(student=student, academy_class=academy_class, subject=subject)
    session = AttendanceSession(
        academy_class=academy_class, subject=subject, teacher=teacher, code="123456",
        start_time=utcnow(), end_time=utcnow() + timedelta(minutes=10), status="open",
    )
    db.session.add_all([enrollment, session])
    db.session.commit()
    return student_user, student, session


def test_code_is_six_random_digits():
    codes = {generate_code() for _ in range(20)}
    assert all(len(code) == 6 and code.isdigit() for code in codes)
    assert len(codes) > 1


def test_expired_sessions_are_closed(app):
    _user, student, session = create_academy()
    session.end_time = utcnow() - timedelta(seconds=1)
    close_expired_sessions()
    db.session.commit()
    assert session.status == "closed"
    assert AttendanceRecord.query.filter_by(session_id=session.id, student_id=student.id).one().status == "absent"


def test_student_can_submit_only_once_per_session(app):
    user, student, session = create_academy()
    record, message, category = submit_code(user, session.code, "192.168.1.12")
    assert record.status == "present"
    assert category == "success"
    duplicate, message, category = submit_code(user, session.code, "192.168.1.12")
    assert duplicate is None
    assert "already" in message
    assert category == "warning"
    assert AttendanceRecord.query.filter_by(session_id=session.id, student_id=student.id).count() == 1


def test_expired_code_is_rejected(app):
    user, _student, session = create_academy()
    session.end_time = utcnow() - timedelta(seconds=1)
    db.session.commit()
    record, message, category = submit_code(user, session.code)
    assert record is None
    assert "expired" in message
    assert category == "danger"


def test_wrong_codes_trigger_temporary_lockout(app):
    user, _student, session = create_academy()
    for _ in range(5):
        record, _message, category = submit_code(user, "000000")
        assert record is None
        assert category == "danger"
    record, message, category = submit_code(user, session.code)
    assert record is None
    assert "lockout" in message
    assert category == "danger"


def test_closing_session_marks_unsubmitted_students_absent(app):
    _user, student, session = create_academy()
    close_session(session)
    db.session.commit()
    record = AttendanceRecord.query.filter_by(session_id=session.id, student_id=student.id).one()
    assert record.status == "absent"
    assert record.timestamp is None


def test_staff_without_permission_cannot_manage_students(client, app):
    with app.app_context():
        staff = User(name="Staff", username="staff", role="staff")
        staff.set_password("StaffPassword123!")
        db.session.add(staff)
        db.session.commit()
    response = client.post("/login", data={"username": "staff", "password": "StaffPassword123!"})
    assert response.status_code == 302
    response = client.get("/admin/manage/students")
    assert response.status_code == 403
    assert client.get("/admin/admissions").status_code == 403


def test_admin_can_grant_staff_admissions_access_and_admit_students(client, app):
    with app.app_context():
        admin = User(name="Admin", username="admin", role="admin")
        admin.set_password("AdminPassword123!")
        staff_user = User(
            name="Accountant", username="accountant", role="staff", is_active=True,
        )
        staff_user.set_password("AccountantPassword123!")
        academy_class = AcademyClass(name="Admissions Class")
        subject = Subject(name="Admissions Subject")
        db.session.add_all([admin, staff_user, academy_class, subject])
        db.session.add(Setting(key="academy_name", value="Northside Academy"))
        db.session.add_all([
            Permission(name=name, description=description)
            for name, description in PERMISSIONS.items()
        ])
        db.session.commit()
        staff_id = staff_user.id
        class_subject = f"{academy_class.id}:{subject.id}"

    client.post("/login", data={"username": "admin", "password": "AdminPassword123!"})
    permissions_page = client.get(f"/admin/staff/{staff_id}/permissions")
    assert permissions_page.status_code == 200
    assert b"manage_admissions" in permissions_page.data
    assert client.post(f"/admin/staff/{staff_id}/permissions", data={
        "permissions": ["manage_admissions"],
    }).status_code == 302
    client.post("/logout")

    client.post("/login", data={
        "username": "accountant", "password": "AccountantPassword123!",
    })
    admissions_page = client.get("/admin/admissions")
    assert admissions_page.status_code == 200
    assert b"Northside Academy admissions" in admissions_page.data
    assert b"Admit student" in admissions_page.data
    assert client.get("/admin/manage/students").status_code == 403

    response = client.post("/admin/admissions", data={
        "name": "New Admission",
        "username": "newadmission",
        "email": "",
        "password": "Temporary123!",
        "roll_no": "N-100",
        "phone": "",
        "guardian": "",
        "batch_id": "",
        "class_subjects": [class_subject],
    })
    assert response.status_code == 302
    with app.app_context():
        user = User.query.filter_by(username="newadmission").one()
        student = Student.query.filter_by(user_id=user.id).one()
        assert user.role == "student"
        assert user.is_active is True
        assert user.must_change_password is True
        assert user.check_password("Temporary123!")
        assert student.roll_no == "N-100"
        enrollment = Enrollment.query.filter_by(student_id=student.id).one()
        assert enrollment.class_id == academy_class.id
        assert enrollment.subject_id == subject.id


def test_staff_can_self_serve_attendance_without_management_permission(client, app):
    with app.app_context():
        staff_user = User(name="Office Staff", username="office", role="staff")
        staff_user.set_password("StaffPassword123!")
        db.session.add(staff_user)
        db.session.flush()
        db.session.add(Staff(user=staff_user, title="Office"))
        db.session.commit()

    client.post("/login", data={"username": "office", "password": "StaffPassword123!"})
    assert client.get("/staff/").status_code == 200
    assert client.post("/staff/attendance/check-in").status_code == 302
    with app.app_context():
        attendance = StaffAttendance.query.one()
        assert attendance.user.username == "office"
        assert attendance.check_out is None
    assert client.post("/staff/attendance/check-out").status_code == 302
    with app.app_context():
        assert StaffAttendance.query.one().check_out is not None
    assert client.get("/admin/manage/students").status_code == 403


def test_user_can_update_only_own_profile(client, app):
    student_user, student, _session = create_academy()
    student_id, user_id = student.id, student_user.id
    client.post("/login", data={"username": "student", "password": "StudentPassword123!"})
    response = client.post("/profile", data={
        "name": "Updated Student", "email": "updated.student@example.com",
        "phone": "555-0123",
    })
    assert response.status_code == 302
    with app.app_context():
        student_user = db.session.get(User, user_id)
        student = db.session.get(Student, student_id)
        assert student_user.name == "Updated Student"
        assert student_user.email == "updated.student@example.com"
        assert student.phone == "555-0123"


def test_teacher_learning_content_and_notifications_are_class_scoped(client, app):
    _student_user, student, _session = create_academy()
    student_id = student.id
    with app.app_context():
        student = db.session.get(Student, student_id)
        enrollment = Enrollment.query.filter_by(student_id=student_id).one()
        class_subject = f"{enrollment.class_id}:{enrollment.subject_id}"
        parent = User(name="Student Parent", username="parent", role="parent")
        parent.set_password("ParentPassword123!")
        other_user = User(name="Other Student", username="other", role="student")
        other_user.set_password("OtherPassword123!")
        other_class = AcademyClass(name="Class B")
        subject = Subject.query.filter_by(name="Science").one()
        db.session.add_all([parent, other_user, other_class])
        db.session.flush()
        other_student = Student(user=other_user, roll_no="B-1")
        db.session.add(other_student)
        db.session.flush()
        db.session.add(Enrollment(
            student=other_student, academy_class=other_class, subject=subject,
        ))
        parent.children.append(student)
        db.session.commit()

    client.post("/login", data={"username": "teacher", "password": "TeacherPassword123!"})
    assert client.get("/teacher/").status_code == 200
    assert b"Student" in client.get("/search?q=Student").data
    response = client.post("/academic/learning", data={
        "action": "assignment", "class_subject": class_subject,
        "title": "Science review", "instructions": "Review chapter one.",
    })
    assert response.status_code == 302
    with app.app_context():
        assert HomeworkAssignment.query.one().title == "Science review"
        parent_notification = Notification.query.join(User).filter(
            User.username == "parent",
        ).one()
        student_notification = Notification.query.join(User).filter(
            User.username == "student",
        ).one()
        assert parent_notification.id != student_notification.id
        recipient_names = {
            item.recipient.username for item in Notification.query.all()
        }
        assert recipient_names == {"student", "parent"}

    response = client.post("/academic/learning", data={
        "action": "material", "class_subject": class_subject, "title": "Missing file",
    })
    assert response.status_code == 200
    assert b"Choose a learning material file to upload" in response.data

    client.post("/logout")
    client.post("/login", data={"username": "parent", "password": "ParentPassword123!"})
    assert b"Science review" in client.get("/academic/notifications").data
    assert client.post(
        f"/academic/notifications/{student_notification.id}/read",
    ).status_code == 404

    client.post("/logout")
    client.post("/login", data={"username": "other", "password": "OtherPassword123!"})
    response = client.get("/academic/learning")
    assert response.status_code == 200
    assert b"Science review" not in response.data


def test_academic_years_filter_admin_dashboard_without_changing_records(client, app):
    _student_user, student, _session = create_academy()
    with app.app_context():
        admin = User.query.filter_by(role="admin").one()
        academy_class = AcademyClass.query.filter_by(name="Class A").one()
        subject = Subject.query.filter_by(name="Science").one()
        db.session.add_all([
            Exam(
                academy_class=academy_class, subject=subject, title="Included exam",
                exam_date=date.today() + timedelta(days=5), total_marks=100,
                created_by=admin,
            ),
            Exam(
                academy_class=academy_class, subject=subject, title="Outside exam",
                exam_date=date.today() - timedelta(days=400), total_marks=100,
                created_by=admin,
            ),
        ])
        original_student_count = Student.query.count()
        db.session.commit()

    client.post("/login", data={"username": "admin", "password": "AdminPassword123!"})
    response = client.post("/admin/academic-years", data={
        "name": "Current year",
        "start_date": date.today().isoformat(),
        "end_date": (date.today() + timedelta(days=30)).isoformat(),
        "is_current": "on",
    })
    assert response.status_code == 302
    response = client.get("/admin/")
    assert response.status_code == 200
    assert b"Included exam" in response.data
    assert b"Outside exam" not in response.data
    with app.app_context():
        assert AcademicYear.query.one().is_current
        assert Student.query.count() == original_student_count


def test_finance_expenses_are_recorded_and_voided_without_deletion(client, app):
    create_academy()
    client.post("/login", data={"username": "admin", "password": "AdminPassword123!"})
    response = client.get("/academic/expenses")
    assert response.status_code == 200
    assert f'value="{utcnow().date().isoformat()}"'.encode() in response.data
    response = client.post("/academic/expenses", data={
        "category": "Supplies", "description": "Classroom books",
        "amount": "25.50", "currency": "USD", "spent_on": date.today().isoformat(),
    })
    assert response.status_code == 302
    with app.app_context():
        expense = Expense.query.one()
        expense_id = expense.id
        assert expense.amount == 25.50
    assert client.post(f"/academic/expenses/{expense_id}/void").status_code == 302
    with app.app_context():
        expense = db.session.get(Expense, expense_id)
        assert expense.is_voided


def test_admin_can_create_student_account(client, app):
    with app.app_context():
        admin = User(name="Admin", username="admin", role="admin")
        admin.set_password("AdminPassword123!")
        db.session.add(admin)
        db.session.commit()
    client.post("/login", data={"username": "admin", "password": "AdminPassword123!"})

    response = client.post("/admin/manage/students", data={
        "name": "New Student",
        "username": "newstudent",
        "password": "Temporary123!",
        "roll_no": "R-100",
        "email": "",
        "batch_id": "",
        "phone": "",
        "guardian": "",
        "profile_image": (BytesIO(png_image()), "student.png"),
    }, content_type="multipart/form-data")

    assert response.status_code == 302
    with app.app_context():
        user = User.query.filter_by(username="newstudent").one()
        assert user.role == "student"
        assert user.must_change_password is True
        assert user.check_password("Temporary123!")
        assert user.profile is not None
        image_filename = user.profile.image_filename
        user_id = user.id
        student_id = user.student_profile.id
    image_response = client.get(f"/profile/{user_id}/image")
    assert image_response.status_code == 200
    assert image_response.data == png_image()
    image_response.close()
    assert client.get(f"/static/uploads/{image_filename}").status_code == 404

    response = client.post(f"/admin/manage/students?edit={student_id}", data={
        "name": "New Student",
        "username": "newstudent",
        "password": "",
        "email": "",
        "roll_no": "R-100",
        "batch_id": "",
        "phone": "",
        "guardian": "",
        "remove_profile_image": "on",
    }, content_type="multipart/form-data")
    assert response.status_code == 302
    with app.app_context():
        assert db.session.get(User, user_id).profile is None
    assert not os.path.exists(os.path.join(app.config["ACADEMY_PROFILE_UPLOAD_FOLDER"], image_filename))


def test_admin_can_assign_multiple_classes_to_a_teacher(client, app):
    with app.app_context():
        admin = User(name="Admin", username="admin", role="admin")
        admin.set_password("AdminPassword123!")
        classes = [AcademyClass(name="Class A"), AcademyClass(name="Class B")]
        db.session.add_all([admin] + classes)
        db.session.commit()
        class_ids = [str(academy_class.id) for academy_class in classes]

    client.post("/login", data={"username": "admin", "password": "AdminPassword123!"})
    response = client.get("/admin/manage/teachers")
    assert response.status_code == 200
    assert b"Select every class this teacher manages" in response.data
    response = client.post("/admin/manage/teachers", data={
        "name": "Multi-class Teacher",
        "username": "multiteacher",
        "password": "Temporary123!",
        "email": "multi@example.com",
        "phone": "",
        "class_ids": class_ids,
    })
    assert response.status_code == 302
    with app.app_context():
        teacher = Teacher.query.join(User).filter(User.username == "multiteacher").one()
        assert {academy_class.id for academy_class in teacher.classes} == {
            int(class_id) for class_id in class_ids
        }
        teacher_id = teacher.id
    edit_page = client.get(f"/admin/manage/teachers?edit={teacher_id}")
    assert edit_page.status_code == 200
    assert b"selected" in edit_page.data


def test_admin_can_edit_and_delete_teacher_when_user_id_differs(client, app):
    with app.app_context():
        admin = User(name="Admin", username="admin", role="admin")
        admin.set_password("AdminPassword123!")
        student_user = User(name="Student", username="student", role="student")
        student_user.set_password("StudentPassword123!")
        teacher_user = User(name="Teacher", username="teacher", role="teacher")
        teacher_user.set_password("TeacherPassword123!")
        db.session.add_all([admin, student_user, teacher_user])
        db.session.flush()
        db.session.add_all([
            Student(user=student_user, roll_no="R-1"),
            Teacher(user=teacher_user),
        ])
        db.session.commit()
        teacher_id = Teacher.query.one().id
        teacher_user_id = teacher_user.id
        assert teacher_id != teacher_user_id

    client.post("/login", data={"username": "admin", "password": "AdminPassword123!"})

    response = client.get(f"/admin/manage/teachers?edit={teacher_id}")
    assert response.status_code == 200

    response = client.post(f"/admin/manage/teachers/{teacher_id}/delete")
    assert response.status_code == 302
    with app.app_context():
        assert db.session.get(Teacher, teacher_id) is None
        assert db.session.get(User, teacher_user_id) is None


def test_fee_invoice_payment_submission_and_admin_review(client, app):
    _student_user, student, _session = create_academy()
    client.post("/login", data={"username": "admin", "password": "AdminPassword123!"})

    response = client.post("/academic/payment-channels", data={
        "name": "Bank transfer",
        "instructions": "Transfer to the academy account and enter the reference.",
    })
    assert response.status_code == 302
    with app.app_context():
        channel_id = PaymentChannel.query.one().id
    assert client.get("/academic/payment-channels").status_code == 200
    response = client.post(f"/academic/payment-channels/{channel_id}/update", data={
        "name": "Bank transfer",
        "instructions": "Use the academy bank account and enter the transfer reference.",
    })
    assert response.status_code == 302
    response = client.post("/academic/fees", data={
        "student_id": student.id,
        "title": "Invalid precision",
        "amount": "1.239",
        "currency": "USD",
    })
    assert response.status_code == 200
    with app.app_context():
        assert FeeInvoice.query.count() == 0
    response = client.post("/academic/fees", data={
        "student_id": student.id,
        "title": "Term 1 tuition",
        "amount": "100.00",
        "currency": "USD",
        "due_date": date.today().isoformat(),
    })
    assert response.status_code == 302
    with app.app_context():
        invoice = FeeInvoice.query.one()
        invoice_id = invoice.id
        assert invoice.invoice_number.startswith("INV-")

    client.post("/logout")
    client.post("/login", data={"username": "student", "password": "StudentPassword123!"})
    assert client.get("/academic/my-fees").status_code == 200
    response = client.post(f"/academic/invoices/{invoice_id}/payments", data={
        "channel_id": channel_id,
        "amount": "100.00",
        "reference": "BANK-REF-100",
    })
    assert response.status_code == 302
    with app.app_context():
        payment = FeePayment.query.one()
        assert payment.status == "pending"

    response = client.post(f"/academic/invoices/{invoice_id}/payments", data={
        "channel_id": channel_id,
        "amount": "1.00",
        "reference": "OVERPAY",
    })
    assert response.status_code == 302
    with app.app_context():
        assert FeePayment.query.count() == 1

    client.post("/logout")
    client.post("/login", data={"username": "admin", "password": "AdminPassword123!"})
    payment_id = FeePayment.query.one().id
    assert client.get(f"/academic/payments/{payment_id}/receipt").status_code == 404
    response = client.post(f"/academic/payments/{payment_id}/review", data={"action": "approve"})
    assert response.status_code == 302
    with app.app_context():
        payment = FeePayment.query.one()
        assert payment.status == "paid"
        assert payment.invoice.amount == payment.amount
    assert client.get(f"/academic/payments/{payment_id}/receipt").status_code == 200
    assert client.get("/academic/fees").status_code == 200


def test_monthly_fee_plan_bills_once_on_due_day_and_shows_student_reminder(client, app):
    _student_user, student, _session = create_academy()
    with app.app_context():
        admin = User.query.filter_by(role="admin").one()
        plan = FeePlan(
            title="Monthly tuition", fee_type="monthly", class_id=student.enrollments[0].class_id,
            amount=75, currency="USD", due_day=1, created_by=admin,
            created_at=datetime.combine(utcnow().date().replace(day=1), datetime.min.time()),
        )
        db.session.add(plan)
        db.session.commit()
        due_date = utcnow().date().replace(day=1)
        plan_id = plan.id
        student_id = student.id
        assert generate_due_fee_plan_invoices(as_of=due_date - timedelta(days=1)) == 0
        assert generate_due_fee_plan_invoices(as_of=due_date) == 1
        assert generate_due_fee_plan_invoices(as_of=due_date) == 0
        invoice = FeeInvoice.query.one()
        assert invoice.due_date == due_date
        assert invoice.title == "Monthly tuition"
        assert FeePlanInvoice.query.filter_by(plan_id=plan_id, student_id=student_id).count() == 1

    client.post("/login", data={"username": "student", "password": "StudentPassword123!"})
    dashboard = client.get("/student/")
    assert dashboard.status_code == 200
    assert b"Monthly tuition" in dashboard.data
    assert b"Outstanding:" in dashboard.data
    fees = client.get("/academic/my-fees")
    assert fees.status_code == 200
    assert b"Fee reminder" in fees.data


def test_exam_fee_plan_generates_one_invoice_for_enrolled_students(app):
    _student_user, student, _session = create_academy()
    with app.app_context():
        admin = User.query.filter_by(role="admin").one()
        enrollment = student.enrollments[0]
        exam_date = utcnow().date() + timedelta(days=10)
        exam = Exam(
            class_id=enrollment.class_id,
            subject_id=enrollment.subject_id,
            title="Final exam",
            exam_date=exam_date,
            total_marks=100,
            created_by=admin,
        )
        db.session.add(exam)
        db.session.flush()
        plan = FeePlan(
            title="Exam fee", fee_type="exam", class_id=exam.class_id, exam=exam,
            amount=25, currency="USD", created_by=admin,
        )
        db.session.add(plan)
        db.session.commit()
        assert generate_due_fee_plan_invoices(as_of=utcnow().date()) == 1
        assert generate_due_fee_plan_invoices(as_of=utcnow().date()) == 0
        invoice = FeeInvoice.query.one()
        assert invoice.student_id == student.id
        assert invoice.due_date == exam_date
        assert FeePlanInvoice.query.filter_by(plan_id=plan.id, period="exam").count() == 1


def test_finance_staff_can_create_edit_pause_and_resume_fee_plans(client, app):
    _student_user, student, _session = create_academy()
    with app.app_context():
        enrollment = student.enrollments[0]
        admin = User.query.filter_by(role="admin").one()
        exam = Exam(
            class_id=enrollment.class_id,
            subject_id=enrollment.subject_id,
            title="Midterm",
            exam_date=utcnow().date() + timedelta(days=20),
            total_marks=100,
            created_by=admin,
        )
        db.session.add(exam)
        db.session.commit()
        exam_id = exam.id
        class_id = enrollment.class_id

    client.post("/login", data={"username": "admin", "password": "AdminPassword123!"})
    response = client.post("/academic/fee-plans", data={
        "title": "Monthly tuition", "fee_type": "monthly", "class_id": class_id,
        "amount": "75", "currency": "USD", "due_day": "1",
    })
    assert response.status_code == 302
    with app.app_context():
        plan = FeePlan.query.one()
        plan_id = plan.id
        assert plan.due_day == 1
    assert client.get("/academic/fee-plans").status_code == 200
    assert client.get(f"/academic/fee-plans/{plan_id}/edit").status_code == 200

    response = client.post(f"/academic/fee-plans/{plan_id}/update", data={
        "title": "Updated tuition", "fee_type": "monthly", "class_id": class_id,
        "amount": "80", "currency": "USD", "due_day": "5",
    })
    assert response.status_code == 302
    assert client.post(f"/academic/fee-plans/{plan_id}/toggle").status_code == 302
    with app.app_context():
        plan = db.session.get(FeePlan, plan_id)
        assert plan.title == "Updated tuition"
        assert plan.amount == 80
        assert plan.due_day == 5
        assert plan.is_active is False

    response = client.post("/academic/fee-plans", data={
        "title": "Midterm exam fee", "fee_type": "exam", "exam_id": exam_id,
        "amount": "25", "currency": "USD",
    })
    assert response.status_code == 302
    with app.app_context():
        exam_plan = FeePlan.query.filter_by(fee_type="exam").one()
        assert exam_plan.exam_id == exam_id
        exam_plan_id = exam_plan.id
    assert client.post(f"/academic/fee-plans/{plan_id}/toggle").status_code == 302
    assert client.post(f"/academic/fee-plans/{plan_id}/delete").status_code == 302
    assert client.post(f"/academic/fee-plans/{exam_plan_id}/delete").status_code == 302
    with app.app_context():
        assert FeePlan.query.count() == 0


def test_deleting_unpaid_plan_invoice_does_not_regenerate_and_plan_delete_keeps_invoice(client, app):
    _student_user, student, _session = create_academy()
    with app.app_context():
        admin = User.query.filter_by(role="admin").one()
        plan = FeePlan(
            title="Monthly tuition", fee_type="monthly", class_id=student.enrollments[0].class_id,
            amount=75, currency="USD", due_day=1, created_by=admin,
            created_at=datetime.combine(utcnow().date().replace(day=1), datetime.min.time()),
        )
        db.session.add(plan)
        db.session.commit()
        plan_id = plan.id
        assert generate_due_fee_plan_invoices(as_of=utcnow().date()) == 1
        invoice_id = FeeInvoice.query.one().id

    client.post("/login", data={"username": "admin", "password": "AdminPassword123!"})
    assert client.post(f"/academic/invoices/{invoice_id}/delete").status_code == 302
    with app.app_context():
        link = FeePlanInvoice.query.filter_by(plan_id=plan_id).one()
        assert link.invoice_id is None
        assert link.is_dismissed is True
        assert generate_due_fee_plan_invoices(as_of=utcnow().date()) == 0
        next_month = (utcnow().date().replace(day=28) + timedelta(days=4)).replace(day=1)
        assert generate_due_fee_plan_invoices(as_of=next_month) == 1
        retained_invoice_id = FeeInvoice.query.one().id

    assert client.post(f"/academic/fee-plans/{plan_id}/delete").status_code == 302
    with app.app_context():
        assert db.session.get(FeePlan, plan_id) is None
        assert db.session.get(FeeInvoice, retained_invoice_id) is not None


def test_cash_payment_is_immediate_idempotent_and_preserves_invoice_history(client, app):
    _student_user, student, _session = create_academy()
    client.post("/login", data={"username": "admin", "password": "AdminPassword123!"})
    response = client.post("/academic/fees", data={
        "student_id": student.id, "title": "Tuition", "amount": "100", "currency": "USD",
    })
    assert response.status_code == 302
    with app.app_context():
        invoice_id = FeeInvoice.query.one().id

    page = client.get("/academic/fees")
    token_match = re.search(rb'name="idempotency_token" value="([a-f0-9]{32})"', page.data)
    assert token_match
    token = token_match.group(1).decode()
    cash_response = client.post(f"/academic/invoices/{invoice_id}/cash", data={
        "idempotency_token": token, "amount": "40",
    })
    assert cash_response.status_code == 302
    receipt_location = cash_response.location
    receipt = client.get(receipt_location)
    assert b"cash was received in person" in receipt.data
    with app.app_context():
        payment = FeePayment.query.one()
        payment_id = payment.id
        cash_channel_id = payment.channel_id
        assert payment.status == "paid"
        assert payment.amount == 40
        assert payment.reference.startswith("CASH-")
        assert payment.reviewed_by.role == "admin"
        assert FeeCashReceiptRequest.query.one().payment_id == payment_id

    duplicate = client.post(f"/academic/invoices/{invoice_id}/cash", data={
        "idempotency_token": token, "amount": "40",
    })
    assert duplicate.location == receipt_location
    with app.app_context():
        assert FeePayment.query.count() == 1

    client.post("/logout")
    client.post("/login", data={"username": "student", "password": "StudentPassword123!"})
    family_fees = client.get("/academic/my-fees")
    assert b"Cash received at academy" not in family_fees.data
    client.post(f"/academic/invoices/{invoice_id}/payments", data={
        "channel_id": cash_channel_id, "amount": "10", "reference": "SELF-CASH",
    })
    with app.app_context():
        assert FeePayment.query.count() == 1

    client.post("/logout")
    client.post("/login", data={"username": "admin", "password": "AdminPassword123!"})
    client.post(f"/academic/invoices/{invoice_id}/delete")
    with app.app_context():
        assert db.session.get(FeeInvoice, invoice_id) is not None
        assert FeePayment.query.count() == 1


def test_admin_can_update_academy_branding_and_upload_logo(client, app):
    image = png_image()
    with app.app_context():
        admin = User(name="Admin", username="admin", role="admin")
        admin.set_password("AdminPassword123!")
        db.session.add(admin)
        db.session.commit()
    client.post("/login", data={"username": "admin", "password": "AdminPassword123!"})
    response = client.get("/admin/")
    assert b'href="/static/favicon.svg"' in response.data
    assert b"Welcome back, Admin" in response.data
    assert b"Quick actions" in response.data
    assert client.get("/static/favicon.svg").mimetype == "image/svg+xml"
    response = client.get("/admin/settings/branding")
    assert b"academy_primary_color" in response.data
    assert b"academy_accent_color" in response.data
    assert b"Suggest colors from logo" in response.data

    response = client.post("/admin/settings/branding", data={
        "academy_name": "Silver Oak Academy",
        "academy_primary_color": "#34495e",
        "academy_accent_color": "#218c74",
        "logo": (BytesIO(image), "academy-logo.png"),
    }, content_type="multipart/form-data")
    assert response.status_code == 302
    with app.app_context():
        logo_name = Setting.get_value("academy_logo")
        assert Setting.get_value("academy_name") == "Silver Oak Academy"
        assert Setting.get_value("academy_primary_color") == "#34495e"
        assert Setting.get_value("academy_accent_color") == "#218c74"
        assert len(logo_name) == 36 and logo_name.endswith(".png")
    response = client.get("/admin/")
    assert b"Silver Oak Academy" in response.data
    assert f'href="/admin/branding/logo/{logo_name}"'.encode() in response.data
    assert b"dashboard-brand-logo" in response.data
    assert b"--academy-primary: #34495e" in response.data
    assert b"--academy-accent: #218c74" in response.data
    assert b"Today&#39;s attendance" in response.data
    assert b"aria-valuenow" not in response.data
    assert client.get(f"/admin/branding/logo/{logo_name}").data == image

    response = client.post("/admin/settings/branding", data={
        "academy_name": "Invalid change",
        "academy_primary_color": "red; color: black",
        "academy_accent_color": "#218c74",
    })
    assert response.status_code == 200
    with app.app_context():
        assert Setting.get_value("academy_name") == "Silver Oak Academy"
        assert Setting.get_value("academy_primary_color") == "#34495e"

    response = client.post("/admin/settings/branding", data={
        "academy_name": "Invalid change",
        "logo": (BytesIO(b"<svg></svg>"), "logo.svg"),
    }, content_type="multipart/form-data")
    assert response.status_code == 200
    with app.app_context():
        assert Setting.get_value("academy_name") == "Silver Oak Academy"
        assert Setting.get_value("academy_logo") == logo_name

    response = client.post("/admin/settings/branding", data={
        "academy_name": "Silver Oak Academy",
        "remove_logo": "on",
    })
    assert response.status_code == 302
    with app.app_context():
        assert Setting.get_value("academy_logo") == ""
    assert client.get(f"/admin/branding/logo/{logo_name}").status_code == 404


def test_accountant_can_print_approved_receipts_without_admin_permissions(client, app):
    student_user, student, _session = create_academy()
    student_id = student.id
    student_user_id = student_user.id
    with app.app_context():
        admin = User.query.filter_by(role="admin").one()
        student = db.session.get(Student, student_id)
        student_user = db.session.get(User, student_user_id)
        accountant = User(name="Accountant", username="accountant", role="staff")
        accountant.set_password("AccountantPassword123!")
        student_image = save_image_upload(
            FileStorage(stream=BytesIO(png_image()), filename="student.png"),
            app.config["ACADEMY_PROFILE_UPLOAD_FOLDER"],
            "profile-",
        )
        db.session.add(UserProfile(user=student_user, image_filename=student_image))
        finance_permission = Permission(
            name="manage_finance",
            description="Manage finance and print approved receipts",
        )
        db.session.add_all([accountant, finance_permission])
        db.session.flush()
        db.session.add_all([
            Staff(user=accountant, title="Accountant"),
            UserPermission(user=accountant, permission=finance_permission, allowed=True),
        ])
        invoice = FeeInvoice(
            invoice_number="INV-RECEIPT-001", student=student, title="Tuition",
            amount=100, currency="USD",
        )
        channel = PaymentChannel(name="Bank transfer", instructions="Transfer details")
        db.session.add_all([invoice, channel])
        db.session.flush()
        payment = FeePayment(
            invoice=invoice, channel=channel, amount=100, reference="BANK-RECEIPT-1",
            status="paid", submitted_by=student.user, reviewed_by=admin, reviewed_at=utcnow(),
        )
        db.session.add(payment)
        db.session.commit()
        payment_id, accountant_id = payment.id, accountant.id

    client.post("/login", data={"username": "accountant", "password": "AccountantPassword123!"})
    response = client.get(f"/academic/payments/{payment_id}/receipt")
    assert response.status_code == 200
    assert b"Payment receipt" in response.data
    image_url = f"/profile/{student_user_id}/image"
    assert image_url.encode() in response.data
    image_response = client.get(image_url)
    assert image_response.status_code == 200
    assert image_response.data == png_image()
    assert b"Silver Oak Academy" not in response.data
    assert client.get("/admin/manage/students").status_code == 403
    assert client.get(f"/admin/staff/{accountant_id}/permissions").status_code == 403
    client.post("/logout")
    client.post("/login", data={"username": "student", "password": "StudentPassword123!"})
    assert client.get(f"/academic/payments/{payment_id}/receipt").status_code == 403


def test_parent_account_only_sees_linked_students(client, app):
    _student_user, student, _session = create_academy()
    with app.app_context():
        other_user = User(name="Other Student", username="other", role="student")
        other_user.set_password("OtherPassword123!")
        db.session.add(other_user)
        db.session.flush()
        other_student = Student(user=other_user, roll_no="B-2")
        db.session.add(other_student)
        db.session.commit()
        student_id = student.id
        other_student_id = other_student.id

    client.post("/login", data={"username": "admin", "password": "AdminPassword123!"})
    response = client.post("/academic/parents", data={
        "name": "Family Account",
        "username": "family",
        "password": "ParentPassword123!",
        "student_ids": [str(student_id)],
    })
    assert response.status_code == 302
    client.post("/logout")
    client.post("/login", data={"username": "family", "password": "ParentPassword123!"})
    response = client.post("/change-password", data={
        "password": "ParentPassword456!",
        "confirm": "ParentPassword456!",
    })
    assert response.status_code == 302

    response = client.get("/academic/parent")
    assert response.status_code == 200
    assert b"Student" in response.data
    assert b"Other Student" not in response.data
    assert client.get("/academic/my-results").status_code == 200

    with app.app_context():
        invoice = FeeInvoice(
            invoice_number="INV-OTHER-001", student_id=other_student_id,
            title="Other student's invoice", amount=100, currency="USD",
        )
        channel = PaymentChannel(name="Transfer", instructions="Use the account reference.")
        db.session.add_all([invoice, channel])
        db.session.commit()
        invoice_id, channel_id = invoice.id, channel.id
    response = client.post(f"/academic/invoices/{invoice_id}/payments", data={
        "channel_id": channel_id, "amount": "10", "reference": "UNAUTHORIZED",
    })
    assert response.status_code == 403


def test_admin_removes_parent_access_and_preserves_anonymized_history(client, app):
    _student_user, student, _session = create_academy()
    student_id = student.id
    with app.app_context():
        student = db.session.get(Student, student_id)
        parent = User(
            name="Parent Name", username="parent-to-remove", email="parent@example.com",
            role="parent",
        )
        parent.set_password("ParentPassword123!")
        parent.children = [student]
        db.session.add(parent)
        db.session.flush()
        parent_id = parent.id
        admin = User.query.filter_by(role="admin").one()
        invoice = FeeInvoice(
            invoice_number="PARENT-DELETE-001", student=student, title="Tuition",
            amount=100, currency="USD",
        )
        channel = PaymentChannel(name="Parent transfer", instructions="Use the invoice number.")
        db.session.add_all([invoice, channel, UserProfile(
            user=parent, image_filename=f"profile-{'a' * 32}.png",
        )])
        db.session.flush()
        payment = FeePayment(
            invoice=invoice, channel=channel, amount=10, reference="PARENT-REF",
            status="approved", submitted_by=parent,
        )
        parent_audit = AuditLog(user=parent, action="parent activity")
        creation_audit = AuditLog(
            user=admin, action="created parent account",
            details=f"parent_id={parent_id}; username={parent.username}",
        )
        db.session.add_all([payment, parent_audit, creation_audit])
        db.session.commit()
        payment_id = payment.id
        parent_audit_id = parent_audit.id
        creation_audit_id = creation_audit.id

    client.post("/login", data={
        "username": "parent-to-remove", "password": "ParentPassword123!",
    })
    assert client.post(f"/academic/parents/{parent_id}/delete").status_code == 403
    client.post("/logout")
    client.post("/login", data={"username": "admin", "password": "AdminPassword123!"})

    parent_list = client.get("/academic/parents")
    assert parent_list.status_code == 200
    assert b"Delete account" in parent_list.data
    response = client.post(f"/academic/parents/{parent_id}/delete")
    assert response.status_code == 302
    parent_list = client.get("/academic/parents")
    assert b"Removed \xc2\xb7 history retained" in parent_list.data
    assert b"Delete account" not in parent_list.data

    with app.app_context():
        parent = db.session.get(User, parent_id)
        student = db.session.get(Student, student_id)
        payment = db.session.get(FeePayment, payment_id)
        parent_audit = db.session.get(AuditLog, parent_audit_id)
        creation_audit = db.session.get(AuditLog, creation_audit_id)
        assert not parent.is_active
        assert parent.name == f"Removed parent account #{parent_id}"
        assert parent.username.startswith(f"removed-parent-{parent_id}-")
        assert parent.email is None
        assert parent.children == []
        assert parent.profile is None
        assert parent.check_password("ParentPassword123!") is False
        assert student is not None
        assert payment.status == "approved"
        assert payment.submitted_by_id == parent_id
        assert payment.submitted_by.name == parent.name
        assert parent_audit.user_id == parent_id
        assert creation_audit.details == f"parent_id={parent_id}; username removed"
        assert AuditLog.query.filter_by(action="deleted parent account").count() == 1


def test_parent_dashboard_links_to_fees_and_allows_payment_for_linked_student(client, app):
    _student_user, student, _session = create_academy()
    student_id = student.id
    with app.app_context():
        admin = User.query.filter_by(role="admin").one()
        plan = FeePlan(
            title="Monthly tuition", fee_type="monthly", class_id=student.enrollments[0].class_id,
            amount=100, currency="USD", due_day=1, created_by=admin,
            created_at=datetime.combine(utcnow().date().replace(day=1), datetime.min.time()),
        )
        channel = PaymentChannel(name="Bank transfer", instructions="Transfer to the academy.")
        db.session.add_all([plan, channel])
        db.session.commit()
        channel_id = channel.id

    client.post("/login", data={"username": "admin", "password": "AdminPassword123!"})
    response = client.post("/academic/parents", data={
        "name": "Student Parent",
        "username": "parent",
        "password": "ParentPassword123!",
        "student_ids": [str(student_id)],
    })
    assert response.status_code == 302
    client.post("/logout")
    client.post("/login", data={"username": "parent", "password": "ParentPassword123!"})
    response = client.post("/change-password", data={
        "password": "ParentPassword456!",
        "confirm": "ParentPassword456!",
    })
    assert response.status_code == 302

    dashboard = client.get("/academic/parent")
    assert dashboard.status_code == 200
    assert b"Monthly tuition" in dashboard.data
    assert b"View and pay fees" in dashboard.data
    assert b"Payment details and history" in dashboard.data
    fee_page = client.get("/academic/my-fees")
    assert fee_page.status_code == 200
    assert b"Bank transfer" in fee_page.data
    with app.app_context():
        invoice_id = FeeInvoice.query.one().id
    response = client.post(f"/academic/invoices/{invoice_id}/payments", data={
        "channel_id": channel_id, "amount": "25", "reference": "PARENT-TRANSFER-1",
    })
    assert response.status_code == 302
    with app.app_context():
        payment = FeePayment.query.one()
        assert payment.status == "pending"
        assert payment.invoice.student_id == student_id


def test_exam_results_and_timetable_validate_academic_records(client, app):
    _student_user, student, _session = create_academy()
    with app.app_context():
        teacher = Teacher.query.one()
        academy_class = AcademyClass.query.one()
        subject = Subject.query.one()
        teacher_id, class_id, subject_id, student_id = teacher.id, academy_class.id, subject.id, student.id

    client.post("/login", data={"username": "admin", "password": "AdminPassword123!"})
    response = client.post("/academic/exams", data={
        "title": "Midterm",
        "class_id": class_id,
        "subject_id": subject_id,
        "exam_date": date.today().isoformat(),
        "total_marks": "100",
    })
    assert response.status_code == 302
    with app.app_context():
        exam_id = Exam.query.one().id

    client.post("/logout")
    client.post("/login", data={"username": "teacher", "password": "TeacherPassword123!"})
    assert client.get(f"/academic/exams/{exam_id}/results").status_code == 200
    response = client.post(f"/academic/exams/{exam_id}/results", data={
        f"marks_{student_id}": "101",
    })
    assert response.status_code == 200
    with app.app_context():
        assert ExamResult.query.count() == 0
    response = client.post(f"/academic/exams/{exam_id}/results", data={
        f"marks_{student_id}": "88.888",
    })
    assert response.status_code == 200
    with app.app_context():
        assert ExamResult.query.count() == 0
    response = client.post(f"/academic/exams/{exam_id}/results", data={
        f"marks_{student_id}": "88.5",
        f"remarks_{student_id}": "Good progress",
    })
    assert response.status_code == 302
    with app.app_context():
        assert ExamResult.query.one().marks_obtained == 88.5

    client.post("/logout")
    client.post("/login", data={"username": "admin", "password": "AdminPassword123!"})
    response = client.post("/academic/timetable", data={
        "class_id": class_id, "subject_id": subject_id, "teacher_id": teacher_id,
        "weekday": "0", "start_time": "09:00", "end_time": "10:00", "room": "Room 1",
    })
    assert response.status_code == 302
    response = client.post("/academic/timetable", data={
        "class_id": class_id, "subject_id": subject_id, "teacher_id": teacher_id,
        "weekday": "0", "start_time": "09:30", "end_time": "10:30", "room": "Room 1",
    })
    assert response.status_code == 200
    with app.app_context():
        assert TimetableEntry.query.count() == 1
    assert client.get("/academic/timetable").status_code == 200


def test_announcements_are_filtered_by_audience(client, app):
    with app.app_context():
        admin = User(name="Admin", username="admin", role="admin")
        admin.set_password("AdminPassword123!")
        student = User(name="Student", username="student", role="student")
        student.set_password("StudentPassword123!")
        db.session.add_all([admin, student])
        db.session.flush()
        db.session.add_all([
            Announcement(title="Student notice", body="For students only.", audience="student", created_by=admin),
            Announcement(title="Parent notice", body="For parents only.", audience="parent", created_by=admin),
        ])
        db.session.commit()

    client.post("/login", data={"username": "student", "password": "StudentPassword123!"})
    response = client.get("/academic/announcements")
    assert response.status_code == 200
    assert b"Student notice" in response.data
    assert b"Parent notice" not in response.data


def test_health_endpoint_checks_database(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json == {"status": "ok"}


def test_public_home_is_academy_branded_and_offers_role_access(client, app):
    with app.app_context():
        db.session.add(Setting(key="academy_name", value="Silver Oak Academy"))
        db.session.commit()

    response = client.get("/")
    assert response.status_code == 200
    assert b"Silver Oak Academy" in response.data
    assert b"Student sign up" in response.data
    assert b"Teacher sign up" in response.data
    assert b"Staff sign up" in response.data
    assert b"Admin sign in" in response.data
    assert b"Parent sign in" in response.data
    assert b"Already have an account?" in response.data
    assert b"aria-label=\"Already have an account? Sign in\"" in response.data
    assert b"<strong>Sign in</strong>" in response.data
    assert b"created by the academy" in response.data
    assert client.get("/register/parent").status_code == 404
    assert b"Parents and guardians use this same sign-in form" in client.get("/login").data
    registration = client.get("/register/student")
    assert b"Sign in to your Silver Oak Academy portal." in registration.data
    assert b"Return to Silver Oak Academy home" in registration.data


def test_student_can_self_register_and_sign_in(client, app):
    response = client.post("/register/student", data={
        "name": "Self Registered Student",
        "username": "selfstudent",
        "roll_no": "SELF-100",
        "password": "StudentPassword123!",
        "confirm": "StudentPassword123!",
    })
    assert response.status_code == 200
    assert b"An email address is required." in response.data
    with app.app_context():
        assert User.query.filter_by(username="selfstudent").first() is None

    response = client.post("/register/student", data={
        "name": "Self Registered Student",
        "username": "selfstudent",
        "email": "self.student@example.com",
        "roll_no": "SELF-100",
        "password": "StudentPassword123!",
        "confirm": "StudentPassword123!",
        "profile_image": (BytesIO(png_image()), "student.png"),
    }, content_type="multipart/form-data")

    assert response.status_code == 302
    with app.app_context():
        user = User.query.filter_by(username="selfstudent").one()
        assert user.role == "student"
        assert user.is_active is True
        assert user.email == "self.student@example.com"
        assert user.student_profile.roll_no == "SELF-100"
        assert user.profile is not None
        assert user.profile.image_filename.startswith("profile-")
        image_filename = user.profile.image_filename
        user_id = user.id
        other_user = User(name="Other Student", username="otherstudent", role="student")
        other_user.set_password("OtherPassword123!")
        db.session.add(other_user)
        db.session.flush()
        db.session.add(Student(user=other_user, roll_no="OTHER-100"))
        db.session.add(UserProfile(user=other_user, image_filename=user.profile.image_filename))
        other_user_id = other_user.id
        db.session.commit()

    response = client.post("/login", data={
        "username": "SELF.STUDENT@EXAMPLE.COM",
        "password": "StudentPassword123!",
    })
    assert response.status_code == 302
    with client.session_transaction() as session:
        assert "_user_id" in session
    assert b"Your profile photo" in client.get("/student/").data
    image_response = client.get(f"/profile/{user_id}/image")
    assert image_response.status_code == 200
    assert image_response.data == png_image()
    assert image_response.headers["Cache-Control"] == "private, no-store"
    assert client.get(f"/static/uploads/{image_filename}").status_code == 404
    assert client.get(f"/profile/{other_user_id}/image").status_code == 403


def test_self_registered_teacher_requires_admin_activation(client, app):
    response = client.post("/register/teacher", data={
        "name": "Self Registered Teacher",
        "username": "selfteacher",
        "email": "self.teacher@example.com",
        "password": "TeacherPassword123!",
        "confirm": "TeacherPassword123!",
    })

    assert response.status_code == 302
    with app.app_context():
        user = User.query.filter_by(username="selfteacher").one()
        assert user.role == "teacher"
        assert user.is_active is False
        assert user.teacher_profile is not None

    response = client.post("/login", data={
        "username": "selfteacher",
        "password": "TeacherPassword123!",
    })
    assert response.status_code == 200
    with client.session_transaction() as session:
        assert "_user_id" not in session


def test_staff_can_sign_up_by_email_but_needs_admin_approval_and_permissions(client, app):
    with app.app_context():
        admin = User(name="Admin", username="admin", role="admin")
        admin.set_password("AdminPassword123!")
        db.session.add(admin)
        db.session.commit()

    response = client.post("/register/staff", data={
        "name": "New Accountant",
        "username": "newaccountant",
        "email": "accountant@example.com",
        "title": "Accountant",
        "password": "AccountantPassword123!",
        "confirm": "AccountantPassword123!",
    })
    assert response.status_code == 302
    with app.app_context():
        staff_user = User.query.filter_by(username="newaccountant").one()
        staff_id = staff_user.id
        assert staff_user.role == "staff"
        assert staff_user.email == "accountant@example.com"
        assert staff_user.is_active is False
        assert staff_user.staff_profile.title == "Accountant"
        assert staff_user.permissions == []
        db.session.add_all([
            Permission(name=name, description=description)
            for name, description in PERMISSIONS.items()
        ])
        db.session.commit()

    response = client.post("/login", data={
        "username": "accountant@example.com",
        "password": "AccountantPassword123!",
    })
    assert response.status_code == 200
    with client.session_transaction() as session:
        assert "_user_id" not in session

    client.post("/login", data={"username": "admin", "password": "AdminPassword123!"})
    assert client.post(f"/admin/users/{staff_id}/security", data={"action": "toggle"}).status_code == 302
    client.post("/logout")
    assert client.post("/login", data={
        "username": "accountant@example.com",
        "password": "AccountantPassword123!",
    }).status_code == 302
    response = client.get("/", follow_redirects=True)
    assert b"Staff workspace" in response.data
    assert b"No additional modules have been assigned yet" in response.data
    assert client.get("/academic/fees").status_code == 403
    client.post("/logout")

    client.post("/login", data={"username": "admin", "password": "AdminPassword123!"})
    assert client.post(f"/admin/staff/{staff_id}/permissions", data={
        "permissions": ["manage_finance"],
    }).status_code == 302
    client.post("/logout")

    response = client.post("/login", data={
        "username": "ACCOUNTANT@EXAMPLE.COM",
        "password": "AccountantPassword123!",
    })
    assert response.status_code == 302
    response = client.get("/", follow_redirects=True)
    assert response.status_code == 200
    assert b"Fees and payments" in response.data
    assert client.get("/academic/fee-plans").status_code == 200
    assert client.get("/admin/manage/students").status_code == 403


def test_student_dashboard_shows_own_profile_and_school_data(client, app):
    student_user, student, session = create_academy()
    student_id, user_id, session_id = student.id, student_user.id, session.id
    with app.app_context():
        student = db.session.get(Student, student_id)
        student_user = db.session.get(User, user_id)
        session = db.session.get(AttendanceSession, session_id)
        student_user.email = "student@example.com"
        student.phone = "555-0101"
        student.guardian = "Parent Name"
        db.session.add(AttendanceRecord(
            session=session, student=student, status="present", timestamp=utcnow(),
        ))
        other_user = User(
            name="Other Student", username="other", email="other@example.com", role="student",
        )
        other_user.set_password("OtherPassword123!")
        db.session.add(other_user)
        db.session.flush()
        db.session.add(Student(user=other_user, roll_no="OTHER-1"))
        db.session.commit()

    client.post("/login", data={
        "username": "student@example.com",
        "password": "StudentPassword123!",
    })
    response = client.get("/student/")
    assert response.status_code == 200
    assert b"student@example.com" in response.data
    assert b"555-0101" in response.data
    assert b"Parent Name" in response.data
    assert b"Class A" in response.data
    assert b"Science" in response.data
    assert b"other@example.com" not in response.data
    assert client.get("/academic/my-fees").status_code == 200
    assert client.get("/academic/my-results").status_code == 200
    assert client.get("/academic/timetable").status_code == 200
    assert client.get("/academic/announcements").status_code == 200


def test_student_dashboard_schedules_only_enrolled_class_subject_pairs(client, app):
    _student_user, student, _session = create_academy()
    student_id = student.id
    with app.app_context():
        student = db.session.get(Student, student_id)
        admin = User.query.filter_by(role="admin").one()
        teacher = Teacher.query.filter_by(user_id=User.query.filter_by(username="teacher").one().id).one()
        academy_class = AcademyClass.query.filter_by(name="Class A").one()
        science = Subject.query.filter_by(name="Science").one()
        other_class = AcademyClass(name="Class B")
        history = Subject(name="History")
        db.session.add_all([other_class, history])
        db.session.flush()
        exam_date = date.today() + timedelta(days=5)
        db.session.add_all([
            Exam(
                academy_class=academy_class, subject=science, title="Science Final",
                exam_date=exam_date, total_marks=100, created_by=admin,
            ),
            Exam(
                academy_class=academy_class, subject=history, title="History Final",
                exam_date=exam_date, total_marks=100, created_by=admin,
            ),
            Exam(
                academy_class=other_class, subject=science, title="Other Class Final",
                exam_date=exam_date, total_marks=100, created_by=admin,
            ),
        ])
        db.session.add_all([
            TimetableEntry(
                academy_class=academy_class, subject=science, teacher=teacher,
                weekday=0, start_time=datetime.strptime("09:00", "%H:%M").time(),
                end_time=datetime.strptime("10:00", "%H:%M").time(),
            ),
            TimetableEntry(
                academy_class=academy_class, subject=history, teacher=teacher,
                weekday=1, start_time=datetime.strptime("10:00", "%H:%M").time(),
                end_time=datetime.strptime("11:00", "%H:%M").time(),
            ),
            TimetableEntry(
                academy_class=other_class, subject=science, teacher=teacher,
                weekday=2, start_time=datetime.strptime("11:00", "%H:%M").time(),
                end_time=datetime.strptime("12:00", "%H:%M").time(),
            ),
        ])
        db.session.commit()

    client.post("/login", data={"username": "student", "password": "StudentPassword123!"})
    response = client.get("/student/")
    assert response.status_code == 200
    assert b"Science Final" in response.data
    assert b"History Final" not in response.data
    assert b"Other Class Final" not in response.data
    assert b"Class A" in response.data
    assert b"Class B" not in response.data
    assert b"Weekly timetable" in response.data


def test_self_registration_rejects_mismatched_passwords(client, app):
    response = client.post("/register/student", data={
        "name": "Mismatched Student",
        "username": "mismatch",
        "email": "mismatch@example.com",
        "roll_no": "SELF-101",
        "password": "StudentPassword123!",
        "confirm": "DifferentPassword123!",
    })

    assert response.status_code == 200
    assert b"The passwords do not match." in response.data
    with app.app_context():
        assert User.query.filter_by(username="mismatch").first() is None


@pytest.mark.parametrize("role", ["admin", "staff", "teacher", "student"])
def test_every_role_can_change_own_password(client, app, role):
    with app.app_context():
        user = User(name=role.title(), username=role, role=role)
        user.set_password("CurrentPassword123!")
        db.session.add(user)
        db.session.commit()

    client.post("/login", data={"username": role, "password": "CurrentPassword123!"})
    response = client.post("/change-password", data={
        "current_password": "CurrentPassword123!",
        "password": "UpdatedPassword123!",
        "confirm": "UpdatedPassword123!",
    })

    assert response.status_code == 302
    with app.app_context():
        user = User.query.filter_by(username=role).one()
        assert user.check_password("UpdatedPassword123!")


def test_self_service_password_change_requires_current_password(client, app):
    with app.app_context():
        user = User(name="Teacher", username="teacher", role="teacher")
        user.set_password("CurrentPassword123!")
        db.session.add(user)
        db.session.commit()

    client.post("/login", data={"username": "teacher", "password": "CurrentPassword123!"})
    response = client.post("/change-password", data={
        "current_password": "WrongPassword123!",
        "password": "UpdatedPassword123!",
        "confirm": "UpdatedPassword123!",
    })

    assert response.status_code == 200
    with app.app_context():
        user = User.query.filter_by(username="teacher").one()
        assert user.check_password("CurrentPassword123!")


def test_logical_backup_restores_table_data(app):
    _user, _student, session = create_academy()
    session_id = session.id
    backup_bytes = _mysql_backup().getvalue()
    db.session.add(Setting(key="after-backup", value="remove me"))
    db.session.commit()

    _restore_mysql_backup(FileStorage(stream=BytesIO(backup_bytes), filename="backup.json"))

    assert AttendanceSession.query.count() == 1
    assert AttendanceRecord.query.count() == 0
    assert Setting.query.filter_by(key="after-backup").count() == 0
    assert AttendanceSession.query.one().id == session_id


def test_logical_backup_restores_older_backups_without_new_academic_tables(app):
    import json

    _user, _student, _session = create_academy()
    payload = json.loads(_mysql_backup().getvalue())
    for table in (
        "parent_students", "payment_channel", "fee_invoice", "fee_payment",
        "exam", "exam_result", "timetable_entry", "announcement", "user_profile",
    ):
        payload["tables"].pop(table, None)

    _restore_mysql_backup(FileStorage(
        stream=BytesIO(json.dumps(payload).encode("utf-8")),
        filename="older-backup.json",
    ))

    assert AttendanceSession.query.count() == 1
    assert FeeInvoice.query.count() == 0
    assert Announcement.query.count() == 0


def test_teacher_can_record_a_manual_roll_call_without_student_code(client, app):
    _student_user, student, code_session = create_academy()
    client.post("/login", data={"username": "teacher", "password": "TeacherPassword123!"})
    attendance_date = (utcnow().date() - timedelta(days=1)).isoformat()

    response = client.get(
        f"/teacher/attendance/manual?class_subject={code_session.class_id}:{code_session.subject_id}"
        f"&attendance_date={attendance_date}"
    )
    assert response.status_code == 200
    assert b"students do not need to enter a code" in response.data.lower()

    response = client.post("/teacher/attendance/manual", data={
        "class_id": code_session.class_id,
        "subject_id": code_session.subject_id,
        "attendance_date": attendance_date,
        f"status_{student.id}": "present",
    })
    assert response.status_code == 302

    with app.app_context():
        manual_session = AttendanceSession.query.filter(
            AttendanceSession.id != code_session.id
        ).one()
        assert manual_session.status == "closed"
        assert manual_session.manual_sheet.attendance_date.isoformat() == attendance_date
        assert AttendanceRecord.query.filter_by(
            session_id=manual_session.id, student_id=student.id
        ).one().status == "present"
        student_user = db.session.get(User, student.user_id)
        record, message, category = submit_code(student_user, manual_session.code)
        assert record is None
        assert category == "danger"
        assert "closed" in message


def test_teacher_can_mark_and_update_attendance_from_session_roster(client, app):
    _student_user, student, session = create_academy()
    client.post("/login", data={"username": "teacher", "password": "TeacherPassword123!"})

    response = client.get(f"/teacher/sessions/{session.id}")
    assert response.status_code == 200
    assert b"Direct roll call" in response.data

    for status in ("present", "late"):
        response = client.post(
            f"/teacher/sessions/{session.id}/attendance",
            data={"student_id": student.id, "status": status},
        )
        assert response.status_code == 302

    with app.app_context():
        records = AttendanceRecord.query.filter_by(
            session_id=session.id, student_id=student.id
        ).all()
        assert len(records) == 1
        assert records[0].status == "late"
        assert records[0].edit_reason == "Teacher manually marked attendance"


def test_teacher_cannot_manually_mark_a_student_outside_session_enrollment(client, app):
    _student_user, _student, session = create_academy()
    outsider_user = User(name="Outsider", username="outsider", role="student")
    outsider_user.set_password("StudentPassword123!")
    outsider = Student(user=outsider_user, roll_no="B-2")
    db.session.add(outsider)
    db.session.commit()
    client.post("/login", data={"username": "teacher", "password": "TeacherPassword123!"})

    response = client.post(
        f"/teacher/sessions/{session.id}/attendance",
        data={"student_id": outsider.id, "status": "present"},
    )

    assert response.status_code == 404
    assert AttendanceRecord.query.filter_by(
        session_id=session.id, student_id=outsider.id
    ).count() == 0


def test_teacher_self_attendance_and_authorized_staff_entry(client, app):
    _student_user, _student, _session = create_academy()
    with app.app_context():
        teacher = Teacher.query.one()
        staff_user = User(name="Attendance Staff", username="attendance-staff", role="staff")
        staff_user.set_password("StaffPassword123!")
        permission = Permission(
            name="manage_teacher_attendance",
            description="Record and correct teacher attendance",
        )
        db.session.add_all([staff_user, permission])
        db.session.flush()
        db.session.add_all([
            Staff(user=staff_user, title="Office"),
            UserPermission(user=staff_user, permission=permission, allowed=True),
        ])
        unauthorized = User(name="Other Staff", username="other-staff", role="staff")
        unauthorized.set_password("StaffPassword123!")
        db.session.add(unauthorized)
        db.session.commit()
        teacher_id = teacher.user_id

    client.post("/login", data={"username": "teacher", "password": "TeacherPassword123!"})
    assert client.get("/teacher/").status_code == 200
    assert client.post("/teacher/attendance/check-in").status_code == 302
    assert client.post("/teacher/attendance/check-in").status_code == 302
    assert client.post("/teacher/attendance/check-out").status_code == 302
    with app.app_context():
        record = StaffAttendance.query.filter_by(user_id=teacher_id).one()
        assert record.check_out is not None
    client.post("/logout")

    client.post("/login", data={
        "username": "attendance-staff", "password": "StaffPassword123!",
    })
    today = utcnow().date().isoformat()
    response = client.get(f"/staff/teachers/attendance?attendance_date={today}")
    assert response.status_code == 200
    assert b"Teacher attendance" in response.data
    response = client.post("/staff/teachers/attendance", data={
        "attendance_date": today,
        f"check_in_{teacher_id}": "08:15",
        f"check_out_{teacher_id}": "15:00",
    })
    assert response.status_code == 302
    with app.app_context():
        record = StaffAttendance.query.filter_by(user_id=teacher_id).one()
        assert record.check_in.strftime("%H:%M") == "08:15"
        assert record.check_out.strftime("%H:%M") == "15:00"
        assert AuditLog.query.filter_by(action="corrected teacher attendance").count() == 1
    previous_day = (utcnow().date() - timedelta(days=1)).isoformat()
    response = client.post("/staff/teachers/attendance", data={
        "attendance_date": previous_day,
        f"check_in_{teacher_id}": "08:00",
        f"check_out_{teacher_id}": "14:00",
    })
    assert response.status_code == 302
    with app.app_context():
        record = StaffAttendance.query.filter_by(
            user_id=teacher_id, attendance_date=utcnow().date() - timedelta(days=1),
        ).one()
        assert record.check_in.strftime("%H:%M") == "08:00"
        assert AuditLog.query.filter_by(action="recorded teacher attendance").count() == 1
    client.post("/logout")

    client.post("/login", data={"username": "other-staff", "password": "StaffPassword123!"})
    assert client.get("/staff/teachers/attendance").status_code == 403


def test_admin_can_change_teacher_designation_and_access_role(client, app):
    _student_user, _student, _session = create_academy()
    with app.app_context():
        teacher = Teacher.query.one()
        class_id = teacher.classes[0].id
        teacher_id = teacher.user_id
        permission = Permission(
            name="manage_teacher_attendance",
            description="Record and correct teacher attendance",
        )
        db.session.add(permission)
        db.session.commit()
        teacher_profile_id = teacher.id

    client.post("/login", data={"username": "admin", "password": "AdminPassword123!"})
    response = client.post(f"/admin/manage/teachers?edit={teacher_profile_id}", data={
        "name": "Teacher",
        "username": "teacher",
        "email": "",
        "phone": "",
        "designation": "Senior Science Teacher",
        "role": "staff",
        "class_ids": str(class_id),
    })
    assert response.status_code == 302
    with app.app_context():
        teacher = db.session.get(Teacher, teacher_profile_id)
        user = db.session.get(User, teacher_id)
        staff_profile = Staff.query.filter_by(user_id=teacher_id).one()
        assert user.role == "staff"
        assert teacher.title == "Senior Science Teacher"
        assert staff_profile.title == teacher.title
        user.permissions.append(UserPermission(
            permission=Permission.query.filter_by(name="manage_teacher_attendance").one(),
            allowed=True,
        ))
        db.session.commit()

    response = client.post(f"/admin/manage/teachers?edit={teacher_profile_id}", data={
        "name": "Teacher",
        "username": "teacher",
        "email": "",
        "phone": "",
        "designation": "Science Teacher",
        "role": "teacher",
        "class_ids": str(class_id),
    })
    assert response.status_code == 302
    with app.app_context():
        user = db.session.get(User, teacher_id)
        teacher = db.session.get(Teacher, teacher_profile_id)
        assert user.role == "teacher"
        assert teacher.title == "Science Teacher"
        assert Staff.query.filter_by(user_id=teacher_id).first() is None
        assert user.permissions == []
        assert AuditLog.query.filter_by(action="changed teacher account role").count() == 2
        assert AuditLog.query.filter_by(action="changed teacher designation").count() == 2


def test_payment_receipts_keep_a_sequential_number_when_edited_or_voided(client, app):
    _student_user, student, _session = create_academy()
    student_id = student.id
    with app.app_context():
        student = db.session.get(Student, student_id)
        admin = User.query.filter_by(role="admin").one()
        first_invoice = FeeInvoice(
            invoice_number="INV-SEQUENCE-001", student=student, title="Tuition",
            amount=100, currency="USD",
        )
        second_invoice = FeeInvoice(
            invoice_number="INV-SEQUENCE-002", student=student, title="Books",
            amount=75, currency="USD",
        )
        db.session.add_all([first_invoice, second_invoice])
        db.session.commit()
        first_invoice_id = first_invoice.id
        second_invoice_id = second_invoice.id
        admin_id = admin.id

    client.post("/login", data={"username": "admin", "password": "AdminPassword123!"})
    first_response = client.post(
        f"/academic/invoices/{first_invoice_id}/cash",
        data={"idempotency_token": "a" * 32, "amount": "40"},
    )
    assert first_response.status_code == 302
    with app.app_context():
        first_payment = FeePayment.query.one()
        first_payment_id = first_payment.id
        channel_id = first_payment.channel_id
        assert first_payment.receipt_number == 1

    invalid_edit = client.post(f"/academic/payments/{first_payment_id}/edit", data={
        "amount": "101",
        "reference": "OVERPAY",
        "channel_id": channel_id,
    })
    assert invalid_edit.status_code == 200
    with app.app_context():
        first_payment = db.session.get(FeePayment, first_payment_id)
        assert first_payment.amount == 40
        assert first_payment.receipt_number == 1

    edit_response = client.post(f"/academic/payments/{first_payment_id}/edit", data={
        "amount": "60",
        "reference": "UPDATED-REF",
        "channel_id": channel_id,
    })
    assert edit_response.status_code == 302
    with app.app_context():
        first_payment = db.session.get(FeePayment, first_payment_id)
        assert first_payment.amount == 60
        assert first_payment.reference == "UPDATED-REF"
        assert first_payment.receipt_number == 1
        assert AuditLog.query.filter_by(action="edited payment receipt").count() == 1

    void_response = client.post(
        f"/academic/payments/{first_payment_id}/void",
        data={"reason": "Duplicate cash entry"},
    )
    assert void_response.status_code == 302
    receipt_response = client.get(f"/academic/payments/{first_payment_id}/receipt")
    assert receipt_response.status_code == 200
    assert b"VOIDED" in receipt_response.data
    assert b"RCPT-00000001" in receipt_response.data
    with app.app_context():
        assert db.session.get(FeePayment, first_payment_id).status == "voided"
        assert AuditLog.query.filter_by(action="voided payment receipt").count() == 1

    second_response = client.post(
        f"/academic/invoices/{second_invoice_id}/cash",
        data={"idempotency_token": "b" * 32, "amount": "25"},
    )
    assert second_response.status_code == 302
    with app.app_context():
        second_payment = FeePayment.query.filter(FeePayment.invoice_id == second_invoice_id).one()
        assert second_payment.receipt_number == 2
        assert second_payment.status == "paid"
        assert db.session.get(User, admin_id).role == "admin"
    receipts_response = client.get("/academic/fees")
    assert receipts_response.status_code == 200
    first_number = receipts_response.data.index(b"RCPT-00000001")
    second_number = receipts_response.data.index(b"RCPT-00000002")
    assert first_number < second_number
