"""Persistent, recipient-scoped in-app notifications."""

from app import db
from app.models import Notification, Student, User


def notify_users(user_ids, event_type, event_key, title, message, target_url):
    recipient_ids = set(user_ids)
    if not recipient_ids:
        return 0
    active_ids = {
        user.id for user in User.query.filter(
            User.id.in_(recipient_ids), User.is_active.is_(True)
        ).all()
    }
    if not active_ids:
        return 0
    existing_ids = {
        notification.recipient_id
        for notification in Notification.query.filter(
            Notification.recipient_id.in_(active_ids),
            Notification.event_key == event_key,
        ).all()
    }
    new_notifications = [
        Notification(
            recipient_id=user_id,
            event_key=event_key,
            event_type=event_type,
            title=title,
            message=message[:500],
            target_url=target_url,
        )
        for user_id in active_ids - existing_ids
    ]
    db.session.add_all(new_notifications)
    return len(new_notifications)


def student_and_parent_user_ids(student_ids):
    students = Student.query.filter(Student.id.in_(set(student_ids))).all()
    user_ids = set()
    for student in students:
        if student.user and student.user.is_active:
            user_ids.add(student.user_id)
        user_ids.update(
            guardian.id for guardian in student.guardians if guardian.is_active
        )
    return user_ids


def user_ids_with_permission(permission_name):
    users = User.query.filter(
        User.is_active.is_(True), User.role.in_(("admin", "staff")),
    ).all()
    return {
        user.id for user in users
        if user.role == "admin" or user.has_permission(permission_name)
    }
