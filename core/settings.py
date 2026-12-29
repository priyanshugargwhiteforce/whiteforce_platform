import os
import socket
import platform
import logging.config
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent

# ── Core ─────────────────────────────────────────────────────────────────────
# NOTE: set a real DJANGO_SECRET_KEY in .env on the VPS -- the fallback below is
# only for local development.
SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY', 'django-insecure-change-me-in-production')
DEBUG = os.environ.get('DJANGO_DEBUG', 'True') == 'True'
ALLOWED_HOSTS = os.environ.get('DJANGO_ALLOWED_HOSTS', '127.0.0.1,localhost,*').split(',')

# ── API Key (whiteforce notifications) ───────────────────────────────────────
# Clients must send:  X-API-KEY: <value>  header on every notification request.
API_SECRET_KEY = os.environ.get('API_SECRET_KEY', '')

# ── Live employee location (attendance app) ───────────────────────────────────
# The attendance backend signs a per-user JWT with this shared secret; the
# apps send it on the Socket.IO connection and as "Authorization: Bearer".
# Empty = every location request is rejected.
ATTENDANCE_JWT_SECRET = os.environ.get('ATTENDANCE_JWT_SECRET', '')
ATTENDANCE_JWT_ALGORITHM = os.environ.get('ATTENDANCE_JWT_ALGORITHM', 'HS256')
LOCATION_MIN_INTERVAL_SECONDS = int(os.environ.get('LOCATION_MIN_INTERVAL_SECONDS', '3'))
LOCATION_OFFLINE_AFTER_SECONDS = int(os.environ.get('LOCATION_OFFLINE_AFTER_SECONDS', '60'))
LOCATION_SESSION_MAX_MINUTES = int(os.environ.get('LOCATION_SESSION_MAX_MINUTES', '30'))

# ── Installed Apps ────────────────────────────────────────────────────────────
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',

    'rest_framework',

    # ── Tally API apps ────────────────────────────────────────────────────
    'config',       # tally API key/config model
    'tallyapp',     # tally XML integration
    'corsheaders',

    # ── Whiteforce Notifications app ──────────────────────────────────────
    'notifications',
    # --validator email
    'validator',

    #---Bulk Resume Upload
    'bulkresume',
]

MIDDLEWARE = [
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

CORS_ALLOW_ALL_ORIGINS = True
ROOT_URLCONF = 'core.urls'
WSGI_APPLICATION = 'core.wsgi.application'
ASGI_APPLICATION = 'core.asgi.application'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

# Database ──────────────────────────────────────────────────────────────────
# DATABASES = {
#     'default': {
#         'ENGINE': 'django.db.backends.postgresql',
#         'NAME': os.environ.get('DB_NAME'),
#         'USER': os.environ.get('DB_USER'),
#         'PASSWORD': os.environ.get('DB_PASSWORD', 'Whiteforce123@'),
#         'HOST': os.environ.get('DB_HOST', 'localhost'),
#         'PORT': os.environ.get('DB_PORT', '5432'),
#     }
# }

# Local SQLite alternative (uncomment for quick local testing without Postgres):
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': BASE_DIR / 'db.sqlite3',
    }
}

# ── Cache (used by notifications rate limiter) ────────────────────────────────
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        'LOCATION': 'whiteforce-ratelimit',
    }
}



# ── DRF ───────────────────────────────────────────────────────────────────────
REST_FRAMEWORK = {
    # Notifications use API key auth; tally views are open (or add your own)
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'notifications.authentication.ApiKeyAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.AllowAny',  # tally is open by default
    ],
    'DEFAULT_THROTTLE_CLASSES': [
        'notifications.throttles.CreateNotificationThrottle',
        'notifications.throttles.SendNotificationThrottle',
    ],
    'DEFAULT_THROTTLE_RATES': {
        'create_notification': '30/minute',
        'send_notification':   '20/minute',
        'validate_tokens':     '15/minute',
        'send_wira': '30/minute',
        'bulk_resume_upload': '10/minute',
        'single_resume_parse': '20/minute',
        'jd_resume_match': '5/minute',
        'location_api': '60/minute',

    },
    'DEFAULT_PARSER_CLASSES': [
        'rest_framework.parsers.MultiPartParser',
        'rest_framework.parsers.FormParser',
        'rest_framework.parsers.JSONParser',
    ],
}

# ── Auth password validators ───────────────────────────────────────────────────
AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

# ── i18n ──────────────────────────────────────────────────────────────────────
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True

# ── Static / Media ────────────────────────────────────────────────────────────
STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# ── FCM credentials (whiteforce notifications) ────────────────────────────────
FCM_CREDENTIALS = {
    'jobs': os.environ.get(
        'FCM_CRED_JOBS',
        str(BASE_DIR / 'credentials' / 'white-force-jobs-service-account.json'),
    ),
    'attendance': os.environ.get(
        'FCM_CRED_ATTENDANCE',
        str(BASE_DIR / 'credentials' / 'white-force-attendance-service-account.json'),
    ),
}

# Optional: the Firebase project to send to, when it differs from the key's own
# project (e.g. reusing the jobs key for attendance after granting it
# "Firebase Cloud Messaging API Admin" on the attendance project). Empty = the
# key's own project, as before.
FCM_PROJECT_IDS = {
    'jobs': os.environ.get('FCM_PROJECT_JOBS', ''),
    'attendance': os.environ.get('FCM_PROJECT_ATTENDANCE', ''),
}

# ── Logging ───────────────────────────────────────────────────────────────────
LOGS_DIR = BASE_DIR / 'logs'
LOGS_DIR.mkdir(exist_ok=True)

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'verbose': {
            'format': '[{asctime}] {levelname} {name} | {message}',
            'style': '{',
            'datefmt': '%Y-%m-%d %H:%M:%S',
        },
        'simple': {
            'format': '{levelname} {message}',
            'style': '{',
        },
    },
    'handlers': {
        'file': {
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': LOGS_DIR / 'platform.log',
            'maxBytes': 5 * 1024 * 1024,
            'backupCount': 5,
            'formatter': 'verbose',
            'encoding': 'utf-8',
        },
        'console': {
            'class': 'logging.StreamHandler',
            'formatter': 'simple',
        },
    },
    'loggers': {
        'notifications': {
            'handlers': ['file', 'console'],
            'level': 'DEBUG' if DEBUG else 'INFO',
            'propagate': False,
        },
        'tallyapp': {
            'handlers': ['file', 'console'],
            'level': 'DEBUG' if DEBUG else 'INFO',
            'propagate': False,
        },
        'bulkresume': {
            'handlers': ['file', 'console'],
            'level': 'DEBUG' if DEBUG else 'INFO',
            'propagate': False,
        },
        'django.request': {
            'handlers': ['file'],
            'level': 'WARNING',
            'propagate': False,
        },
        'root': {
            'handlers': ['console'],
            'level': 'WARNING',
        },
    },
}

# ── Redis ────────────────────────────────────────────────────────────────────
REDIS_CONFIG = {
    'HOST':     '127.0.0.1',
    'PORT':     6379,
    'DB':       0,
    'PASSWORD': None,
}

# ── Celery ────────────────────────────────────────────────────────────────────
CELERY_BROKER_URL = f"redis://{REDIS_CONFIG['HOST']}:{REDIS_CONFIG['PORT']}/{REDIS_CONFIG['DB']}"
CELERY_RESULT_BACKEND = f"redis://{REDIS_CONFIG['HOST']}:{REDIS_CONFIG['PORT']}/{REDIS_CONFIG['DB']}"
CELERY_ACCEPT_CONTENT = ['json']
CELERY_TASK_SERIALIZER = 'json'
CELERY_RESULT_SERIALIZER = 'json'
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_ROUTES = {
    'bulkresume.tasks.process_resume_task': {'queue': 'resume_parsing'},
    'bulkresume.tasks.match_resume_task': {'queue': 'resume_parsing'},
}

# ── Celery resilience (WSL mirrored networking connection-drop mitigation) ────
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_BROKER_CONNECTION_MAX_RETRIES = None  # infinite retries, never give up
CELERY_BROKER_CONNECTION_TIMEOUT = 30

# Build keepalive options using real socket constants (fixes Error 22 on Linux —
# previously hardcoded ints 1/2/3 didn't match TCP_KEEPIDLE/INTVL/CNT on this OS).
# hasattr guard keeps this safe if it ever runs on macOS/Windows, where some of
# these constants don't exist.
_socket_keepalive_options = {}
if hasattr(socket, 'TCP_KEEPIDLE'):
    _socket_keepalive_options[socket.TCP_KEEPIDLE] = 60   # seconds before first probe
if hasattr(socket, 'TCP_KEEPINTVL'):
    _socket_keepalive_options[socket.TCP_KEEPINTVL] = 10  # interval between probes
if hasattr(socket, 'TCP_KEEPCNT'):
    _socket_keepalive_options[socket.TCP_KEEPCNT] = 5     # failed probes before dead

CELERY_BROKER_TRANSPORT_OPTIONS = {
    'socket_keepalive': True,
    'socket_keepalive_options': _socket_keepalive_options,
    'retry_on_timeout': True,
}

# Worker-level: agar connection lost ho, currently running task cancel na ho
# (renamed from the old bare lowercase `worker_cancel_long_running_tasks_on_connection_loss`
# -- that key has no CELERY_ prefix, so with namespace='CELERY' in celery.py
# it was very likely never actually being read by Celery at all)
CELERY_WORKER_CANCEL_LONG_RUNNING_TASKS_ON_CONNECTION_LOSS = False

# ── Celery reliability additions ──────────────────────────────────────────
# If a worker process gets killed mid-task (e.g. hits MemoryMax, OOM,
# server restart), the task is put back on the queue for another worker
# to pick up, instead of silently vanishing and leaving the resume stuck
# in 'processing'/'queued' forever.
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True

# Each worker process only reserves 1 task at a time instead of the
# default 4 -- important here because deep-dive OCR tasks can take far
# longer than plain-text-parse tasks, so a process shouldn't hoard several
# long tasks in its local buffer while another process sits idle.
CELERY_WORKER_PREFETCH_MULTIPLIER = 1

# Hard ceiling per task -- if something (LLM call, OCR, soffice conversion)
# hangs past this despite the timeouts already added at each individual
# step, the task gets killed outright rather than blocking a worker slot
# indefinitely. Raised from the original 300s/240s: worst case for one
# resume needing deep-dive + a .doc/.docx conversion realistically adds up
# to ~450-475s (multi-page Tesseract passes + soffice conversion + two LLM
# calls), so 300s risked hard-killing legitimately slow (not stuck)
# resumes before they could finish.
CELERY_TASK_TIME_LIMIT = 600        # hard kill after 10 minutes
CELERY_TASK_SOFT_TIME_LIMIT = 540   # SoftTimeLimitExceeded raised at 9 minutes

# ── Groq — multiple keys (temporary, until company upgrades to paid tier) ────
# settings.py mein
GROQ_API_KEYS = [
    v for k, v in sorted(os.environ.items())
    if k.startswith('GROQ_API_KEY_') and v
]
GROQ_MODEL = os.environ.get('GROQ_MODEL', 'openai/gpt-oss-20b')

# ── Duplicate-check API (skip LLM parsing if email/phone already exists in DB) ─
DUPLICATE_CHECK_API_URL = os.environ.get('DUPLICATE_CHECK_API_URL', '')

# ── BulkResume: OS-specific tool paths (Tesseract / Poppler / LibreOffice) ────
if platform.system() == 'Windows':
    TESSERACT_CMD = os.environ.get(
        'TESSERACT_CMD', r'C:\Program Files\Tesseract-OCR\tesseract.exe'
    )
    POPPLER_PATH = os.environ.get(
        'POPPLER_PATH', r'C:\poppler-26.02.0\Library\bin'
    )
    SOFFICE_PATH = os.environ.get(
        'SOFFICE_PATH', r'C:\Program Files\LibreOffice\program\soffice.exe'
    )
else:
    # Linux (VPS) — tools resolved from system PATH after `apt install`
    TESSERACT_CMD = os.environ.get('TESSERACT_CMD', None)
    POPPLER_PATH = os.environ.get('POPPLER_PATH', None)
    SOFFICE_PATH = os.environ.get('SOFFICE_PATH', 'soffice')


# ── Gemini — multiple keys with automatic failover ───────────────────────────
# .env:
#   GEMINI_API_KEY_1=...   <- always tried first
#   GEMINI_API_KEY_2=...   <- used when key 1 hits its rate limit / quota
#   GEMINI_API_KEY_3=...
# Failover logic lives in bulkresume/services/gemini_keys.py.
# IMPORTANT: free-tier quota is per Google Cloud PROJECT, not per key -- create
# each key in a DIFFERENT project or all keys will hit the limit together.
# (sorted() is lexicographic: fine for _1.._9; use zero-padded names past 9.)
GEMINI_API_KEYS = []
for _k, _v in sorted(os.environ.items()):
    if _k.startswith('GEMINI_API_KEY_') and _v and _v not in GEMINI_API_KEYS:
        GEMINI_API_KEYS.append(_v)

# Backward compat: the old single GEMINI_API_KEY still works if no numbered keys exist.
GEMINI_API_KEY = os.environ.get('GEMINI_API_KEY', '')
if not GEMINI_API_KEYS and GEMINI_API_KEY:
    GEMINI_API_KEYS = [GEMINI_API_KEY]

GEMINI_MODEL = os.environ.get('GEMINI_MODEL', 'gemini-3.5-flash-lite')

# Failover tuning (all optional, seconds):
GEMINI_KEY_COOLDOWN = int(os.environ.get('GEMINI_KEY_COOLDOWN', 65))             # per-minute (RPM/TPM) limit
GEMINI_DAILY_COOLDOWN = int(os.environ.get('GEMINI_DAILY_COOLDOWN', 3600))       # daily quota (RPD) exhausted
GEMINI_INVALID_KEY_COOLDOWN = int(os.environ.get('GEMINI_INVALID_KEY_COOLDOWN', 3600))  # invalid/leaked key
GEMINI_MAX_WAIT = int(os.environ.get('GEMINI_MAX_WAIT', 30))     



GEMINI_BULK_API_KEYS = [
    k for k in (os.environ.get(f'GEMINI_BULK_API_KEY_{i}', '').strip() for i in range(1, 11)) if k
]                # if all keys are cooling, wait at most this long


BULK_USE_GROQ = os.environ.get('BULK_USE_GROQ', 'true').lower() == 'true'

# ── Claude — bulk-parse fallback after Groq + POST /api/resumes/parse-claude/ ──
ANTHROPIC_API_KEY = os.environ.get('ANTHROPIC_API_KEY', '')
# Only needed if the key is NOT scoped to a workspace (Console -> Workspaces -> ID, "wrkspc_...")
ANTHROPIC_WORKSPACE_ID = os.environ.get('ANTHROPIC_WORKSPACE_ID', '')
# Env names are prefixed with RESUME_ because Claude Code itself exports
# CLAUDE_EFFORT, which Django would silently pick up if started from it.
CLAUDE_MODEL = os.environ.get('RESUME_CLAUDE_MODEL', 'claude-haiku-5-5')
CLAUDE_EFFORT = os.environ.get('RESUME_CLAUDE_EFFORT', 'low')  # low | medium | high
# ── Email Validator ───────────────────────────────────────────────────────────
EMAIL_VALIDATOR = {
    'MAX_WORKERS':      50,
    'BATCH_MAX_EMAILS': 500,
}

CELERY_BEAT_SCHEDULE = {
    'dispatch-pending-resumes': {
        'task': 'bulkresume.tasks.dispatch_pending_resumes',
        'schedule': 30.0,  # every 30 seconds — fine for local testing
    },
}

DATA_UPLOAD_MAX_NUMBER_FILES = 1500