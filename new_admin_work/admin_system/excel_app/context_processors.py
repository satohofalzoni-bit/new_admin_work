from django.conf import settings


def coze_oauth_banner(request):
    sess = getattr(request, 'session', None)
    if not sess:
        return {'coze_oauth_linked': False}
    linked = bool(sess.get('coze_oauth_access_token') or sess.get('coze_oauth_refresh_token'))
    return {'coze_oauth_linked': linked}


def excel_mount(request):
    """前端 fetch 与子路径挂载一致（挂载在 EXCEL_MOUNT_PATH 下）。"""
    raw = getattr(settings, 'EXCEL_MOUNT_PATH', '/copywriting-generate').strip().rstrip('/')
    prefix = raw or ''
    return {'excel_mount_prefix': prefix}
