"""Configuración principal del proyecto Django de Abrazapinos."""

import os
from pathlib import Path

from dotenv import load_dotenv

# Ruta base del proyecto: BASE_DIR / 'subdirectorio'.
BASE_DIR = Path(__file__).resolve().parent.parent

# Carga la configuración local sin sobrescribir variables ya definidas por el sistema.
load_dotenv(BASE_DIR / '.env')


# Configuración rápida para desarrollo, no apta para producción.
# Consulta la documentación de despliegue en Django.

# ADVERTENCIA DE SEGURIDAD: mantén la clave secreta oculta en producción.
SECRET_KEY = 'django-insecure-etd3zrv(*2mw2csh1&sida(ldoyfdmu3w0%a)+5$givn)1ihun'

# ADVERTENCIA DE SEGURIDAD: no ejecutes DEBUG en producción.
DEBUG = True

ALLOWED_HOSTS = ['127.0.0.1', 'localhost', 'testserver']


# Definición de aplicaciones instaladas.
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'social_abrazapinos',
    'shop_abrazapinos',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'config.context_processors.contador_notificaciones',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'


# Configuración de la base de datos.
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': BASE_DIR / 'db.sqlite3',
    }
}


# Validación de contraseñas.
AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]


# Internacionalización.
LANGUAGE_CODE = 'es-es'

TIME_ZONE = 'Europe/Madrid'

USE_I18N = True

USE_TZ = True

LOGIN_REDIRECT_URL = '/social/'
LOGOUT_REDIRECT_URL = '/social/'


# Archivos estáticos (CSS, JavaScript, imágenes).
STATIC_URL = 'static/'
# MEDIA_ROOT contiene imágenes subidas por usuarios y administradores; MEDIA_URL es su ruta pública.
MEDIA_URL = 'media/'
MEDIA_ROOT = BASE_DIR / 'media'

# Stripe Checkout lee secretos del entorno; nunca se guardan credenciales en el repositorio.
STRIPE_SECRET_KEY = os.environ.get('STRIPE_SECRET_KEY', '')
STRIPE_WEBHOOK_SECRET = os.environ.get('STRIPE_WEBHOOK_SECRET', '')
STRIPE_CURRENCY = os.environ.get('STRIPE_CURRENCY', 'eur')

# La publicación directa requiere una cuenta profesional y credenciales de Meta,
# que se mantienen fuera del código y se leen desde el entorno del servidor.
INSTAGRAM_ID_CUENTA = os.environ.get('INSTAGRAM_ID_CUENTA', '')
INSTAGRAM_TOKEN_ACCESO = os.environ.get('INSTAGRAM_TOKEN_ACCESO', '')
INSTAGRAM_VERSION_API_GRAPH = os.environ.get('INSTAGRAM_VERSION_API_GRAPH', '')
INSTAGRAM_URL_BASE_PUBLICA = os.environ.get('INSTAGRAM_URL_BASE_PUBLICA', '')


# Configuración del servicio de correo.
MAILERS = {
    'default': {
        'BACKEND': 'django.core.mail.backends.console.EmailBackend',
    },
}
