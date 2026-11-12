"""Configuración del Sistema de Honorarios.

Los valores sensibles o dependientes del entorno se leen de variables de entorno
(o de un archivo .env en la raíz del proyecto, ver .env.example).
"""
import os
from pathlib import Path

import dj_database_url
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

CLAVE_DE_DESARROLLO = "dev-inseguro-cambiar-en-produccion"
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY") or CLAVE_DE_DESARROLLO
DEBUG = os.environ.get("DJANGO_DEBUG", "1") == "1"
ALLOWED_HOSTS = [h for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if h]

# Render informa el dominio público del servicio en esta variable.
RENDER_EXTERNAL_HOSTNAME = os.environ.get("RENDER_EXTERNAL_HOSTNAME")
if RENDER_EXTERNAL_HOSTNAME:
    ALLOWED_HOSTS.append(RENDER_EXTERNAL_HOSTNAME)
CSRF_TRUSTED_ORIGINS = [f"https://{h}" for h in ALLOWED_HOSTS if h not in ("localhost", "127.0.0.1")]

if not DEBUG:
    if SECRET_KEY == CLAVE_DE_DESARROLLO:
        from django.core.exceptions import ImproperlyConfigured

        raise ImproperlyConfigured("Definí DJANGO_SECRET_KEY: no se puede usar la clave de desarrollo en producción.")
    # Render termina el HTTPS en su proxy y avisa con este encabezado.
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = os.environ.get("DJANGO_SSL_REDIRECT", "1") == "1"
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True

INSTALLED_APPS = [
    "apps.core.admin_site.HonorariosAdminConfig",  # admin de Django organizado por tarea
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "apps.core",
    "apps.clientes",
    "apps.parametros",
    "apps.honorarios",
    "apps.migracion",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",  # sirve /static/ en producción sin otro servidor
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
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

# SQLite por defecto en desarrollo; para PostgreSQL definir DATABASE_URL, p. ej.
# postgres://honorarios:clave@localhost:5432/honorarios
DATABASES = {
    "default": dj_database_url.config(
        default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}",
        conn_max_age=600,
        conn_health_checks=True,
    )
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "es-ar"
TIME_ZONE = "America/Argentina/Buenos_Aires"
USE_I18N = True
USE_TZ = True
USE_THOUSAND_SEPARATOR = True

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "inicio"
LOGOUT_REDIRECT_URL = "login"

# --- Integraciones -----------------------------------------------------------
# API de Series de Tiempo (datos.gob.ar). IPC Nivel General Nacional, base dic-2016 (INDEC).
IPC_API_URL = os.environ.get("IPC_API_URL", "https://apis.datos.gob.ar/series/api/series/")
IPC_SERIE_ID = os.environ.get("IPC_SERIE_ID", "148.3_INIVELNAL_DICI_M_26")
# Decimales con que se redondea la variación del IPC al proponer el % del período
# (el Excel usa 1 decimal de porcentaje: 3,38 % -> 0,034).
IPC_DECIMALES_PROPUESTA = int(os.environ.get("IPC_DECIMALES_PROPUESTA", "3"))

# Usa el almacén de certificados del sistema operativo para HTTPS (necesario cuando
# un antivirus o proxy inspecciona TLS con su propia raíz, como Avast en esta PC).
if os.environ.get("USAR_TRUSTSTORE", "1") == "1":
    try:
        import truststore

        truststore.inject_into_ssl()
    except ImportError:  # pragma: no cover
        pass

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "INFO"},
}
