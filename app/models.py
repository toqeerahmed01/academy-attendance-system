"""Database models and relationships for attendance, access control, and auditing."""

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from app import db, utcnow

teacher_classes = db.Table(
    "teacher_classes",
    db.Column("teacher_id", db.Integer, db.ForeignKey("teacher.id"), primary_key=True),
    db.Column("class_id", db.Integer, db.ForeignKey("academy_classes.id"), primary_key=True),
)


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    username = db.Column(db.String(64), unique=True, nullable=False, index=True)
    email = db.Column(db.String(160), unique=True, nullable=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="student")
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    must_change_password = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    permissions = db.relationship(
        "UserPermission", back_populates="user", cascade="all, delete-orphan"
    )

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def has_permission(self, name):
        return self.role == "admin" or any(
            grant.permission.name == name and grant.allowed for grant in self.permissions
        )


class Permission(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(64), unique=True, nullable=False)
    description = db.Column(db.String(180), nullable=False)


class UserPermission(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    permission_id = db.Column(db.Integer, db.ForeignKey("permission.id"), nullable=False)
    allowed = db.Column(db.Boolean, nullable=False, default=True)
    __table_args__ = (db.UniqueConstraint("user_id", "permission_id"),)
    user = db.relationship("User", back_populates="permissions")
    permission = db.relationship("Permission")


class Student(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), unique=True, nullable=False)
    roll_no = db.Column(db.String(40), unique=True, nullable=False)
    batch_id = db.Column(db.Integer, db.ForeignKey("batch.id"))
    phone = db.Column(db.String(30))
    guardian = db.Column(db.String(120))
    user = db.relationship("User", backref=db.backref("student_profile", uselist=False))
    batch = db.relationship("Batch", back_populates="students")
    enrollments = db.relationship("Enrollment", back_populates="student", cascade="all, delete-orphan")


class Teacher(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), unique=True, nullable=False)
    phone = db.Column(db.String(30))
    user = db.relationship("User", backref=db.backref("teacher_profile", uselist=False))
    classes = db.relationship("AcademyClass", secondary=teacher_classes, back_populates="teachers")


class Staff(db.Model):
    """Administrative staff profile; staff permissions live on UserPermission."""
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), unique=True, nullable=False)
    title = db.Column(db.String(80))
    user = db.relationship("User", backref=db.backref("staff_profile", uselist=False))


class AcademyClass(db.Model):
    __tablename__ = "academy_classes"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False, unique=True)
    code = db.Column(db.String(40), unique=True)
    teachers = db.relationship("Teacher", secondary=teacher_classes, back_populates="classes")
    enrollments = db.relationship("Enrollment", back_populates="academy_class", cascade="all, delete-orphan")


class Subject(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False, unique=True)
    code = db.Column(db.String(40), unique=True)
    enrollments = db.relationship("Enrollment", back_populates="subject", cascade="all, delete-orphan")


class Batch(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False, unique=True)
    time_label = db.Column(db.String(80))
    students = db.relationship("Student", back_populates="batch")


class Enrollment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("student.id"), nullable=False)
    class_id = db.Column(db.Integer, db.ForeignKey("academy_classes.id"), nullable=False)
    subject_id = db.Column(db.Integer, db.ForeignKey("subject.id"), nullable=False)
    __table_args__ = (db.UniqueConstraint("student_id", "class_id", "subject_id"),)
    student = db.relationship("Student", back_populates="enrollments")
    academy_class = db.relationship("AcademyClass", back_populates="enrollments")
    subject = db.relationship("Subject", back_populates="enrollments")


class AttendanceSession(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    class_id = db.Column(db.Integer, db.ForeignKey("academy_classes.id"), nullable=False)
    subject_id = db.Column(db.Integer, db.ForeignKey("subject.id"), nullable=False)
    teacher_id = db.Column(db.Integer, db.ForeignKey("teacher.id"), nullable=False)
    code = db.Column(db.String(6), nullable=False, index=True)
    start_time = db.Column(db.DateTime, nullable=False, default=utcnow)
    end_time = db.Column(db.DateTime, nullable=False)
    closed_at = db.Column(db.DateTime)
    status = db.Column(db.String(12), nullable=False, default="open")
    academy_class = db.relationship("AcademyClass")
    subject = db.relationship("Subject")
    teacher = db.relationship("Teacher")
    records = db.relationship("AttendanceRecord", back_populates="session", cascade="all, delete-orphan")


class AttendanceRecord(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.Integer, db.ForeignKey("attendance_session.id"), nullable=False)
    student_id = db.Column(db.Integer, db.ForeignKey("student.id"), nullable=False)
    status = db.Column(db.String(12), nullable=False)
    timestamp = db.Column(db.DateTime)
    ip_address = db.Column(db.String(64))
    ip_flagged = db.Column(db.Boolean, nullable=False, default=False)
    edited_by = db.Column(db.Integer, db.ForeignKey("user.id"))
    edit_reason = db.Column(db.String(300))
    __table_args__ = (db.UniqueConstraint("session_id", "student_id"),)
    session = db.relationship("AttendanceSession", back_populates="records")
    student = db.relationship("Student")


class AttendanceAttempt(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), unique=True, nullable=False)
    failures = db.Column(db.Integer, nullable=False, default=0)
    locked_until = db.Column(db.DateTime)


class AuditLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    action = db.Column(db.String(120), nullable=False)
    details = db.Column(db.String(500))
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    user = db.relationship("User")


class Setting(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    key = db.Column(db.String(80), unique=True, nullable=False)
    value = db.Column(db.String(255), nullable=False)


def log_action(user, action, details=""):
    """Persist an audit event in the current transaction."""
    db.session.add(AuditLog(user_id=user.id if user else None, action=action, details=details))
