from typing import cast

from django.conf import settings
from django.contrib.admin.forms import AdminAuthenticationForm
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.http import HttpRequest
from django.utils.translation import gettext_lazy as _

THROTTLED_LOGIN_EXPIRED_RATE_SECONDS = 60 * 60
THROTTLED_LOGIN_MAX_ERROR_COUNT = 10


def get_ip(request: HttpRequest) -> str:
    x_forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR")
    if x_forwarded_for:
        ip = x_forwarded_for.split(",")[0].strip()
    else:
        ip = request.META.get("REMOTE_ADDR", "")
    return ip


class ThrottledLoginForm(AdminAuthenticationForm):
    expired_rate_seconds = getattr(
        settings,
        "THROTTLED_LOGIN_EXPIRED_RATE_SECONDS",
        THROTTLED_LOGIN_EXPIRED_RATE_SECONDS,
    )
    max_error_count = getattr(
        settings, "THROTTLED_LOGIN_MAX_ERROR_COUNT", THROTTLED_LOGIN_MAX_ERROR_COUNT
    )

    def clean(self):
        # Check whether the error count of the IP has reached the max_error_count.
        ip = get_ip(cast(HttpRequest, self.request))
        cache_key = f"admin:login:error_count:{ip}"
        if cache.get(cache_key, 0) >= self.max_error_count:
            raise ValidationError(
                _(
                    "Too many incorrect login attempts. You will not be able to login for the time being!"
                ),
                code="invalid",
            )

        try:
            cleaned_data = super().clean()
        except ValidationError:
            # Update the error count and expired time of the IP.
            try:
                count = cache.incr(cache_key)
            except ValueError:
                count = 1
            cache.set(cache_key, count, self.expired_rate_seconds)
            raise

        # Login success, clear the error count of the IP.
        cache.delete(cache_key)
        return cleaned_data
