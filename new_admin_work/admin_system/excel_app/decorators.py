"""Access control for 文案生成 (Excel → 文章)."""
from functools import wraps

from django.contrib import messages
from django.contrib.auth.views import redirect_to_login
from django.shortcuts import redirect


def excel_superuser_required(view_func):
    """与「视频产出」一致：仅超级用户可使用文案生成工具。"""

    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not request.user.is_superuser:
            messages.warning(request, '仅限管理员访问。')
            return redirect('index')
        return view_func(request, *args, **kwargs)

    return _wrapped
