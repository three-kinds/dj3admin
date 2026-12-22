# dj3admin

English | [简体中文](README_ZH.md)

* Some personal utility tools built on Django Admin.

## 1. Features

* `OrderedAdminSite`: Customizes the order of apps and models in the admin app list.
* `ThrottledLoginForm`: Adds per-IP login failure throttling to Django admin's login form while keeping the staff-only check (`AdminAuthenticationForm`).

## 2. Installation

Requires Python >= 3.11 and Django >= 5.2.20.

```shell
# pip
pip install dj3admin

# uv
uv add dj3admin
```

## 3. Quick Start

```python
from django.contrib.auth.apps import AuthConfig
from django.contrib.auth.models import Group, User

from dj3admin.sites.ordered_admin_site import OrderedAdminSite
from dj3admin.sites.throttled_login_form import ThrottledLoginForm


class MyAdminSite(OrderedAdminSite):
    login_form = ThrottledLoginForm
    ordered_apps = {
        AuthConfig: {
            "index": 1,
            "models": {
                User: {"index": 1},
                Group: {"index": 2},
            },
        },
    }

```
