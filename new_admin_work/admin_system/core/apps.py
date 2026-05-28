from django.apps import AppConfig


class CoreConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'core'

    def ready(self):
        from core.media_publish_scheduler import start_media_publish_backlink_scheduler

        start_media_publish_backlink_scheduler()
