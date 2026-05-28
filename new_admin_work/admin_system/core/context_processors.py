from .models import KnowledgeCategory
from .views import CQ_SESSION_TASK_REMINDER_ACK, _cq_staff_pending_publish_client_ids


def cq_task_reminder_nav(request):
    """侧栏「任务提醒」角标：有待处理客户且与上次进入任务提醒页时的快照不一致时显示。"""
    blank = {'cq_task_reminder_badge_count': 0, 'cq_task_reminder_show_badge': False}
    user = getattr(request, 'user', None)
    if not user or not user.is_authenticated or getattr(user, 'is_superuser', False):
        return blank

    ids = _cq_staff_pending_publish_client_ids(user)
    if not ids:
        return blank

    ack_raw = request.session.get(CQ_SESSION_TASK_REMINDER_ACK)
    try:
        ack_sorted = sorted(int(x) for x in (ack_raw or []))
    except (TypeError, ValueError):
        ack_sorted = []

    cur_sorted = list(ids)
    show = cur_sorted != ack_sorted
    return {
        'cq_task_reminder_badge_count': len(cur_sorted),
        'cq_task_reminder_show_badge': show,
    }


def nav_knowledge_clients(request):
    user = getattr(request, 'user', None)
    if not user or not user.is_authenticated:
        qs = KnowledgeCategory.objects.none()
    elif user.is_superuser:
        qs = KnowledgeCategory.objects.order_by('name', 'id')
    else:
        qs = (
            KnowledgeCategory.objects.filter(staff_access_users=user)
            .order_by('name', 'id')
            .distinct()
        )
    return {'nav_knowledge_clients': qs}
