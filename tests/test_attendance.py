from io import BytesIO
from datetime import date, datetime, timedelta
import os
import struct
import zlib

import pytest

from app import db, utcnow
from app.admin.routes import _mysql_backup, _restore_mysql_backup
from app.attendance import close_expired_sessions, close_session, generate_code, submit_code
from app.image_uploads import save_image_upload
from app.models import (
    AcademyClass, Announcement, AttendanceRecord, AttendanceSession, Enrollment, Exam,
    ExamResult, FeeInvoice, FeePayment, PaymentChannel, Permission, Setting, Staff,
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
    assert b"metric-progress" in response.data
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
    assert b"Access is not assigned yet" in response.data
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
    assert b"Fee management" in response.data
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
