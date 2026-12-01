from __future__ import annotations

from django.apps import AppConfig


class BenchConfig(AppConfig):
    name = "apps.django_bench"
    label = "bench"  # the admin URLs read /admin/bench/product/
    default_auto_field = "django.db.models.AutoField"
