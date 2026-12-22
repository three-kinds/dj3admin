from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar, TypedDict, cast

from django.apps import AppConfig
from django.contrib.admin.sites import AdminSite

if TYPE_CHECKING:
    from django.db.models import Model

# If the index value for the app or model is not set, this value will be used.
_DEFAULT_INDEX = 99999


class ModelOrderConfig(TypedDict):
    index: int


class AppOrderConfig(TypedDict):
    index: int
    models: dict[type[Model], ModelOrderConfig]


class OrderedAdminSite(AdminSite):
    ordered_apps: ClassVar[dict[type[AppConfig], AppOrderConfig]] = {}
    """
    ordered_apps = {
        AuthAppConfig: {
            "index": 1,
            "models": {
                Group: {"index": 1},
                User: {"index": 2},
            }
        }
    }
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._ordered_apps: dict[str, AppOrderConfig] = {}
        for app_config, info in self.ordered_apps.items():
            # Concrete AppConfig subclasses define `name` as a class attribute.
            app_label = cast(Any, app_config).name.split(".")[-1]
            self._ordered_apps[app_label] = info

    def get_app_list(self, request, app_label=None):
        app_dict = self._build_app_dict(request, app_label)
        for label, app_info in app_dict.items():
            app_index_info = self._ordered_apps.get(label, None)
            if app_index_info is not None:
                app_info["index"] = app_index_info["index"]
                for model_info in app_info["models"]:
                    model_index_info = app_index_info["models"].get(
                        model_info["model"], None
                    )
                    if model_index_info is not None:
                        model_info["index"] = model_index_info["index"]

        app_list = sorted(
            app_dict.values(), key=lambda x: x.get("index", _DEFAULT_INDEX)
        )

        for app in app_list:
            app["models"].sort(key=lambda x: x.get("index", _DEFAULT_INDEX))

        return app_list
