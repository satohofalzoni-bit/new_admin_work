from django.core.management.base import BaseCommand

from core.media_publish_service import run_all_media_publish_backlink_checks


class Command(BaseCommand):
    help = '检测媒体发布记录的反链可达性（供定时任务或手动执行）'

    def handle(self, *args, **options):
        result = run_all_media_publish_backlink_checks()
        self.stdout.write(
            self.style.SUCCESS(
                '检测完成：共检测 {checked} 条，更新 {updated} 条 '
                '（正常 {ok}，失效 {fail}，无反链跳过 {empty_skipped}）'.format(**result)
            )
        )
