"""媒体发布反链定时检测（进程内后台线程）。"""
import logging
import os
import sys
import threading
import time

from django.conf import settings
from django.core.management import call_command

logger = logging.getLogger(__name__)

_scheduler_started = False
_scheduler_lock = threading.Lock()


def _scheduler_loop(interval_seconds: int) -> None:
    while True:
        try:
            call_command('check_media_publish_backlinks', verbosity=1)
        except Exception:
            logger.exception('媒体发布反链定时检测失败')
        time.sleep(interval_seconds)


def should_start_scheduler_in_process() -> bool:
    """runserver 重载时仅在子进程启动；manage.py 其它命令不启动。"""
    argv = sys.argv
    if len(argv) >= 2 and os.path.basename(argv[0]) in ('manage.py', 'manage'):
        if 'runserver' in argv[1:]:
            return os.environ.get('RUN_MAIN') == 'true'
        return False
    run_main = os.environ.get('RUN_MAIN')
    if run_main is not None:
        return run_main == 'true'
    return True


def start_media_publish_backlink_scheduler() -> None:
    """启动每 N 小时执行一次的反链检测（daemon 线程，随 Django 进程存活）。"""
    global _scheduler_started
    if not getattr(settings, 'MEDIA_PUBLISH_BACKLINK_AUTO_CHECK', True):
        return
    if not should_start_scheduler_in_process():
        return
    with _scheduler_lock:
        if _scheduler_started:
            return
        hours = getattr(settings, 'MEDIA_PUBLISH_BACKLINK_CHECK_INTERVAL_HOURS', 6)
        try:
            hours = float(hours)
        except (TypeError, ValueError):
            hours = 6.0
        if hours <= 0:
            return
        interval_seconds = int(hours * 3600)
        thread = threading.Thread(
            target=_scheduler_loop,
            args=(interval_seconds,),
            name='media-publish-backlink-check',
            daemon=True,
        )
        thread.start()
        _scheduler_started = True
        logger.info(
            '媒体发布反链自动检测已启动，间隔 %.1f 小时（pid=%s）',
            hours,
            os.getpid(),
        )
