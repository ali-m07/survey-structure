import os
from pathlib import Path
from decouple import config

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = config('SECRET_KEY', default='django-insecure-survey-service-change-in-production')
DEBUG = config('DEBUG', default=True, cast=bool)
ALLOWED_HOSTS = config('ALLOWED_HOSTS', default='localhost,127.0.0.1,0.0.0.0').split(',')

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'rest_framework',
    'rest_framework.authtoken',
    'corsheaders',
    'app.surveys',
    'app.customization',
    'app.dei_module',
]

MIDDLEWARE = [
    'app.privacy.survey_privacy',
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'app.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'app.wsgi.application'

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.postgresql',
        'NAME': config('DATABASE_NAME', default='ex_platform_db'),
        'USER': config('DATABASE_USER', default='user'),
        'PASSWORD': config('DATABASE_PASSWORD', default='password'),
        'HOST': config('DATABASE_HOST', default='localhost'),
        'PORT': config('DATABASE_PORT', default='5432'),
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'UTC'
USE_I18N = True
USE_TZ = True

STATIC_URL = 'static/'
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework.authentication.SessionAuthentication',
        'rest_framework.authentication.TokenAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 20,
    'URL_FORMAT_OVERRIDE': None,
    'DEFAULT_THROTTLE_RATES': {'login':'10/min','submission':'30/min','generation':'5/min'},
}

CORS_ALLOWED_ORIGINS = config('CORS_ORIGINS', default='http://localhost:3000,http://localhost:8003').split(',')

CORS_ALLOW_ALL_ORIGINS = DEBUG  # Allow all origins in development


EMAIL_BACKEND = config("EMAIL_BACKEND", default="django.core.mail.backends.smtp.EmailBackend")
EMAIL_HOST = config("EMAIL_HOST", default="localhost")
EMAIL_PORT = config("EMAIL_PORT", default=587, cast=int)
EMAIL_HOST_USER = config("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = config("EMAIL_HOST_PASSWORD", default="")
EMAIL_USE_TLS = config("EMAIL_USE_TLS", default=True, cast=bool)
DEFAULT_FROM_EMAIL = config("DEFAULT_FROM_EMAIL", default="surveys@localhost")
SURVEY_WEB_URL = config("SURVEY_WEB_URL", default="http://localhost:3000")

STATIC_ROOT = BASE_DIR / "staticfiles"
CSRF_TRUSTED_ORIGINS = config("CSRF_TRUSTED_ORIGINS", default="http://localhost:3000").split(",")
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

DATA_UPLOAD_MAX_MEMORY_SIZE = 2 * 1024 * 1024
# Set at an HTTPS edge only after validating the forwarded protocol.
SECURE_SSL_REDIRECT = config("SECURE_SSL_REDIRECT", default=False, cast=bool)
SECURE_HSTS_SECONDS = config("SECURE_HSTS_SECONDS", default=0, cast=int)
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
if not DEBUG and SECRET_KEY == "django-insecure-survey-service-change-in-production":
    raise RuntimeError("Set SECRET_KEY in production.")

EMAIL_TIMEOUT = 10
# HMAC secret for provider delivery-event ingestion (X-2). Empty disables the
# endpoint (it answers 503 instead of faking success).
DELIVERY_WEBHOOK_SECRET = config("DELIVERY_WEBHOOK_SECRET", default="")
DIRECTORY_ORG = config("DIRECTORY_ORG", default="")
AD_HOST = config("AD_HOST", default="")
AD_BASE_DN = config("AD_BASE_DN", default="")
AD_BIND_DN = config("AD_BIND_DN", default="")
AD_BIND_PASSWORD = config("AD_BIND_PASSWORD", default="")
AD_CA_FILE = config("AD_CA_FILE", default="")
ENTRA_TENANT_ID = config("ENTRA_TENANT_ID", default="")
ENTRA_CLIENT_ID = config("ENTRA_CLIENT_ID", default="")
ENTRA_CLIENT_SECRET = config("ENTRA_CLIENT_SECRET", default="")
GRAPH_SENDER = config("GRAPH_SENDER", default="")

# AI credentials remain on the API server. An empty provider disables generation.
SURVEY_AI_PROVIDER = config('AI_PROVIDER', default='')
SURVEY_AI_URL = config('AI_BASE_URL', default='')
SURVEY_AI_MODEL = config('AI_MODEL', default='')
SURVEY_AI_API_KEY = config('AI_API_KEY', default='')
SURVEY_AI_TIMEOUT = max(1, min(90, config('AI_TIMEOUT', default=90, cast=int)))

# When true, an organization admin without a confirmed TOTP factor is refused
# on member-admin endpoints (see apis/extras.py admin()).
MFA_REQUIRED_FOR_ADMINS = config('MFA_REQUIRED_FOR_ADMINS', default=not DEBUG, cast=bool)

# Self-hosted billing kill switch (X-13): when true, pay endpoints answer 503
# with an honest message while usage metering keeps recording.
BILLING_DISABLED = config('BILLING_DISABLED', default=False, cast=bool)
BILLING_SIMULATION = config('BILLING_SIMULATION', default=False, cast=bool)

# Private response files are unavailable until both storage and scanner are configured.
SURVEY_UPLOAD_ROOT = config('SURVEY_UPLOAD_ROOT', default='')
SURVEY_UPLOAD_SCANNER = config('SURVEY_UPLOAD_SCANNER', default='')
SURVEY_UPLOAD_MAX_BYTES = config('SURVEY_UPLOAD_MAX_BYTES', default=5 * 1024 * 1024, cast=int)
SURVEY_UPLOAD_QUOTA_BYTES = config('SURVEY_UPLOAD_QUOTA_BYTES', default=100 * 1024 * 1024, cast=int)
SURVEY_UPLOAD_RETENTION_DAYS = config('SURVEY_UPLOAD_RETENTION_DAYS', default=90, cast=int)
