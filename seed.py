"""Create the schema and idempotent initial academy accounts and sample records."""

import os

from app import create_app, db
from app.models import (
    AcademyClass, Batch, Enrollment, Permission, Staff, Student, Subject,
    Teacher, User, UserPermission,
)


def get_or_create_user(username, name, role, password, email=None):
    user = User.query.filter_by(username=username).first()
    if user is None:
        user = User(name=name, username=username, email=email, role=role, must_change_password=True)
        user.set_password(password)
        db.session.add(user)
        db.session.flush()
    return user


def seed():
    app = create_app()
    with app.app_context():
        db.create_all()
        permissions = {
            "manage_students": "Create and maintain student accounts and records",
            "manage_teachers": "Create and maintain teacher accounts and assignments",
            "manage_staff": "Manage staff accounts and their permissions",
            "manage_classes": "Manage classes, subjects, batches, and enrollments",
            "view_reports": "View and export attendance reports",
            "edit_attendance": "Override attendance records with a reason",
        }
        for name, description in permissions.items():
            if not Permission.query.filter_by(name=name).first():
                db.session.add(Permission(name=name, description=description))

        admin = get_or_create_user(
            os.environ.get("ADMIN_USERNAME", "admin"), "Academy Administrator", "admin",
            os.environ.get("ADMIN_PASSWORD", "ChangeMe123!"),
        )
        batch = Batch.query.filter_by(name="Morning Batch").first()
        if not batch:
            batch = Batch(name="Morning Batch", time_label="08:00–12:00")
            db.session.add(batch)
        academy_class = AcademyClass.query.filter_by(name="Grade 10").first()
        if not academy_class:
            academy_class = AcademyClass(name="Grade 10", code="G10")
            db.session.add(academy_class)
        subject = Subject.query.filter_by(name="Mathematics").first()
        if not subject:
            subject = Subject(name="Mathematics", code="MATH")
            db.session.add(subject)
        db.session.flush()

        teacher_user = get_or_create_user("teacher", "Sample Teacher", "teacher", "Teacher12345!")
        teacher = Teacher.query.filter_by(user_id=teacher_user.id).first()
        if not teacher:
            teacher = Teacher(user_id=teacher_user.id)
            teacher.classes.append(academy_class)
            db.session.add(teacher)
        student_user = get_or_create_user("student", "Sample Student", "student", "Student12345!")
        student = Student.query.filter_by(user_id=student_user.id).first()
        if not student:
            student = Student(user_id=student_user.id, roll_no="S-1001", batch=batch)
            db.session.add(student)
        staff_user = get_or_create_user("staff", "Sample Staff", "staff", "Staff12345!")
        if not Staff.query.filter_by(user_id=staff_user.id).first():
            db.session.add(Staff(user_id=staff_user.id, title="Office staff"))

        db.session.flush()
        if not Enrollment.query.filter_by(
            student_id=student.id, class_id=academy_class.id, subject_id=subject.id
        ).first():
            db.session.add(Enrollment(student=student, academy_class=academy_class, subject=subject))
        db.session.commit()
        print("Database initialized. Change all sample account passwords after first sign-in.")
        print("Admin login: admin / ChangeMe123!")
        print("Sample teacher: teacher / Teacher12345!")
        print("Sample student: student / Student12345!")
        print("Sample staff: staff / Staff12345!")


if __name__ == "__main__":
    seed()
