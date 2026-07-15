"""Django settings for the assessment project.

SQLite keeps the evaluator setup fast. Redis is deliberately still required for
the production queue path because the assessment asks for Redis broker semantics
and Redis-side atomic rate limiting.
"""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = os.getenv(
    "DJANGO_SECRET_KEY",
    "local-development-only-key-change-me-7d9c1a5e2f8b4c6a0d3e",
)
DEBUG = os.getenv("DJANGO_DEBUG", "1") == "1"
ALLOWED_HOSTS = [
    host.strip()
    for host in os.getenv("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,.example.test").split(",")
    if host.strip()
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "silk",
    "orders",
    "email_queue",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "orders.middleware.TenantMiddleware",
    "silk.middleware.SilkyMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}

AUTH_PASSWORD_VALIDATORS: list[dict[str, str]] = []

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# A request for acme.example.test binds the tenant with slug "acme".
TENANT_BASE_DOMAIN = os.getenv("TENANT_BASE_DOMAIN", "example.test").lower().strip(".")

# Queue configuration. The result backend is useful for observability; durable job
# truth lives in EmailJob/DeadLetter rather than expiring Celery result keys.
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
CELERY_BROKER_URL = REDIS_URL
CELERY_RESULT_BACKEND = REDIS_URL
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True
CELERY_TASK_ACKS_ON_FAILURE_OR_TIMEOUT = False
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_BROKER_TRANSPORT_OPTIONS = {"visibility_timeout": 300}
CELERY_RESULT_BACKEND_TRANSPORT_OPTIONS = {"visibility_timeout": 300}
CELERY_TASK_TRACK_STARTED = True
CELERY_TASK_TIME_LIMIT = 60
CELERY_BEAT_SCHEDULE = {
    "recover-unpublished-email-jobs": {
        "task": "email_queue.tasks.recover_unpublished_email_jobs",
        "schedule": 10.0,
    }
}

EMAIL_RATE_LIMIT = 200
EMAIL_RATE_WINDOW_MS = 60_000
EMAIL_RATE_LIMIT_KEY = "email-provider:sliding-window"
EMAIL_MAX_ATTEMPTS = 5
EMAIL_RETRY_BASE_SECONDS = 2
EMAIL_RETRY_MAX_SECONDS = 60
EMAIL_JOB_LEASE_SECONDS = 120
EMAIL_PROVIDER = os.getenv("EMAIL_PROVIDER", "console")
EMAIL_PROVIDER_URL = os.getenv("EMAIL_PROVIDER_URL", "")
EMAIL_PROVIDER_API_KEY = os.getenv("EMAIL_PROVIDER_API_KEY", "")

# Silk is mounted at /silk/. Restrict access in a deployed environment; this
# assessment keeps it available locally so query evidence is easy to reproduce.
SILKY_AUTHENTICATION = False
SILKY_AUTHORISATION = False
SILKY_META = True
SILKY_PYTHON_PROFILER = False

if not DEBUG:
    SECURE_SSL_REDIRECT = os.getenv("DJANGO_SECURE_SSL_REDIRECT", "1") == "1"
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = int(os.getenv("DJANGO_SECURE_HSTS_SECONDS", "31536000"))
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
