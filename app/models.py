"""Database models and relationships for attendance, access control, and auditing."""

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from app import db, utcnow

teacher_classes = db.Table(
    "teacher_classes",
    db.Column("teacher_id", db.Integer, db.ForeignKey("teacher.id"), primary_key=True),
    db.Column("class_id", db.Integer, db.ForeignKey("academy_classes.id"), primary_key=True),
)

parent_students = db.Table(
    "parent_students",
    db.Column("parent_id", db.Integer, db.ForeignKey("user.id"), primary_key=True),
    db.Column("student_id", db.Integer, db.ForeignKey("student.id"), primary_key=True),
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
    profile = db.relationship(
        "UserProfile", back_populates="user", uselist=False, cascade="all, delete-orphan"
    )
    children = db.relationship("Student", secondary=parent_students, back_populates="guardians")
    notifications = db.relationship(
        "Notification", back_populates="recipient", cascade="all, delete-orphan"
    )

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def has_permission(self, name):
        return self.role == "admin" or any(
            grant.permission.name == name and grant.allowed for grant in self.permissions
        )


class UserProfile(db.Model):
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), primary_key=True)
    image_filename = db.Column(db.String(80), nullable=False)
    user = db.relationship("User", back_populates="profile")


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
    guardians = db.relationship("User", secondary=parent_students, back_populates="children")


class Teacher(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), unique=True, nullable=False)
    phone = db.Column(db.String(30))
    title = db.Column(db.String(80))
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
    manual_sheet = db.relationship(
        "ManualAttendanceSheet", back_populates="session", uselist=False, cascade="all, delete-orphan"
    )


class ManualAttendanceSheet(db.Model):
    session_id = db.Column(db.Integer, db.ForeignKey("attendance_session.id"), primary_key=True)
    class_id = db.Column(db.Integer, db.ForeignKey("academy_classes.id"), nullable=False)
    subject_id = db.Column(db.Integer, db.ForeignKey("subject.id"), nullable=False)
    attendance_date = db.Column(db.Date, nullable=False)
    recorded_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    __table_args__ = (
        db.UniqueConstraint("class_id", "subject_id", "attendance_date"),
    )
    session = db.relationship("AttendanceSession", back_populates="manual_sheet")
    recorded_by = db.relationship("User")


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

    @classmethod
    def get_value(cls, key, default=None):
        setting = cls.query.filter_by(key=key).first()
        return setting.value if setting else default


class PaymentChannel(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), unique=True, nullable=False)
    instructions = db.Column(db.String(1000), nullable=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)


class FeeInvoice(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    invoice_number = db.Column(db.String(40), unique=True, nullable=False, index=True)
    student_id = db.Column(db.Integer, db.ForeignKey("student.id"), nullable=False, index=True)
    title = db.Column(db.String(160), nullable=False)
    amount = db.Column(db.Numeric(10, 2), nullable=False)
    currency = db.Column(db.String(3), nullable=False)
    due_date = db.Column(db.Date)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    student = db.relationship("Student", backref=db.backref("fee_invoices", lazy=True))
    payments = db.relationship("FeePayment", back_populates="invoice", cascade="all, delete-orphan")
    plan_link = db.relationship("FeePlanInvoice", back_populates="invoice", uselist=False)


class FeePlan(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(160), nullable=False)
    fee_type = db.Column(db.String(12), nullable=False)
    class_id = db.Column(db.Integer, db.ForeignKey("academy_classes.id"))
    exam_id = db.Column(db.Integer, db.ForeignKey("exam.id"))
    amount = db.Column(db.Numeric(10, 2), nullable=False)
    currency = db.Column(db.String(3), nullable=False)
    due_day = db.Column(db.Integer)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    __table_args__ = (
        db.CheckConstraint("fee_type IN ('monthly', 'exam')", name="ck_fee_plan_type"),
        db.CheckConstraint("amount > 0", name="ck_fee_plan_amount"),
        db.CheckConstraint("due_day IS NULL OR due_day BETWEEN 1 AND 28", name="ck_fee_plan_due_day"),
    )
    academy_class = db.relationship("AcademyClass")
    exam = db.relationship("Exam")
    created_by = db.relationship("User")
    invoice_links = db.relationship(
        "FeePlanInvoice", back_populates="plan", cascade="all, delete-orphan"
    )


class FeePlanInvoice(db.Model):
    plan_id = db.Column(db.Integer, db.ForeignKey("fee_plan.id"), primary_key=True)
    student_id = db.Column(db.Integer, db.ForeignKey("student.id"), primary_key=True)
    period = db.Column(db.String(10), primary_key=True)
    invoice_id = db.Column(db.Integer, db.ForeignKey("fee_invoice.id"))
    is_dismissed = db.Column(db.Boolean, nullable=False, default=False)
    __table_args__ = (db.UniqueConstraint("invoice_id"),)
    plan = db.relationship("FeePlan", back_populates="invoice_links")
    invoice = db.relationship("FeeInvoice", back_populates="plan_link")
    student = db.relationship("Student")


class FeePayment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    invoice_id = db.Column(db.Integer, db.ForeignKey("fee_invoice.id"), nullable=False, index=True)
    channel_id = db.Column(db.Integer, db.ForeignKey("payment_channel.id"), nullable=False)
    amount = db.Column(db.Numeric(10, 2), nullable=False)
    reference = db.Column(db.String(120), nullable=False)
    status = db.Column(db.String(12), nullable=False, default="pending")
    submitted_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    reviewed_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    reviewed_at = db.Column(db.DateTime)
    receipt_number = db.Column(db.Integer, unique=True)
    invoice = db.relationship("FeeInvoice", back_populates="payments")
    channel = db.relationship("PaymentChannel")
    submitted_by = db.relationship("User", foreign_keys=[submitted_by_id])
    reviewed_by = db.relationship("User", foreign_keys=[reviewed_by_id])


class ReceiptSequence(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    next_number = db.Column(db.Integer, nullable=False, default=1)


class FeeCashReceiptRequest(db.Model):
    token = db.Column(db.String(64), primary_key=True)
    invoice_id = db.Column(db.Integer, db.ForeignKey("fee_invoice.id"), nullable=False)
    payment_id = db.Column(db.Integer, db.ForeignKey("fee_payment.id"), nullable=False, unique=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)


class Exam(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    class_id = db.Column(db.Integer, db.ForeignKey("academy_classes.id"), nullable=False)
    subject_id = db.Column(db.Integer, db.ForeignKey("subject.id"), nullable=False)
    title = db.Column(db.String(160), nullable=False)
    exam_date = db.Column(db.Date, nullable=False)
    total_marks = db.Column(db.Numeric(8, 2), nullable=False)
    created_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    academy_class = db.relationship("AcademyClass")
    subject = db.relationship("Subject")
    created_by = db.relationship("User")
    results = db.relationship("ExamResult", back_populates="exam", cascade="all, delete-orphan")


class ExamResult(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    exam_id = db.Column(db.Integer, db.ForeignKey("exam.id"), nullable=False)
    student_id = db.Column(db.Integer, db.ForeignKey("student.id"), nullable=False)
    marks_obtained = db.Column(db.Numeric(8, 2), nullable=False)
    remarks = db.Column(db.String(500))
    updated_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)
    __table_args__ = (db.UniqueConstraint("exam_id", "student_id"),)
    exam = db.relationship("Exam", back_populates="results")
    student = db.relationship("Student")
    updated_by = db.relationship("User")


class TimetableEntry(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    class_id = db.Column(db.Integer, db.ForeignKey("academy_classes.id"), nullable=False)
    subject_id = db.Column(db.Integer, db.ForeignKey("subject.id"), nullable=False)
    teacher_id = db.Column(db.Integer, db.ForeignKey("teacher.id"), nullable=False)
    weekday = db.Column(db.Integer, nullable=False)
    start_time = db.Column(db.Time, nullable=False)
    end_time = db.Column(db.Time, nullable=False)
    room = db.Column(db.String(80))
    academy_class = db.relationship("AcademyClass")
    subject = db.relationship("Subject")
    teacher = db.relationship("Teacher")


class Announcement(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(160), nullable=False)
    body = db.Column(db.Text, nullable=False)
    audience = db.Column(db.String(12), nullable=False, default="all")
    is_published = db.Column(db.Boolean, nullable=False, default=True)
    created_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    created_by = db.relationship("User")


class AcademicYear(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(80), nullable=False, unique=True)
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date, nullable=False)
    is_current = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    __table_args__ = (
        db.CheckConstraint("start_date <= end_date", name="ck_academic_year_dates"),
    )


class HomeworkAssignment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    class_id = db.Column(db.Integer, db.ForeignKey("academy_classes.id"), nullable=False)
    subject_id = db.Column(db.Integer, db.ForeignKey("subject.id"), nullable=False)
    created_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    title = db.Column(db.String(160), nullable=False)
    instructions = db.Column(db.Text, nullable=False)
    due_date = db.Column(db.Date)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    academy_class = db.relationship("AcademyClass")
    subject = db.relationship("Subject")
    created_by = db.relationship("User")


class LearningMaterial(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    class_id = db.Column(db.Integer, db.ForeignKey("academy_classes.id"), nullable=False)
    subject_id = db.Column(db.Integer, db.ForeignKey("subject.id"), nullable=False)
    uploaded_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    title = db.Column(db.String(160), nullable=False)
    description = db.Column(db.String(500))
    storage_filename = db.Column(db.String(80), nullable=False, unique=True)
    download_name = db.Column(db.String(200), nullable=False)
    content_type = db.Column(db.String(100), nullable=False)
    file_size = db.Column(db.Integer, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    academy_class = db.relationship("AcademyClass")
    subject = db.relationship("Subject")
    uploaded_by = db.relationship("User")


class StaffAttendance(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    attendance_date = db.Column(db.Date, nullable=False)
    check_in = db.Column(db.DateTime, nullable=False, default=utcnow)
    check_out = db.Column(db.DateTime)
    __table_args__ = (
        db.UniqueConstraint("user_id", "attendance_date", name="uq_staff_attendance_day"),
        db.CheckConstraint(
            "check_out IS NULL OR check_out >= check_in",
            name="ck_staff_attendance_times",
        ),
    )
    user = db.relationship("User")


class StaffTask(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    assigned_to_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    assigned_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    title = db.Column(db.String(160), nullable=False)
    description = db.Column(db.String(2000), nullable=False)
    due_date = db.Column(db.Date)
    status = db.Column(db.String(16), nullable=False, default="pending")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)
    __table_args__ = (
        db.CheckConstraint(
            "status IN ('pending', 'in_progress', 'completed')",
            name="ck_staff_task_status",
        ),
    )
    assigned_to = db.relationship("User", foreign_keys=[assigned_to_id])
    assigned_by = db.relationship("User", foreign_keys=[assigned_by_id])


class Expense(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    category = db.Column(db.String(80), nullable=False)
    description = db.Column(db.String(500), nullable=False)
    amount = db.Column(db.Numeric(10, 2), nullable=False)
    currency = db.Column(db.String(3), nullable=False)
    spent_on = db.Column(db.Date, nullable=False)
    created_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    is_voided = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    __table_args__ = (
        db.CheckConstraint("amount > 0", name="ck_expense_amount"),
    )
    created_by = db.relationship("User")


class Notification(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    recipient_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
    event_key = db.Column(db.String(120), nullable=False)
    event_type = db.Column(db.String(24), nullable=False)
    title = db.Column(db.String(160), nullable=False)
    message = db.Column(db.String(500), nullable=False)
    target_url = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    read_at = db.Column(db.DateTime)
    __table_args__ = (
        db.UniqueConstraint("recipient_id", "event_key", name="uq_notification_recipient_event"),
    )
    recipient = db.relationship("User", back_populates="notifications")


def log_action(user, action, details=""):
    """Persist an audit event in the current transaction."""
    db.session.add(AuditLog(user_id=user.id if user else None, action=action, details=details))
