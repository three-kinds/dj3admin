import unittest
from typing import Any
from unittest.mock import patch

from tests.django_test_config import configure_django

configure_django()

from django.apps import AppConfig
from django.contrib.admin import ModelAdmin
from django.contrib.admin.apps import AdminConfig
from django.contrib.admin.models import LogEntry
from django.contrib.admin.sites import all_sites
from django.contrib.auth.apps import AuthConfig
from django.contrib.auth.models import Group, Permission, User
from django.contrib.contenttypes.models import ContentType
from django.http import HttpRequest
from django.test import RequestFactory, override_settings
from django.urls import reverse

from dj3admin.sites.ordered_admin_site import (
    _DEFAULT_INDEX,
    AppOrderConfig,
    OrderedAdminSite,
)


def _app_info(app_label: str, models: list[type], **extra: Any) -> dict[str, Any]:
    info: dict[str, Any] = {
        "name": app_label.upper(),
        "app_label": app_label,
        "app_url": f"/admin/{app_label}/",
        "has_module_perms": True,
        "models": [{"model": model, "name": model.__name__} for model in models],
    }
    info.update(extra)
    return info


def _model_names(app_info: dict[str, Any]) -> list[str]:
    return [
        model["object_name"] if "object_name" in model else model["name"]
        for model in app_info["models"]
    ]


class _PermissiveModelAdmin(ModelAdmin):
    def has_module_permission(self, request):
        return True

    def get_model_perms(self, request):
        return {"add": True, "change": True, "delete": True, "view": True}


class OrderedAdminSiteInitTests(unittest.TestCase):
    def _make_site(
        self,
        ordered_apps: dict[type[AppConfig], AppOrderConfig] | None = None,
        name: str = "ordered_admin",
    ) -> OrderedAdminSite:
        site_class = type(
            "ConfiguredOrderedAdminSite",
            (OrderedAdminSite,),
            {"ordered_apps": ordered_apps if ordered_apps is not None else {}},
        )
        site = site_class(name=name)
        self.addCleanup(all_sites.discard, site)
        return site

    def test_default_init_sets_defaults_and_empty_ordering(self):
        default_site = OrderedAdminSite()
        self.addCleanup(all_sites.discard, default_site)

        self.assertEqual(default_site.name, "admin")
        self.assertEqual(default_site._registry, {})
        self.assertIn("delete_selected", dict(default_site.actions))
        self.assertEqual(default_site._ordered_apps, {})
        self.assertEqual(OrderedAdminSite.ordered_apps, {})

    def test_init_maps_dotted_app_names_to_app_labels(self):
        # AuthConfig defines `name` on the class; AdminConfig inherits it.
        auth_config = AuthConfig
        admin_config = AdminConfig
        auth_info: AppOrderConfig = {
            "index": 2,
            "models": {User: {"index": 1}, Group: {"index": 2}},
        }
        admin_info: AppOrderConfig = {"index": 1, "models": {}}
        ordered_apps: dict[type[AppConfig], AppOrderConfig] = {
            auth_config: auth_info,
            admin_config: admin_info,
        }

        site = self._make_site(ordered_apps, name="my_custom_admin")

        self.assertEqual(site.name, "my_custom_admin")
        self.assertEqual(site._ordered_apps, {"auth": auth_info, "admin": admin_info})

    def test_init_keeps_ordering_cache_per_instance(self):
        auth_config = AuthConfig
        ordered_apps: dict[type[AppConfig], AppOrderConfig] = {
            auth_config: {"index": 1, "models": {}}
        }

        first = self._make_site(ordered_apps)
        second = self._make_site(ordered_apps)

        self.assertIsNot(first._ordered_apps, second._ordered_apps)
        first._ordered_apps["extra"] = {"index": 99, "models": {}}
        self.assertNotIn("extra", second._ordered_apps)
        self.assertEqual(set(ordered_apps), {auth_config})
        self.assertNotIn("auth", ordered_apps)


class OrderedAdminSiteGetAppListTests(unittest.TestCase):
    def _make_site(
        self,
        ordered_apps: dict[type[AppConfig], AppOrderConfig] | None = None,
    ) -> OrderedAdminSite:
        site_class = type(
            "ConfiguredOrderedAdminSite",
            (OrderedAdminSite,),
            {"ordered_apps": ordered_apps if ordered_apps is not None else {}},
        )
        site = site_class(name="admin")
        self.addCleanup(all_sites.discard, site)
        return site

    def test_get_app_list_returns_empty_list_when_no_apps(self):
        site = self._make_site()
        request = HttpRequest()

        with patch.object(site, "_build_app_dict", return_value={}) as build_app_dict:
            result = site.get_app_list(request, app_label="auth")

        self.assertEqual(result, [])
        build_app_dict.assert_called_once_with(request, "auth")

    def test_get_app_list_passes_none_app_label_by_default(self):
        site = self._make_site()
        request = HttpRequest()

        with patch.object(site, "_build_app_dict", return_value={}) as build_app_dict:
            result = site.get_app_list(request)

        self.assertEqual(result, [])
        build_app_dict.assert_called_once_with(request, None)

    def test_orders_configured_and_unconfigured_apps_and_models(self):
        auth_config = AuthConfig
        admin_config = AdminConfig
        ordered_apps: dict[type[AppConfig], AppOrderConfig] = {
            auth_config: {
                "index": 20,
                "models": {User: {"index": 1}, Group: {"index": 2}},
            },
            admin_config: {
                "index": 10,
                "models": {},
            },
        }
        site = self._make_site(ordered_apps)

        app_dict = {
            "auth": _app_info("auth", [Permission, Group, User]),
            "admin": _app_info("admin", [LogEntry]),
            "contenttypes": _app_info("contenttypes", [ContentType]),
            "empty_models": _app_info("empty_models", []),
        }
        # Only configure the non-empty apps in ordered_apps so empty_models tests
        # both an app without index config and a model list without items.
        with patch.object(
            site, "_build_app_dict", return_value=app_dict
        ) as build_app_dict:
            request = HttpRequest()
            result = site.get_app_list(request)

        self.assertEqual(build_app_dict.call_count, 1)
        labels = [app["app_label"] for app in result]
        self.assertEqual(labels, ["admin", "auth", "contenttypes", "empty_models"])

        by_label = {app["app_label"]: app for app in result}
        self.assertEqual(by_label["auth"]["index"], 20)
        self.assertEqual(
            _model_names(by_label["auth"]), ["User", "Group", "Permission"]
        )
        self.assertEqual(
            [m.get("index") for m in by_label["auth"]["models"]],
            [1, 2, None],
        )
        # Permission is not configured for auth, so it must not get an index key.
        self.assertNotIn("index", by_label["auth"]["models"][2])
        self.assertEqual(by_label["admin"]["index"], 10)
        self.assertNotIn("index", by_label["admin"]["models"][0])
        self.assertNotIn("index", by_label["contenttypes"])
        self.assertEqual(by_label["empty_models"]["models"], [])

    def test_unconfigured_apps_and_models_sort_at_default_index(self):
        beyond_config: type[AppConfig] = type(
            "BeyondAppConfig", (AppConfig,), {"name": "example.beyond"}
        )
        ordered_apps: dict[type[AppConfig], AppOrderConfig] = {
            beyond_config: {
                "index": _DEFAULT_INDEX + 1,
                "models": {
                    User: {"index": _DEFAULT_INDEX},
                    Group: {"index": _DEFAULT_INDEX + 1},
                    Permission: {"index": -10},
                },
            },
        }
        site = self._make_site(ordered_apps)
        self.assertEqual(site._ordered_apps, {"beyond": ordered_apps[beyond_config]})

        # Labels without entries in _ordered_apps, plus an app explicitly ordered
        # beyond _DEFAULT_INDEX, which must sort after unconfigured apps.
        app_dict = {
            "beyond": _app_info("beyond", [User, Group, Permission]),
            "unconfigured_first": _app_info("unconfigured_first", [Group, User]),
            "unconfigured_second": _app_info("unconfigured_second", [Permission, User]),
        }
        with patch.object(site, "_build_app_dict", return_value=app_dict):
            result = site.get_app_list(HttpRequest())

        self.assertEqual(
            [app["app_label"] for app in result],
            ["unconfigured_first", "unconfigured_second", "beyond"],
        )
        by_label = {app["app_label"]: app for app in result}
        # User has index == _DEFAULT_INDEX and Group has index > _DEFAULT_INDEX,
        # so Permission (-10) comes first, User next, Group last.
        self.assertEqual(
            _model_names(by_label["beyond"]), ["Permission", "User", "Group"]
        )
        # Ties on _DEFAULT_INDEX preserve the original model/app order.
        self.assertEqual(
            _model_names(by_label["unconfigured_first"]), ["Group", "User"]
        )
        self.assertEqual(
            _model_names(by_label["unconfigured_second"]), ["Permission", "User"]
        )

    def test_default_index_tie_preserves_input_order_for_apps_and_models(self):
        auth_config = AuthConfig
        site = self._make_site(
            {
                auth_config: {
                    "index": _DEFAULT_INDEX,
                    "models": {User: {"index": _DEFAULT_INDEX}},
                }
            }
        )
        app_dict = {
            "auth": _app_info("auth", [Group, User, Permission]),
            "other": _app_info("other", []),
        }
        with patch.object(site, "_build_app_dict", return_value=app_dict):
            result = site.get_app_list(HttpRequest())

        self.assertEqual([app["app_label"] for app in result], ["auth", "other"])
        self.assertEqual(_model_names(result[0]), ["Group", "User", "Permission"])

    def test_existing_index_is_kept_when_app_or_model_not_configured(self):
        site = self._make_site()
        app_dict = {
            "configured_elsewhere": _app_info("configured_elsewhere", [User], index=5),
        }
        app_dict["configured_elsewhere"]["models"][0]["index"] = 7

        with patch.object(site, "_build_app_dict", return_value=app_dict):
            result = site.get_app_list(HttpRequest())

        self.assertEqual(result[0]["index"], 5)
        self.assertEqual(result[0]["models"][0]["index"], 7)

    def test_configured_values_replace_existing_indexes_and_configuration_is_reused(
        self,
    ):
        auth_config = AuthConfig
        ordered_apps: dict[type[AppConfig], AppOrderConfig] = {
            auth_config: {
                "index": 1,
                "models": {User: {"index": 1}},
            }
        }
        site = self._make_site(ordered_apps)

        for _ in range(2):
            app_dict = {
                "auth": _app_info("auth", [Group, User], index=500),
            }
            app_dict["auth"]["models"][0]["index"] = 600
            app_dict["auth"]["models"][1]["index"] = 700

            with patch.object(site, "_build_app_dict", return_value=app_dict):
                result = site.get_app_list(HttpRequest())

            self.assertEqual(result[0]["index"], 1)
            self.assertEqual(_model_names(result[0]), ["User", "Group"])
            self.assertEqual([m["index"] for m in result[0]["models"]], [1, 600])

        # Reading configuration must not rewrite the class-level mapping.
        self.assertEqual(list(ordered_apps), [auth_config])
        self.assertEqual(ordered_apps[auth_config]["models"], {User: {"index": 1}})

    def test_real_build_app_dict_integration_with_urls_and_permissions(self):
        auth_config = AuthConfig
        site = self._make_site(
            {
                auth_config: {
                    "index": 1,
                    "models": {
                        User: {"index": 2},
                        Permission: {"index": 1},
                    },
                }
            }
        )
        site.register(User, _PermissiveModelAdmin)
        site.register(Group, _PermissiveModelAdmin)
        site.register(Permission, _PermissiveModelAdmin)

        request = RequestFactory().get("/admin/")
        with override_settings(ROOT_URLCONF="tests.urls"):
            app_list = site.get_app_list(request)
            auth_only = site.get_app_list(request, app_label="auth")
            missing_only = site.get_app_list(request, app_label="admin")

        self.assertEqual(len(app_list), 1)
        self.assertEqual(len(auth_only), 1)
        self.assertEqual(auth_only[0]["app_label"], "auth")
        self.assertEqual(missing_only, [])

        auth_app = app_list[0]
        self.assertEqual(auth_app["app_label"], "auth")
        self.assertEqual(auth_app["index"], 1)
        self.assertEqual(
            auth_app["app_url"],
            reverse(
                "admin:app_list", kwargs={"app_label": "auth"}, current_app="admin"
            ),
        )
        self.assertEqual(
            _model_names(auth_app),
            ["Permission", "User", "Group"],
        )
        models_by_name = {model["object_name"]: model for model in auth_app["models"]}
        self.assertEqual(models_by_name["Permission"]["index"], 1)
        self.assertEqual(models_by_name["User"]["index"], 2)
        self.assertNotIn("index", models_by_name["Group"])
        self.assertEqual(
            models_by_name["User"]["admin_url"],
            reverse("admin:auth_user_changelist", current_app="admin"),
        )
        self.assertEqual(
            models_by_name["User"]["add_url"],
            reverse("admin:auth_user_add", current_app="admin"),
        )
