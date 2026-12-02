from django.apps import AppConfig


class HominindexConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'hominindex'

    def ready(self):
        from . import signals  # noqa: F401  (connects the automatic updates)
