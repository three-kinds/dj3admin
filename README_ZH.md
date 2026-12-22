# dj3admin

[English](README.md) | 简体中文

* 一些基于 Django Admin 的个人工具集。

## 1. 功能

* `OrderedAdminSite`：自定义后台 app 和 model 的显示顺序。
* `ThrottledLoginForm`：为后台登录增加按 IP 统计的失败次数限制，并保留仅 staff 用户可登录的校验（继承 `AdminAuthenticationForm`）。

## 2. 安装

要求 Python >= 3.11、Django >= 5.2.20。

```shell
# pip
pip install dj3admin

# uv
uv add dj3admin
```

## 3. 快速上手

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
