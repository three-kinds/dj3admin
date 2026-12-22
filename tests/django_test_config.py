import django
from django.conf import settings


def configure_django() -> None:
    """Configure minimal Django settings for tests run by stdlib unittest."""
    if not settings.configured:
        settings.configure(
            SECRET_KEY="dj3admin-test-secret-key",
            DEBUG=False,
            ALLOWED_HOSTS=["testserver", "localhost"],
            USE_I18N=False,
            USE_TZ=True,
            INSTALLED_APPS=[
                "django.contrib.auth",
                "django.contrib.contenttypes",
                "django.contrib.admin",
            ],
            MIDDLEWARE=[],
            DATABASES={
                "default": {
                    "ENGINE": "django.db.backends.sqlite3",
                    "NAME": ":memory:",
                }
            },
            CACHES={
                "default": {
                    "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                    "LOCATION": "dj3admin-tests",
                }
            },
            DEFAULT_AUTO_FIELD="django.db.models.BigAutoField",
            ROOT_URLCONF="tests.urls",
        )
    django.setup()
