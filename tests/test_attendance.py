from io import BytesIO
from datetime import timedelta

import pytest

from app import db, utcnow
from app.admin.routes import _mysql_backup, _restore_mysql_backup
from app.attendance import close_expired_sessions, close_session, generate_code, submit_code
from app.models import (
    AcademyClass, AttendanceRecord, AttendanceSession, Enrollment, Student, Subject,
    Setting, Teacher, User,
)
from werkzeug.datastructures import FileStorage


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
    })

    assert response.status_code == 302
    with app.app_context():
        user = User.query.filter_by(username="newstudent").one()
        assert user.role == "student"
        assert user.must_change_password is True
        assert user.check_password("Temporary123!")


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


def test_student_can_self_register_and_sign_in(client, app):
    response = client.post("/register/student", data={
        "name": "Self Registered Student",
        "username": "selfstudent",
        "roll_no": "SELF-100",
        "password": "StudentPassword123!",
        "confirm": "StudentPassword123!",
    })

    assert response.status_code == 302
    with app.app_context():
        user = User.query.filter_by(username="selfstudent").one()
        assert user.role == "student"
        assert user.is_active is True
        assert user.student_profile.roll_no == "SELF-100"

    response = client.post("/login", data={
        "username": "selfstudent",
        "password": "StudentPassword123!",
    })
    assert response.status_code == 302
    with client.session_transaction() as session:
        assert "_user_id" in session


def test_self_registered_teacher_requires_admin_activation(client, app):
    response = client.post("/register/teacher", data={
        "name": "Self Registered Teacher",
        "username": "selfteacher",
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


def test_self_registration_rejects_mismatched_passwords(client, app):
    response = client.post("/register/student", data={
        "name": "Mismatched Student",
        "username": "mismatch",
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
