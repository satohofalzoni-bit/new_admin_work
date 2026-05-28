import secrets
import time
from urllib.parse import urlencode

import requests
from django.conf import settings
from django.urls import reverse
from django.contrib import messages
from django.http import HttpResponseForbidden
from django.shortcuts import redirect

from excel_app.request_context import get_coze_http_request


COZE_TOKEN_URL = getattr(
    settings, 'COZE_OAUTH_TOKEN_URL', 'https://api.coze.cn/api/permission/oauth2/token'
)


def _authorize_host_strip():
    h = getattr(settings, 'COZE_OAUTH_AUTHORIZE_HOST', '') or 'https://www.coze.cn'
    return h.rstrip('/')


def oauth_authorize_path():
    ws = getattr(settings, 'COZE_OAUTH_WORKSPACE_ID', '').strip()
    if ws:
        return f'/api/permission/oauth2/workspace_id/{ws}/authorize'
    return '/api/permission/oauth2/authorize'


def oauth_build_authorize_url(state: str) -> str:
    client_id = (getattr(settings, 'COZE_OAUTH_CLIENT_ID', None) or '').strip()
    redirect_uri = (getattr(settings, 'COZE_OAUTH_REDIRECT_URI', None) or '').strip()
    base = _authorize_host_strip() + oauth_authorize_path()
    q = urlencode(
        {
            'response_type': 'code',
            'client_id': client_id,
            'redirect_uri': redirect_uri,
            'state': state,
        }
    )
    return f'{base}?{q}'


def _normalize_access_expiry(expires_in):
    if expires_in is None:
        return 0
    try:
        v = float(expires_in)
    except (TypeError, ValueError):
        return 0
    now = time.time()
    if v > 1e9:
        return v
    return now + v


def _token_post(json_body):
    secret = (getattr(settings, 'COZE_OAUTH_CLIENT_SECRET', None) or '').strip()
    if not secret:
        return None, '未配置 COZE_OAUTH_CLIENT_SECRET'
    headers = {'Authorization': f'Bearer {secret}', 'Content-Type': 'application/json'}
    try:
        r = requests.post(COZE_TOKEN_URL, headers=headers, json=json_body, timeout=60)
        data = r.json()
    except (requests.RequestException, ValueError) as e:
        return None, str(e)

    if isinstance(data.get('access_token'), str) and data['access_token']:
        return data, None

    err = (
        data.get('error_message')
        or data.get('error_description')
        or data.get('msg')
        or data.get('error')
    )
    return None, f'{err or data}'


def exchange_authorization_code(code: str):
    client_id = (getattr(settings, 'COZE_OAUTH_CLIENT_ID', None) or '').strip()
    redirect_uri = (getattr(settings, 'COZE_OAUTH_REDIRECT_URI', None) or '').strip()
    body = {
        'grant_type': 'authorization_code',
        'code': code,
        'client_id': client_id,
        'redirect_uri': redirect_uri,
    }
    return _token_post(body)


def oauth_refresh_tokens(session):
    client_id = (getattr(settings, 'COZE_OAUTH_CLIENT_ID', None) or '').strip()
    refresh_token = session.get('coze_oauth_refresh_token')
    if not refresh_token:
        return None, '缺少 refresh_token'
    body = {
        'grant_type': 'refresh_token',
        'refresh_token': refresh_token,
        'client_id': client_id,
    }
    data, err = _token_post(body)
    if err:
        return None, err
    access = data.get('access_token')
    if not access:
        return None, str(data)

    expires_at = _normalize_access_expiry(data.get('expires_in'))
    session['coze_oauth_access_token'] = access
    session['coze_oauth_access_expires'] = expires_at
    rt = data.get('refresh_token')
    if rt:
        session['coze_oauth_refresh_token'] = rt
    session.modified = True
    return access, None


def get_valid_session_token(request):
    if not getattr(settings, 'COZE_OAUTH_CLIENT_ID', '').strip():
        return None
    session = request.session
    access = session.get('coze_oauth_access_token')
    expires_at = float(session.get('coze_oauth_access_expires') or 0)

    now = time.time()
    if access and expires_at > now + 120:
        return access

    if session.get('coze_oauth_refresh_token'):
        new_access, err = oauth_refresh_tokens(session)
        if new_access:
            return new_access

    return None


def _normalize_coze_access_token(raw) -> str:
    """去掉首尾空白及误复制的「Bearer 」前缀，避免双层 Bearer 或过宽字符导致 4100。"""
    t = '' if raw is None else str(raw).strip()
    if len(t) >= 7 and t[:7].lower() == 'bearer ':
        t = t[7:].strip()
    return t


def resolve_coze_bearer_token_with_source() -> tuple[str, str]:
    """返回 (令牌, 'pat'|'oauth'|'none')。默认 pat_first。"""
    pat = _normalize_coze_access_token(getattr(settings, 'COZE_API_KEY', None))
    pref = (getattr(settings, 'COZE_AUTH_PREFERENCE', None) or 'pat_first').strip().lower()

    req = get_coze_http_request()

    def oauth_token():
        if req is not None and hasattr(req, 'session'):
            t = get_valid_session_token(req)
            if t:
                return _normalize_coze_access_token(t)
        return ''

    if pref == 'oauth_only':
        ot = oauth_token()
        return (ot, 'oauth' if ot else 'none')

    if pref == 'oauth_first':
        ot = oauth_token()
        if ot:
            return ot, 'oauth'
        return (pat, 'pat' if pat else 'none')

    # pat_first（默认）
    if pat:
        return pat, 'pat'
    ot = oauth_token()
    return (ot, 'oauth' if ot else 'none')


def resolve_coze_bearer_token() -> str:
    """Open API 使用的 Bearer。默认 pat_first：有 PAT 时用 PAT，避免会话里残留 OAuth 令牌失败时覆盖 PAT。"""
    t, _ = resolve_coze_bearer_token_with_source()
    return t


def coze_oauth_start(request):
    client_id = (getattr(settings, 'COZE_OAUTH_CLIENT_ID', None) or '').strip()
    redirect_uri = (getattr(settings, 'COZE_OAUTH_REDIRECT_URI', None) or '').strip()
    if not client_id:
        messages.error(
            request,
            '请在 .env 中配置 COZE_OAUTH_CLIENT_ID（扣子 OAuth 应用页面的「客户端 ID」）。Client Secret 已配置也不够。',
        )
        return redirect(reverse('excel_app:index'))
    if not redirect_uri:
        messages.error(request, '请在 .env 中配置 COZE_OAUTH_REDIRECT_URI，并与扣子控制台中填写的重定向 URL 完全一致。')
        return redirect(reverse('excel_app:index'))
    secret = (getattr(settings, 'COZE_OAUTH_CLIENT_SECRET', None) or '').strip()
    if not secret:
        messages.error(request, '请在 .env 中配置 COZE_OAUTH_CLIENT_SECRET。')
        return redirect(reverse('excel_app:index'))

    state = secrets.token_urlsafe(24)
    request.session['coze_oauth_state'] = state

    auth_url = oauth_build_authorize_url(state)
    return redirect(auth_url)


def coze_oauth_callback(request):
    if request.GET.get('state') != request.session.pop('coze_oauth_state', None):
        return HttpResponseForbidden('无效的 state（请从本站「扣子 OAuth」重新发起授权）')

    err = request.GET.get('error') or request.GET.get('error_description')
    if err:
        messages.error(request, f'扣子拒绝授权：{err}')
        return redirect(reverse('excel_app:index'))

    code = request.GET.get('code')
    if not code:
        messages.error(request, '未收到授权码，请重新授权。')
        return redirect(reverse('excel_app:index'))

    data, terr = exchange_authorization_code(code)
    if terr:
        messages.error(request, f'换取访问令牌失败：{terr}')
        return redirect(reverse('excel_app:index'))

    session = request.session
    session['coze_oauth_access_token'] = data.get('access_token')
    session['coze_oauth_access_expires'] = _normalize_access_expiry(data.get('expires_in'))
    if data.get('refresh_token'):
        session['coze_oauth_refresh_token'] = data['refresh_token']
    session.modified = True

    messages.success(request, '已使用扣子 OAuth 连接，Open API 将优先使用 OAuth 访问令牌（可替代 PAT）。')
    return redirect(reverse('excel_app:index'))


def coze_oauth_disconnect(request):
    if request.method != 'POST':
        return redirect(reverse('excel_app:index'))
    for k in (
        'coze_oauth_access_token',
        'coze_oauth_access_expires',
        'coze_oauth_refresh_token',
        'coze_oauth_state',
    ):
        request.session.pop(k, None)
    messages.info(request, '已清除扣子 OAuth 登录态（未删除 .env 中的 PAT）。')
    return redirect(reverse('excel_app:index'))
