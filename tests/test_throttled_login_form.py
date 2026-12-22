import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from tests.django_test_config import configure_django

configure_django()

from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth.forms import AuthenticationForm
from django.core.cache.backends.locmem import LocMemCache
from django.core.exceptions import ValidationError
from django.http import HttpRequest

from dj3admin.sites.throttled_login_form import (
    THROTTLED_LOGIN_EXPIRED_RATE_SECONDS,
    THROTTLED_LOGIN_MAX_ERROR_COUNT,
    ThrottledLoginForm,
    get_ip,
)


def _request(
    remote_addr: str | None = None, forwarded_for: str | None = None
) -> HttpRequest:
    request = HttpRequest()
    request.META.clear()
    if remote_addr is not None:
        request.META["REMOTE_ADDR"] = remote_addr
    if forwarded_for is not None:
        request.META["HTTP_X_FORWARDED_FOR"] = forwarded_for
    return request


class GetIpTests(unittest.TestCase):
    def test_uses_first_x_forwarded_for_entry_and_strips_whitespace(self):
        request = _request(
            remote_addr="192.0.2.1",
            forwarded_for="  203.0.113.10 , 70.41.3.18, 150.172.238.178",
        )
        self.assertEqual(get_ip(request), "203.0.113.10")

    def test_single_x_forwarded_for_value_without_comma(self):
        request = _request(remote_addr="192.0.2.1", forwarded_for="203.0.113.11")
        self.assertEqual(get_ip(request), "203.0.113.11")

    def test_falls_back_to_remote_addr_when_x_forwarded_for_missing_or_falsy(self):
        for forwarded_for in (None, ""):
            with self.subTest(forwarded_for=forwarded_for):
                request = _request(
                    remote_addr="192.0.2.20", forwarded_for=forwarded_for
                )
                self.assertEqual(get_ip(request), "192.0.2.20")

    def test_returns_empty_string_when_no_ip_headers_present(self):
        self.assertEqual(get_ip(_request()), "")
        self.assertEqual(get_ip(_request(forwarded_for="")), "")

    def test_whitespace_only_x_forwarded_for_yields_stripped_empty_first_entry(self):
        request = _request(remote_addr="192.0.2.30", forwarded_for="   , 10.0.0.1")
        self.assertEqual(get_ip(request), "")


class ThrottledLoginFormUnitTests(unittest.TestCase):
    def setUp(self):
        self.mock_cache: MagicMock = self.enterContext(
            patch("dj3admin.sites.throttled_login_form.cache")
        )
        self.super_clean = self.enterContext(
            patch.object(AuthenticationForm, "clean", autospec=True)
        )

    def _make_form(
        self,
        remote_addr: str | None = "192.0.2.100",
        forwarded_for: str | None = None,
    ) -> ThrottledLoginForm:
        return ThrottledLoginForm(
            request=_request(remote_addr=remote_addr, forwarded_for=forwarded_for),
            data={"username": "alice", "password": "secret"},
        )

    def test_default_limits_match_module_constants(self):
        self.assertTrue(issubclass(ThrottledLoginForm, AdminAuthenticationForm))
        self.assertEqual(THROTTLED_LOGIN_EXPIRED_RATE_SECONDS, 3600)
        self.assertEqual(THROTTLED_LOGIN_MAX_ERROR_COUNT, 10)
        self.assertEqual(
            ThrottledLoginForm.expired_rate_seconds,
            THROTTLED_LOGIN_EXPIRED_RATE_SECONDS,
        )
        self.assertEqual(
            ThrottledLoginForm.max_error_count, THROTTLED_LOGIN_MAX_ERROR_COUNT
        )

    def test_blocks_at_or_above_max_error_count_without_authenticating(self):
        key = "admin:login:error_count:192.0.2.100"

        for cached_count in (
            THROTTLED_LOGIN_MAX_ERROR_COUNT,
            THROTTLED_LOGIN_MAX_ERROR_COUNT + 5,
        ):
            with self.subTest(cached_count=cached_count):
                self.mock_cache.reset_mock()
                self.super_clean.reset_mock()
                self.mock_cache.get.return_value = cached_count
                form = self._make_form()

                with self.assertRaises(ValidationError) as ctx:
                    form.clean()

                self.assertEqual(ctx.exception.code, "invalid")
                self.assertEqual(
                    [str(message) for message in ctx.exception.messages],
                    [
                        "Too many incorrect login attempts. You will not be able to login for the time being!"
                    ],
                )
                self.mock_cache.get.assert_called_once_with(key, 0)
                self.super_clean.assert_not_called()
                self.mock_cache.incr.assert_not_called()
                self.mock_cache.set.assert_not_called()
                self.mock_cache.delete.assert_not_called()

    def test_respects_instance_max_error_count_override(self):
        self.mock_cache.get.return_value = 3
        form = self._make_form()
        form.max_error_count = 3

        with self.assertRaises(ValidationError):
            form.clean()

        self.mock_cache.get.assert_called_once_with(
            "admin:login:error_count:192.0.2.100", 0
        )
        self.super_clean.assert_not_called()

    def test_successful_login_below_limit_clears_counter_and_returns_cleaned_data(self):
        key = "admin:login:error_count:192.0.2.100"
        self.mock_cache.get.return_value = THROTTLED_LOGIN_MAX_ERROR_COUNT - 1
        expected_data = {"username": "alice", "password": "secret"}
        self.super_clean.return_value = expected_data
        form = self._make_form()

        cleaned_data = form.clean()

        self.assertIs(cleaned_data, expected_data)
        self.super_clean.assert_called_once_with(form)
        self.mock_cache.get.assert_called_once_with(key, 0)
        self.mock_cache.delete.assert_called_once_with(key)
        self.mock_cache.incr.assert_not_called()
        self.mock_cache.set.assert_not_called()

    def test_failed_login_increments_existing_counter_and_reraises_same_error(self):
        key = "admin:login:error_count:192.0.2.100"
        self.mock_cache.get.return_value = 4
        self.mock_cache.incr.return_value = 5
        error = ValidationError("Invalid credentials", code="invalid")
        self.super_clean.side_effect = error
        form = self._make_form()
        form.expired_rate_seconds = 1234

        with self.assertRaises(ValidationError) as ctx:
            form.clean()

        self.assertIs(ctx.exception, error)
        self.super_clean.assert_called_once_with(form)
        self.mock_cache.incr.assert_called_once_with(key)
        self.mock_cache.set.assert_called_once_with(key, 5, 1234)
        self.mock_cache.delete.assert_not_called()

    def test_failed_login_on_missing_cache_key_starts_counter_at_one(self):
        key = "admin:login:error_count:192.0.2.100"
        self.mock_cache.get.return_value = 0
        self.mock_cache.incr.side_effect = ValueError("Key not found")
        error = ValidationError("Account inactive", code="inactive")
        self.super_clean.side_effect = error
        form = self._make_form()
        form.expired_rate_seconds = 60

        with self.assertRaises(ValidationError) as ctx:
            form.clean()

        self.assertIs(ctx.exception, error)
        self.mock_cache.incr.assert_called_once_with(key)
        self.mock_cache.set.assert_called_once_with(key, 1, 60)
        self.mock_cache.delete.assert_not_called()

    def test_non_validation_errors_are_not_counted_or_cleared(self):
        self.mock_cache.get.return_value = 0
        self.super_clean.side_effect = RuntimeError("backend unavailable")
        form = self._make_form()

        with self.assertRaises(RuntimeError):
            form.clean()

        self.mock_cache.incr.assert_not_called()
        self.mock_cache.set.assert_not_called()
        self.mock_cache.delete.assert_not_called()

    def test_cache_key_uses_forwarded_client_ip_instead_of_remote_addr(self):
        self.mock_cache.get.return_value = THROTTLED_LOGIN_MAX_ERROR_COUNT
        form = self._make_form(
            remote_addr="10.0.0.1",
            forwarded_for=" 203.0.113.77 , 10.0.0.2",
        )

        with self.assertRaises(ValidationError):
            form.clean()

        self.mock_cache.get.assert_called_once_with(
            "admin:login:error_count:203.0.113.77", 0
        )

    def test_cache_key_handles_missing_ip_information(self):
        self.mock_cache.get.return_value = THROTTLED_LOGIN_MAX_ERROR_COUNT
        form = self._make_form(remote_addr=None)

        with self.assertRaises(ValidationError):
            form.clean()

        self.mock_cache.get.assert_called_once_with("admin:login:error_count:", 0)


class ThrottledLoginFormIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.cache_backend = LocMemCache(f"throttled-login-{self._testMethodName}", {})
        self.cache_backend.clear()
        self.enterContext(
            patch("dj3admin.sites.throttled_login_form.cache", self.cache_backend)
        )
        self.mock_authenticate: MagicMock = self.enterContext(
            patch("django.contrib.auth.forms.authenticate")
        )

    def _submit_login(
        self,
        remote_addr: str,
        password: str = "wrong-password",
        forwarded_for: str | None = None,
        max_error_count: int | None = None,
    ) -> tuple[ThrottledLoginForm, bool]:
        form = ThrottledLoginForm(
            request=_request(remote_addr=remote_addr, forwarded_for=forwarded_for),
            data={"username": "alice", "password": password},
        )
        if max_error_count is not None:
            form.max_error_count = max_error_count
        valid = form.is_valid()
        return form, valid

    def test_real_form_and_cache_throttle_after_ten_failures_and_isolate_ips(self):
        self.mock_authenticate.return_value = None
        key = "admin:login:error_count:203.0.113.40"

        for expected_count in range(1, THROTTLED_LOGIN_MAX_ERROR_COUNT + 1):
            form, valid = self._submit_login(
                "203.0.113.40", password=f"bad-{expected_count}"
            )
            self.assertFalse(valid)
            self.assertNotIn("Too many incorrect login attempts", str(form.errors))
            self.assertEqual(self.cache_backend.get(key), expected_count)

        self.assertEqual(
            self.mock_authenticate.call_count, THROTTLED_LOGIN_MAX_ERROR_COUNT
        )

        # Even credentials that would otherwise succeed are rejected while throttled.
        self.mock_authenticate.return_value = SimpleNamespace(is_active=True)
        form, valid = self._submit_login("203.0.113.40", password="correct-password")
        self.assertFalse(valid)
        self.assertIn("Too many incorrect login attempts", str(form.errors))
        self.assertEqual(
            self.mock_authenticate.call_count, THROTTLED_LOGIN_MAX_ERROR_COUNT
        )
        self.assertEqual(self.cache_backend.get(key), THROTTLED_LOGIN_MAX_ERROR_COUNT)

        # Failures from a different client IP have their own counter.
        self.mock_authenticate.return_value = None
        _, other_valid = self._submit_login("203.0.113.41")
        self.assertFalse(other_valid)
        self.assertEqual(
            self.mock_authenticate.call_count, THROTTLED_LOGIN_MAX_ERROR_COUNT + 1
        )
        self.assertEqual(
            self.cache_backend.get("admin:login:error_count:203.0.113.41"), 1
        )
        self.assertEqual(self.cache_backend.get(key), THROTTLED_LOGIN_MAX_ERROR_COUNT)

    def test_successful_login_resets_counter_and_next_failure_starts_from_one(self):
        self.mock_authenticate.return_value = None
        key = "admin:login:error_count:198.51.100.60"

        self._submit_login("198.51.100.60")
        self._submit_login("198.51.100.60")
        self.assertEqual(self.cache_backend.get(key), 2)

        user = SimpleNamespace(is_active=True, is_staff=True)
        self.mock_authenticate.return_value = user
        form, valid = self._submit_login("198.51.100.60", password="right-password")

        self.assertTrue(valid)
        self.assertEqual(form.errors, {})
        self.assertEqual(form.cleaned_data["username"], "alice")
        self.assertIs(form.user_cache, user)
        self.assertIsNone(self.cache_backend.get(key))

        self.mock_authenticate.return_value = None
        form, valid = self._submit_login("198.51.100.60")
        self.assertFalse(valid)
        self.assertNotIn("Too many incorrect login attempts", str(form.errors))
        self.assertEqual(self.cache_backend.get(key), 1)

    def test_custom_instance_limit_blocks_before_authenticating_again(self):
        self.mock_authenticate.return_value = None
        key = "admin:login:error_count:198.51.100.61"

        for expected_count in (1, 2):
            _, valid = self._submit_login("198.51.100.61", max_error_count=2)
            self.assertFalse(valid)
            self.assertEqual(self.cache_backend.get(key), expected_count)

        self.mock_authenticate.return_value = SimpleNamespace(is_active=True)
        form, valid = self._submit_login(
            "198.51.100.61", password="right-password", max_error_count=2
        )
        self.assertFalse(valid)
        self.assertIn("Too many incorrect login attempts", str(form.errors))
        self.assertEqual(self.mock_authenticate.call_count, 2)

    def test_inactive_user_rejection_from_parent_clean_increments_counter(self):
        self.mock_authenticate.return_value = SimpleNamespace(
            is_active=False, is_staff=True
        )

        form, valid = self._submit_login("192.0.2.200", password="right-password")

        self.assertFalse(valid)
        self.assertTrue(form.errors)
        self.assertEqual(
            self.cache_backend.get("admin:login:error_count:192.0.2.200"),
            1,
        )
        self.mock_authenticate.assert_called_once()

    def test_non_staff_user_rejected_by_admin_form_and_counted(self):
        self.mock_authenticate.return_value = SimpleNamespace(
            is_active=True, is_staff=False
        )

        form, valid = self._submit_login("192.0.2.201", password="right-password")

        self.assertFalse(valid)
        self.assertIn("staff account", str(form.errors))
        self.assertEqual(
            self.cache_backend.get("admin:login:error_count:192.0.2.201"),
            1,
        )

    def test_forwarded_clients_behind_same_ip_share_counter(self):
        self.mock_authenticate.return_value = None
        key = "admin:login:error_count:203.0.113.90"

        self._submit_login("10.0.0.1", forwarded_for="203.0.113.90, 10.0.0.10")
        self._submit_login("10.0.0.2", forwarded_for=" 203.0.113.90 , 10.0.0.11")

        self.assertEqual(self.cache_backend.get(key), 2)
        self.assertIsNone(self.cache_backend.get("admin:login:error_count:10.0.0.1"))
        self.assertIsNone(self.cache_backend.get("admin:login:error_count:10.0.0.2"))
