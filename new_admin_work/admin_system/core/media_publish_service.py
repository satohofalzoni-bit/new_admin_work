"""媒体发布：反链检测与批量任务。"""
import logging

from django.utils import timezone

from .models import MediaPublishRecord

logger = logging.getLogger(__name__)


def media_publish_check_backlink(url: str) -> tuple:
    """检测反链可达性，返回 (check_status, message)。"""
    import core.views as cq_views

    link = (url or '').strip()
    if not link:
        return MediaPublishRecord.CHECK_FAIL, '未填写反链'
    if not cq_views._cq_return_link_probe_target_allowed(link):
        return MediaPublishRecord.CHECK_FAIL, '链接无效或不允许探测'
    label = cq_views._cq_probe_return_link_http(link)
    if label == '正常':
        return MediaPublishRecord.CHECK_OK, '链接可访问'
    if label == '失效':
        return MediaPublishRecord.CHECK_FAIL, '链接不可访问'
    return MediaPublishRecord.CHECK_FAIL, '检测失败'


def run_all_media_publish_backlink_checks():
    """
    检测所有已填写反链的媒体发布记录，更新检测状态与时间。
    返回 {'checked': int, 'updated': int, 'ok': int, 'fail': int, 'empty_skipped': int}
    """
    now = timezone.now()
    records = list(
        MediaPublishRecord.objects.select_related('client').order_by('id')
    )
    to_update = []
    ok_count = 0
    fail_count = 0
    empty_skipped = 0

    for record in records:
        link = (record.backlink or '').strip()
        if not link:
            empty_skipped += 1
            continue
        status, msg = media_publish_check_backlink(link)
        if status == MediaPublishRecord.CHECK_OK:
            ok_count += 1
        else:
            fail_count += 1
        record.check_status = status
        record.check_message = msg
        record.checked_at = now
        record.updated_at = now
        to_update.append(record)

    if to_update:
        MediaPublishRecord.objects.bulk_update(
            to_update,
            ['check_status', 'check_message', 'checked_at', 'updated_at'],
        )

    result = {
        'checked': len(records) - empty_skipped,
        'updated': len(to_update),
        'ok': ok_count,
        'fail': fail_count,
        'empty_skipped': empty_skipped,
    }
    logger.info(
        '媒体发布反链自动检测完成：检测 %s 条，更新 %s 条（正常 %s，失效 %s，无反链跳过 %s）',
        result['checked'],
        result['updated'],
        result['ok'],
        result['fail'],
        result['empty_skipped'],
    )
    return result
