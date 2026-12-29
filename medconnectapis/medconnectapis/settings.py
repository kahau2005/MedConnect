import os
from pathlib import Path

import cloudinary
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / ".env")


def _env_bool(name: str, default: bool = False) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def _env_list(name: str, default: list[str] | None = None) -> list[str]:
    raw = os.environ.get(name)
    if not raw:
        return default or []
    return [item.strip() for item in raw.split(",") if item.strip()]


DEBUG = _env_bool("DEBUG", False)


OAUTH2_PROVIDER = {
    "OAUTH2_BACKEND_CLASS": "oauth2_provider.oauth2_backends.JSONOAuthLibCore"
}

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "rest_framework",
    "drf_yasg",
    "django_filters",
    "oauth2_provider",
    "medconnectapp.apps.MedconnectappConfig",
    "medical_scribe.apps.MedicalScribeConfig",
    "corsheaders",
    "django_celery_beat",
]

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "oauth2_provider.contrib.rest_framework.OAuth2Authentication",
    ),
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.ScopedRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "register": "3/m",
        "current_user": "10/m",
        "patient_profile": "10/m",
        "checkout": "3/m",
        "payment": "3/m",
        "booking": "10/h",
        "appointment_read": "20/m",
        "appointment_update": "20/m",
        "appointment_prescriptions": "20/m",
        "appointment_services_action": "20/m",
        "appointment_review": "20/m",
        "appointment_chat_rooms": "20/m",
        "appointment_service": "20/m",
        "appointment": "20/m",
        "prescription": "10/m",
        "prescription_details": "20/m",
        "disease": "20/m",
        "specialty": "20/m",
        "service": "20/m",
        "medicine_category": "20/m",
        "medicine": "20/m",
        "doctor": "20/m",
        "report": "20/m",
        "scribe_generate": os.environ.get("SCRIBE_GENERATE_THROTTLE_RATE", "10/m"),
        "scribe_read": os.environ.get("SCRIBE_READ_THROTTLE_RATE", "60/m"),
        "scribe_dismiss": os.environ.get("SCRIBE_DISMISS_THROTTLE_RATE", "20/m"),
    },
}

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "medconnectapp.middleware.OAuthMiddleware",
]

STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}

CORS_ALLOW_ALL_ORIGINS = _env_bool("CORS_ALLOW_ALL_ORIGINS", DEBUG)
CORS_ALLOWED_ORIGINS = _env_list("CORS_ALLOWED_ORIGINS")
ALLOWED_HOSTS = _env_list("ALLOWED_HOSTS", ["localhost", "127.0.0.1"])

MEDIA_ROOT = BASE_DIR / "medconnectapp" / "static"
ROOT_URLCONF = "medconnectapis.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "medconnectapp" / "templates"],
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


WSGI_APPLICATION = "medconnectapis.wsgi.application"

_db_options: dict = {}
if _env_bool("DB_SSL_REQUIRED", False):
    _db_options["ssl"] = {"ssl-mode": "REQUIRED"}

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.mysql",
        "NAME": os.environ.get("DB_NAME", "medconnectdb"),
        "USER": os.environ.get("DB_USER", "root"),
        "PASSWORD": os.environ.get("DB_PASSWORD", ""),
        "HOST": os.environ.get("DB_HOST", "127.0.0.1"),
        "PORT": os.environ.get("DB_PORT", "3306"),
        "OPTIONS": _db_options,
    }
}
SECRET_KEY = os.environ.get("SECRET_KEY")
AUTH_USER_MODEL = "medconnectapp.User"

cloudinary.config(
    cloud_name=os.getenv("CLOUDINARY_CLOUD_NAME"),
    api_key=os.getenv("CLOUDINARY_API_KEY"),
    api_secret=os.getenv("CLOUDINARY_API_SECRET"),
)

DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024

CLIENT_ID = os.getenv("CLIENT_ID")
CLIENT_SECRET = os.getenv("CLIENT_SECRET")

ZALOPAY_APP_ID = os.getenv("ZALOPAY_APP_ID")
ZALOPAY_KEY1 = os.getenv("ZALOPAY_KEY1")
ZALOPAY_KEY2 = os.getenv("ZALOPAY_KEY2")
ZALOPAY_ENDPOINT = os.getenv("ZALOPAY_ENDPOINT", "https://sb-openapi.zalopay.vn/v2")
ZALOPAY_CALLBACK_URL = os.getenv(
    "ZALOPAY_CALLBACK_URL",
    "https://medconnect-aca.icydesert-d50d1a9e.southeastasia.azurecontainerapps.io/payments/zalopay-callback/",
)

FIREBASE_CREDENTIALS_PATH = os.getenv(
    "FIREBASE_CREDENTIALS_PATH",
    str(BASE_DIR / "firebase-credentials.json"),
)

CELERY_BROKER_URL = os.environ.get("CELERY_BROKER_URL", "redis://localhost:6379/0")
CELERY_RESULT_BACKEND = None
TIME_ZONE = os.environ.get("TIME_ZONE", "Asia/Ho_Chi_Minh")
CELERY_TIMEZONE = TIME_ZONE
CELERY_BEAT_SCHEDULER = "django_celery_beat.schedulers:DatabaseScheduler"
CELERY_BROKER_TRANSPORT_OPTIONS = {
    "polling_interval": 30,
}
CELERY_BEAT_MAX_LOOP_INTERVAL = 30
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_WORKER_CONCURRENCY = 1

_redis_cache_url = os.environ.get("REDIS_CACHE_URL")
if _redis_cache_url:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.redis.RedisCache",
            "LOCATION": _redis_cache_url,
        }
    }
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        }
    }

STREAM_API_KEY = os.getenv("STREAM_API_KEY")
STREAM_API_SECRET = os.getenv("STREAM_API_SECRET")

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
SCRIBE_MODEL = os.environ.get("SCRIBE_MODEL", "gemini-3.5-flash-lite")
SCRIBE_AI_TIMEOUT_MS = int(os.environ.get("SCRIBE_AI_TIMEOUT_MS", "30000"))
SCRIBE_REQUEST_TIMEOUT_SECONDS = int(
    os.environ.get("SCRIBE_REQUEST_TIMEOUT_SECONDS", "120")
)
SCRIBE_TASK_SOFT_TIME_LIMIT = int(os.environ.get("SCRIBE_TASK_SOFT_TIME_LIMIT", "90"))
SCRIBE_TASK_TIME_LIMIT = int(os.environ.get("SCRIBE_TASK_TIME_LIMIT", "110"))
SCRIBE_MAX_RETRIES = int(os.environ.get("SCRIBE_MAX_RETRIES", "2"))


AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]


LANGUAGE_CODE = "en-us"

USE_I18N = True

USE_TZ = True


STATIC_URL = "static/"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"


SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

CSRF_TRUSTED_ORIGINS = _env_list(
    "CSRF_TRUSTED_ORIGINS",
    [
        "https://medconnect-aca.icydesert-d50d1a9e.southeastasia.azurecontainerapps.io",
    ],
)

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
        },
    },
    "loggers": {
        "medconnectapp": {
            "handlers": ["console"],
            "level": os.environ.get("DJANGO_LOG_LEVEL", "INFO"),
        },
        "medical_scribe": {
            "handlers": ["console"],
            "level": os.environ.get("DJANGO_LOG_LEVEL", "INFO"),
        },
        "django.db.backends": {
            "handlers": ["console"],
            "level": "DEBUG" if _env_bool("DB_DEBUG_SQL", False) else "WARNING",
        },
    },
}
