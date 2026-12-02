"""Configuration for the LAN attendance application."""

import os
import secrets
from datetime import timedelta


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "DATABASE_URL",
        "mysql+pymysql://root:@127.0.0.1:3306/academy_attendance?charset=utf8mb4",
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", "false").lower() == "true"
    PERMANENT_SESSION_LIFETIME = timedelta(minutes=45)
    WTF_CSRF_TIME_LIMIT = None
    MAX_CONTENT_LENGTH = 64 * 1024 * 1024
    ATTENDANCE_CODE_MINUTES = int(os.environ.get("ATTENDANCE_CODE_MINUTES", "10"))
    LATE_AFTER_MINUTES = int(os.environ.get("LATE_AFTER_MINUTES", "5"))
    FAILED_ATTEMPTS = 5
    ATTEMPT_LOCK_MINUTES = 2
    ACADEMY_LAN_SUBNET = os.environ.get("ACADEMY_LAN_SUBNET", "")
    ACADEMY_NAME = os.environ.get("ACADEMY_NAME", "Academy Management System")
    ACADEMY_PRIMARY_COLOR = os.environ.get("ACADEMY_PRIMARY_COLOR", "#173a63")
    ACADEMY_ACCENT_COLOR = os.environ.get("ACADEMY_ACCENT_COLOR", "#1d8a78")
    TRUST_PROXY = os.environ.get("TRUST_PROXY", "false").lower() == "true"
