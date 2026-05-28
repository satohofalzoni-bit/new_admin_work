from django.shortcuts import render, redirect
from django.http import Http404, JsonResponse
from django.urls import reverse
from django.contrib.auth import authenticate, login, logout
from django.contrib import messages
from django.contrib.auth.models import User
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from functools import wraps
from django.contrib.auth.views import redirect_to_login
from .models import (
    Document,
    KnowledgeCategory,
    CustomerQuestion,
    PublishPlatform,
    VideoOutput,
    VideoOutputImage,
    MediaPublishRecord,
)
from django import forms
from django.db.models import Q, Count, Sum, F
from django.core.files.base import ContentFile
from django.core.paginator import Paginator
from django.conf import settings
from django.utils import timezone
from django.core.exceptions import ValidationError
import json
import os
import re
import socket
import ipaddress
import requests
from datetime import date
from typing import Optional
from urllib.parse import urlparse


def superuser_required(view_func):
    """仅限 Django 超级用户（is_superuser），与侧栏中管理员可见菜单一致。"""

    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect_to_login(request.get_full_path())
        if not request.user.is_superuser:
            messages.warning(request, '仅限管理员访问。')
            return redirect('index')
        return view_func(request, *args, **kwargs)

    return _wrapped


LIST_PAGE_SIZE = 10
# 内容派发：单页展示全部条目（筛选仍通过 GET 参数）
CQ_LIST_PER_PAGE = 8


def _paginate_list(request, queryset, per_page=LIST_PAGE_SIZE):
    return Paginator(queryset, per_page).get_page(request.GET.get('page') or 1)


def _pagination_qs(request):
    q = request.GET.copy()
    q.pop('page', None)
    return q.urlencode()


def _cq_merge_get(request, updates):
    """将 updates 合并进当前 GET（去掉 page）；值为 None 时删除该键。"""
    q = request.GET.copy()
    q.pop('page', None)
    for key, val in updates.items():
        if val is None:
            q.pop(key, None)
        else:
            q[key] = str(val)
    return q.urlencode()


def _parse_filter_client_id(raw):
    if raw is None or raw == '':
        return None
    try:
        cid = int(str(raw).strip())
    except (ValueError, TypeError):
        return None
    if KnowledgeCategory.objects.filter(pk=cid).exists():
        return cid
    return None


def user_has_staff_client_access(user, client_or_id) -> bool:
    """普通用户是否对该客户有分发权限（超级用户始终为 True）。"""
    if not user.is_authenticated:
        return False
    if getattr(user, 'is_superuser', False):
        return True
    cid = getattr(client_or_id, 'pk', None) or getattr(client_or_id, 'id', None)
    if cid is None:
        try:
            cid = int(client_or_id)
        except (TypeError, ValueError):
            return False
    return KnowledgeCategory.objects.filter(pk=cid, staff_access_users=user).exists()


# Create your views here.

def index(request):
    categories = KnowledgeCategory.objects.all()
    return render(request, 'core/index.html', {'categories': categories})

def user_login(request):
    if request.method == 'POST':
        username = request.POST.get('username')
        password = request.POST.get('password')
        
        # 验证输入是否为空
        if not username:
            messages.error(request, '请输入账户')
            return render(request, 'core/login.html')
        if not password:
            messages.error(request, '请输入密码')
            return render(request, 'core/login.html')
        
        user = authenticate(request, username=username, password=password)
        if user is not None:
            login(request, user)
            messages.success(request, '登录成功')
            return redirect('index')
        else:
            # 检查用户是否存在
            if User.objects.filter(username=username).exists():
                messages.error(request, '密码错误')
            else:
                messages.error(request, '账户不存在')
    return render(request, 'core/login.html')

def user_register(request):
    """自助注册已关闭；普通账号仅由管理员在用户管理中创建。"""
    messages.info(request, '系统已关闭自助注册，如需账号请联系管理员在「用户管理」中开通。')
    return redirect('login')

def user_logout(request):
    logout(request)
    return redirect('index')


class AdminCreateUserForm(forms.Form):
    """管理员新建普通用户（账户支持中文，与 Django User.username 一致）。"""

    username = forms.CharField(
        label='账户',
        max_length=150,
        widget=forms.TextInput(
            attrs={'class': 'form-control form-control-sm', 'autocomplete': 'off', 'placeholder': '支持中文'}
        ),
    )
    phone = forms.CharField(
        label='手机号',
        max_length=20,
        widget=forms.TextInput(
            attrs={'class': 'form-control form-control-sm', 'autocomplete': 'off', 'placeholder': '11 位手机号'}
        ),
    )
    email = forms.EmailField(
        label='邮箱',
        required=False,
        widget=forms.EmailInput(
            attrs={'class': 'form-control form-control-sm', 'autocomplete': 'off', 'placeholder': '选填'}
        ),
    )
    password1 = forms.CharField(
        label='密码',
        widget=forms.PasswordInput(attrs={'class': 'form-control form-control-sm', 'placeholder': '••••••••'}),
    )
    password2 = forms.CharField(
        label='确认密码',
        widget=forms.PasswordInput(attrs={'class': 'form-control form-control-sm', 'placeholder': '再次输入'}),
    )

    def clean_username(self):
        u = (self.cleaned_data.get('username') or '').strip()
        if not u:
            raise forms.ValidationError('请填写账户')
        if User.objects.filter(username=u).exists():
            raise forms.ValidationError('该账户已存在')
        return u

    def clean_phone(self):
        return (self.cleaned_data.get('phone') or '').strip()

    def clean_email(self):
        email = (self.cleaned_data.get('email') or '').strip()
        if email and User.objects.filter(email=email).exists():
            raise forms.ValidationError('该邮箱已被使用')
        return email

    def clean_password2(self):
        p1 = self.cleaned_data.get('password1')
        p2 = self.cleaned_data.get('password2')
        if not p1:
            raise forms.ValidationError('请填写密码')
        if p1 != p2:
            raise forms.ValidationError('两次输入的密码不一致')
        return p2


# 用户管理视图
@superuser_required
def user_management(request):
    from collections import defaultdict

    create_user_form = AdminCreateUserForm()

    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'create_user':
            create_user_form = AdminCreateUserForm(request.POST)
            if create_user_form.is_valid():
                from .models import UserProfile

                data = create_user_form.cleaned_data
                new_user = User.objects.create_user(
                    username=data['username'],
                    email=data.get('email') or '',
                    password=data['password1'],
                )
                profile, _ = UserProfile.objects.get_or_create(user=new_user)
                profile.phone = data.get('phone') or ''
                profile.plain_password = data['password1']
                profile.save()
                messages.success(request, f'已创建用户「{new_user.username}」')
                return redirect('user_management')
        elif action == 'add_user_client_access':
            try:
                uid = int(request.POST.get('user_id', ''))
                cid = int(request.POST.get('client_id', ''))
            except (ValueError, TypeError):
                messages.error(request, '参数无效')
                return redirect('user_management')
            try:
                target = User.objects.get(pk=uid)
            except User.DoesNotExist:
                messages.error(request, '用户不存在')
                return redirect('user_management')
            if target.is_superuser:
                messages.warning(request, '超级用户无需配置客户分发权限')
                return redirect('user_management')
            client = KnowledgeCategory.objects.filter(pk=cid).first()
            if not client:
                messages.error(request, '客户不存在')
                return redirect('user_management')
            if client.staff_access_users.filter(pk=target.pk).exists():
                messages.info(request, f'用户「{target.username}」已有客户「{client.name}」的权限')
                return redirect('user_management')
            client.staff_access_users.add(target)
            messages.success(
                request,
                f'已为用户「{target.username}」添加客户「{client.name}」的权限',
            )
            return redirect('user_management')

        elif action == 'remove_user_client_access_selected':
            try:
                uid = int(request.POST.get('user_id', ''))
            except (ValueError, TypeError):
                messages.error(request, '无效的用户')
                return redirect('user_management')
            try:
                target = User.objects.get(pk=uid)
            except User.DoesNotExist:
                messages.error(request, '用户不存在')
                return redirect('user_management')
            if target.is_superuser:
                messages.warning(request, '超级用户无需配置客户分发权限')
                return redirect('user_management')
            removed = 0
            for x in request.POST.getlist('remove_accessible_clients'):
                try:
                    cid = int(x)
                except (ValueError, TypeError):
                    continue
                c = KnowledgeCategory.objects.filter(pk=cid).first()
                if c and c.staff_access_users.filter(pk=target.pk).exists():
                    c.staff_access_users.remove(target)
                    removed += 1
            if removed:
                messages.success(request, f'已从用户「{target.username}」移除 {removed} 项客户权限')
            else:
                messages.info(request, '没有可移除的权限（请确认已勾选列表中的客户）')
            return redirect('user_management')

    users = list(User.objects.order_by('id'))
    user_to_clients = defaultdict(set)
    for c in KnowledgeCategory.objects.prefetch_related('staff_access_users'):
        for su in c.staff_access_users.all():
            user_to_clients[su.pk].add(c.pk)
    for u in users:
        u.accessible_client_id_set = user_to_clients[u.pk]

    # 获取用户的UserProfile信息，并将密码添加到用户对象中
    from .models import UserProfile

    for user in users:
        try:
            profile = UserProfile.objects.get(user=user)
            user.plain_password = profile.plain_password
            user.display_phone = profile.phone if (profile.phone or '').strip() else '—'
        except UserProfile.DoesNotExist:
            UserProfile.objects.create(user=user)
            user.plain_password = None
            user.display_phone = '—'

    categories = KnowledgeCategory.objects.order_by('name', 'id')
    return render(
        request,
        'core/user_management.html',
        {
            'users': users,
            'is_admin': request.user.is_superuser,
            'categories': categories,
            'create_user_form': create_user_form,
        },
    )

_CQ_TEXTAREA_WIDGET = forms.Textarea(
    attrs={'rows': 4, 'class': 'cell-textarea form-control'}
)


class CustomerQuestionForm(forms.ModelForm):
    class Meta:
        model = CustomerQuestion
        fields = (
            'client',
            'business_kb_document',
            'business_product',
            'question_text',
            'scope_dimension',
            'scene_customer_type',
            'customer_pain_focus',
            'customer_search_direction',
            'corpus_optimization_goal',
            'content_emphasis',
            'corpus_writing_dimension',
            'llm_prompt',
        )
        widgets = {
            'client': forms.Select(attrs={'class': 'form-select'}),
            'business_kb_document': forms.Select(
                attrs={
                    'class': 'cell-select form-select js-row-autosave cq-select-business-doc',
                    'title': '业务知识库文档名称',
                }
            ),
            'business_product': _CQ_TEXTAREA_WIDGET,
            'question_text': _CQ_TEXTAREA_WIDGET,
            'scope_dimension': _CQ_TEXTAREA_WIDGET,
            'scene_customer_type': _CQ_TEXTAREA_WIDGET,
            'customer_pain_focus': _CQ_TEXTAREA_WIDGET,
            'customer_search_direction': _CQ_TEXTAREA_WIDGET,
            'corpus_optimization_goal': _CQ_TEXTAREA_WIDGET,
            'content_emphasis': _CQ_TEXTAREA_WIDGET,
            'corpus_writing_dimension': _CQ_TEXTAREA_WIDGET,
            'llm_prompt': _CQ_TEXTAREA_WIDGET,
        }

    def clean(self):
        cleaned = super().clean()
        doc = cleaned.get('business_kb_document')
        client = cleaned.get('client')
        if doc is None:
            return cleaned
        cid = getattr(client, 'pk', None) or getattr(client, 'id', None)
        if cid is None:
            return cleaned
        if doc.document_category != 'business':
            raise forms.ValidationError({'business_kb_document': '只能选择业务知识库下的文档'})
        if doc.client_id != cid and doc.category_id != cid:
            raise forms.ValidationError({'business_kb_document': '文档不属于所选客户'})
        return cleaned


def _cq_wire_business_document_field(form, client_pk):
    """「业务知识库文档」下拉；client_pk 为 None 时列出全部业务文档（选项带客户前缀，用于弹窗）。"""
    qs = (
        Document.objects.filter(document_category='business')
        .select_related('client', 'category')
        .order_by('-uploaded_at', '-id')
    )
    if client_pk is not None:
        qs = qs.filter(Q(client_id=client_pk) | Q(category_id=client_pk))
    bid = getattr(form.instance, 'business_kb_document_id', None)
    if bid:
        qs = (qs | Document.objects.filter(pk=bid).select_related('client', 'category')).distinct()
    form.fields['business_kb_document'].queryset = qs
    form.fields['business_kb_document'].required = False
    form.fields['business_kb_document'].empty_label = '（未选择）'

    def _label(obj):
        name = obj.document_display_name or f'文档#{obj.pk}'
        if client_pk is None:
            owner = obj.client or obj.category
            prefix = f'{owner.name} — ' if owner else ''
            return prefix + name
        return name

    form.fields['business_kb_document'].label_from_instance = _label


def _cq_business_kb_documents_for_ui(client_pk, page_rows):
    """当前客户业务知识库文档列表；若分页行里有关联 ID 但不在常规 queryset 中则并入（兼容孤立 FK）。"""
    base_ids = set(
        Document.objects.filter(document_category='business')
        .filter(Q(client_id=client_pk) | Q(category_id=client_pk))
        .values_list('id', flat=True)
    )
    extra_ids = set()
    for row in page_rows:
        bid = getattr(row, 'business_kb_document_id', None)
        if bid and bid not in base_ids:
            extra_ids.add(bid)
    all_ids = list(base_ids) + list(extra_ids)
    if not all_ids:
        return Document.objects.none()
    return (
        Document.objects.filter(pk__in=all_ids)
        .only('id', 'title', 'file')
        .order_by('-uploaded_at', '-id')
    )


def _customer_question_form_scoped(client: Optional[KnowledgeCategory]) -> CustomerQuestionForm:
    if client is None:
        f = CustomerQuestionForm()
        f.fields['client'].queryset = KnowledgeCategory.objects.order_by('name', 'id')
        _cq_wire_business_document_field(f, None)
    else:
        f = CustomerQuestionForm(initial={'client': client.id})
        f.fields['client'].widget = forms.HiddenInput()
        _cq_wire_business_document_field(f, client.pk)
    return f


def _cq_staff_incomplete_assigned_q() -> Q:
    return Q(staff_returns_submitted_to_admin_at__isnull=True) | Q(
        staff_returns_locked_for_edit=False
    )


def _cq_staff_pending_publish_client_ids(user):
    """仍有待处理派发问法的客户主键（已授权、已排序），供侧栏角标与任务提醒页。"""
    if not getattr(user, 'is_authenticated', False) or getattr(user, 'is_superuser', False):
        return []
    pending_ids = set(
        CustomerQuestion.objects.filter(assigned_to=user)
        .filter(_cq_staff_incomplete_assigned_q())
        .values_list('client_id', flat=True)
        .distinct()
    )
    if not pending_ids:
        return []
    allowed = KnowledgeCategory.objects.filter(
        staff_access_users=user, pk__in=pending_ids
    ).values_list('pk', flat=True)
    return sorted(allowed)


def _cq_staff_pending_publish_client_names(user):
    """普通用户侧：仍有「未进行」或「修改中」派发问法的客户名称（按名称排序）。"""
    ids = _cq_staff_pending_publish_client_ids(user)
    if not ids:
        return []
    return list(
        KnowledgeCategory.objects.filter(pk__in=ids)
        .order_by('name', 'id')
        .values_list('name', flat=True)
    )


def _cq_staff_pending_publish_client_rows(user):
    """任务提醒页：各客户下待处理条目数（仅已授权客户）。"""
    if not getattr(user, 'is_authenticated', False) or getattr(user, 'is_superuser', False):
        return []
    tallies = (
        CustomerQuestion.objects.filter(assigned_to=user)
        .filter(_cq_staff_incomplete_assigned_q())
        .values('client_id')
        .annotate(n=Count('id'))
    )
    counts = {row['client_id']: row['n'] for row in tallies}
    if not counts:
        return []
    clients = (
        KnowledgeCategory.objects.filter(staff_access_users=user, pk__in=counts.keys())
        .order_by('name', 'id')
    )
    return [{'client': c, 'pending_count': counts[c.pk]} for c in clients]


def _redirect_customer_questions_list(request, preserve_client_id=None):
    q = request.GET.copy()
    if preserve_client_id is not None:
        q['client_id'] = str(int(preserve_client_id))
    qs = q.urlencode()
    url = reverse('customer_questions_management')
    return redirect(f'{url}?{qs}' if qs else url)


CQ_RETURN_LINK_URL_RE = re.compile(r'https?://[^\s<>"{}|\\^`\[\]]+', re.IGNORECASE)


def _cq_extract_first_http_url(text: str) -> str:
    if not text or not isinstance(text, str):
        return ''
    m = CQ_RETURN_LINK_URL_RE.search(text.strip())
    if not m:
        return ''
    return m.group(0).rstrip(').,;，。、]')


def _cq_return_link_probe_target_allowed(url: str) -> bool:
    """限制 SSRF：仅 http(s)，解析到的 IP 不得为内网/回环等。"""
    try:
        parsed = urlparse(url.strip())
    except Exception:
        return False
    if parsed.scheme not in ('http', 'https'):
        return False
    host = parsed.hostname
    if not host:
        return False
    hl = host.lower().strip('.')
    if hl == 'localhost' or hl.endswith('.localhost'):
        return False
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    for _fam, _typ, _proto, _canon, sockaddr in infos:
        ip_s = sockaddr[0]
        try:
            ip = ipaddress.ip_address(ip_s)
        except ValueError:
            continue
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
        ):
            return False
    return True


CQ_SOHU_HOST_RE = re.compile(r'(?:^|\.)sohu\.com$', re.IGNORECASE)
CQ_SOHU_ARTICLE_PATH_RE = re.compile(r'/a/\d', re.IGNORECASE)
CQ_SOFT404_PATH_RE = re.compile(r'/404(?:\.html?)?$', re.IGNORECASE)
CQ_SOFT404_BODY_PHRASES = (
    '您访问的页面不见了',
    '您访问的页面已经不存在',
    '页面已经不存在',
    '页面不存在',
    '文章不存在',
    '内容不存在',
    '已删除',
    '已下线',
    '打不开',
)


def _cq_normalize_url_path(path: str) -> str:
    p = (path or '').strip()
    if not p:
        return '/'
    if not p.startswith('/'):
        p = '/' + p
    return p.rstrip('/') or '/'


def _cq_link_soft404(original_url: str, final_url: str, body_sample: str = '') -> bool:
    """
    识别返回 2xx 但实际为失效内容的「软 404」。
    搜狐等平台删除文章后常 302 到 /404.html 且仍返回 200。
    """
    try:
        orig = urlparse((original_url or '').strip())
        final = urlparse((final_url or original_url or '').strip())
    except Exception:
        return False

    orig_path = _cq_normalize_url_path(orig.path)
    final_path = _cq_normalize_url_path(final.path)
    orig_host = (orig.hostname or '').lower()
    final_host = (final.hostname or '').lower()

    if CQ_SOFT404_PATH_RE.search(final_path):
        return True

    if CQ_SOHU_HOST_RE.search(orig_host) or CQ_SOHU_HOST_RE.search(final_host):
        if CQ_SOHU_ARTICLE_PATH_RE.search(orig_path):
            if re.search(r'404missing', final_path, re.IGNORECASE):
                return True
            if '/a/' in orig_path.lower() and '/a/' not in final_path.lower():
                return True
            if orig_path != final_path:
                return True

    sample = (body_sample or '')[:65536]
    if sample:
        title_m = re.search(r'<title[^>]*>(.*?)</title>', sample, re.IGNORECASE | re.DOTALL)
        if title_m:
            title = re.sub(r'\s+', ' ', title_m.group(1)).strip()
            if re.match(r'^404\b', title, re.IGNORECASE):
                return True
            for phrase in CQ_SOFT404_BODY_PHRASES:
                if phrase in title:
                    return True
        for phrase in CQ_SOFT404_BODY_PHRASES:
            if phrase in sample:
                return True
    return False


def _cq_probe_return_link_http(url: str) -> str:
    """
    若 URL 可访问且最终状态为 2xx/3xx 返回「正常」，否则「失效」。
    无 URL 或不符合探测条件时返回空串（由调用方显示「—」）。
    """
    if not url:
        return ''
    if not _cq_return_link_probe_target_allowed(url):
        return '失效'
    headers = {
        'User-Agent': (
            'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
            '(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36'
        ),
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
        'Accept-Language': 'zh-CN,zh;q=0.9',
        'Referer': 'https://www.sohu.com/',
    }

    def is_ok_status(code):
        return code is not None and 200 <= code < 400

    # HEAD 仅用于快速判定明确失效（4xx/5xx 或已跳到 /404.html），
    # 不在 HEAD 阶段返回「正常」——搜狐等站点可能对 HEAD 不跳转，却在 GET 正文中返回 404 页。
    try:
        head_resp = requests.head(url, timeout=8, allow_redirects=True, headers=headers)
        if not is_ok_status(head_resp.status_code):
            head_resp.close()
            return '失效'
        if _cq_link_soft404(url, head_resp.url):
            head_resp.close()
            return '失效'
        head_resp.close()
    except requests.RequestException:
        pass

    try:
        r2 = requests.get(url, timeout=12, allow_redirects=True, headers=headers, stream=True)
        code = r2.status_code
        final_url = r2.url
        body_sample = ''
        try:
            chunks = []
            total = 0
            for chunk in r2.iter_content(chunk_size=8192):
                if not chunk:
                    continue
                chunks.append(chunk)
                total += len(chunk)
                if total >= 65536:
                    break
            body_sample = b''.join(chunks).decode('utf-8', errors='ignore')
        finally:
            r2.close()
    except requests.RequestException:
        return '失效'
    if not is_ok_status(code):
        return '失效'
    if _cq_link_soft404(url, final_url, body_sample):
        return '失效'
    return '正常'


def _cq_user_may_check_return_link(request, q: CustomerQuestion) -> bool:
    if not request.user.is_authenticated:
        return False
    if request.user.is_superuser:
        return True
    if q.assigned_to_id != request.user.id:
        return False
    return user_has_staff_client_access(request.user, q.client_id)


@login_required
@require_POST
def customer_questions_return_link_status(request):
    """批量检测「返回链接」文本中的首个 http(s) 网址可达性（员工用草稿字段，管理员用已上传快照）。"""
    try:
        body = json.loads(request.body.decode('utf-8') or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'ok': False, 'error': 'invalid json'}, status=400)
    raw_ids = body.get('question_ids')
    if not isinstance(raw_ids, list):
        return JsonResponse({'ok': False, 'error': 'question_ids required'}, status=400)
    ids = []
    for x in raw_ids[:64]:
        try:
            ids.append(int(x))
        except (TypeError, ValueError):
            continue
    ids = list(dict.fromkeys(ids))
    if not ids:
        return JsonResponse({'ok': True, 'results': {}})
    use_admin_snapshot = bool(request.user.is_superuser)
    qs = CustomerQuestion.objects.filter(pk__in=ids).select_related('client')
    by_id = {q.pk: q for q in qs}
    results = {}
    for qid in ids:
        q = by_id.get(qid)
        if q is None or not _cq_user_may_check_return_link(request, q):
            continue
        text = (
            (q.staff_return_link_for_admin or '').strip()
            if use_admin_snapshot
            else (q.staff_return_link or '').strip()
        )
        extracted = _cq_extract_first_http_url(text)
        if not extracted:
            results[str(qid)] = {'label': '—'}
            continue
        results[str(qid)] = {'label': _cq_probe_return_link_http(extracted)}
    return JsonResponse({'ok': True, 'results': results})


def _cq_copy_staff_working_image_to_admin_snapshot(q: CustomerQuestion) -> None:
    """将员工工作副本例图复制到管理员可见快照（或清空快照）。"""
    if q.staff_return_sample_image_for_admin:
        q.staff_return_sample_image_for_admin.delete(save=False)
        q.staff_return_sample_image_for_admin = None
    if not q.staff_return_sample_image:
        return
    src = q.staff_return_sample_image
    src.open('rb')
    try:
        data = src.read()
    finally:
        src.close()
    name = os.path.basename(src.name) or 'image.bin'
    q.staff_return_sample_image_for_admin.save(name, ContentFile(data), save=False)


def _staff_submit_returns_to_admin(request):
    """员工将当前返回链接、例图同步给管理员侧查看，并锁定编辑。"""
    question_id = request.POST.get('question_id')
    try:
        q = CustomerQuestion.objects.get(pk=int(question_id), assigned_to=request.user)
    except (ValueError, TypeError, CustomerQuestion.DoesNotExist):
        messages.error(request, '无权操作或条目不存在')
        return _redirect_customer_questions_list(request)
    q.staff_return_link_for_admin = (q.staff_return_link or '').strip()
    _cq_copy_staff_working_image_to_admin_snapshot(q)
    q.staff_returns_locked_for_edit = True
    q.staff_returns_submitted_to_admin_at = timezone.now()
    q.save(
        update_fields=[
            'staff_return_link_for_admin',
            'staff_return_sample_image_for_admin',
            'staff_returns_locked_for_edit',
            'staff_returns_submitted_to_admin_at',
        ]
    )
    messages.success(request, '已上传：管理员现在可查看本条「返回链接」与「返回例图」。')
    return _redirect_customer_questions_list(request, q.client_id)


def _staff_unlock_returns_edit(request):
    """员工解锁后可再次修改返回链接与例图。"""
    question_id = request.POST.get('question_id')
    try:
        q = CustomerQuestion.objects.get(pk=int(question_id), assigned_to=request.user)
    except (ValueError, TypeError, CustomerQuestion.DoesNotExist):
        messages.error(request, '无权操作或条目不存在')
        return _redirect_customer_questions_list(request)
    q.staff_returns_locked_for_edit = False
    q.save(update_fields=['staff_returns_locked_for_edit'])
    messages.success(request, '已解锁，可修改返回链接与返回例图；修改后请再次点击「上传」同步给管理员。')
    return _redirect_customer_questions_list(request, q.client_id)


def _save_staff_customer_returns(request):
    """派发员工保存「返回链接」「返回例图」（仅本人被指派的条目）。"""
    wants_ajax = (
        request.POST.get('cq_ajax') == '1'
        or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    )
    question_id = request.POST.get('question_id')
    try:
        q = CustomerQuestion.objects.get(pk=int(question_id), assigned_to=request.user)
    except (ValueError, TypeError, CustomerQuestion.DoesNotExist):
        err = '无权保存或条目不存在'
        if wants_ajax:
            return JsonResponse({'ok': False, 'error': err}, status=403)
        messages.error(request, err)
        return _redirect_customer_questions_list(request)
    if q.staff_returns_locked_for_edit:
        err = '当前已提交给管理员，请先点击「编辑」解锁后再修改返回链接或例图。'
        if wants_ajax:
            return JsonResponse({'ok': False, 'error': err}, status=403)
        messages.warning(request, err)
        return _redirect_customer_questions_list(request, q.client_id)
    q.staff_return_link = (request.POST.get('staff_return_link') or '').strip()
    up = request.FILES.get('staff_return_sample_image')
    if up:
        if q.staff_return_sample_image:
            q.staff_return_sample_image.delete(save=False)
        q.staff_return_sample_image = up
    elif request.POST.get('clear_staff_sample_image') == '1' and q.staff_return_sample_image:
        q.staff_return_sample_image.delete(save=False)
        q.staff_return_sample_image = None
    try:
        q.full_clean()
    except ValidationError as e:
        msg = '；'.join(str(m) for m in e.messages) if e.messages else '保存失败'
        if wants_ajax:
            return JsonResponse({'ok': False, 'error': msg}, status=400)
        messages.error(request, msg)
        return _redirect_customer_questions_list(request, q.client_id)
    q.save()
    image_url = ''
    if q.staff_return_sample_image:
        image_url = request.build_absolute_uri(q.staff_return_sample_image.url)
    if wants_ajax:
        return JsonResponse(
            {
                'ok': True,
                'staff_return_link': q.staff_return_link,
                'image_url': image_url,
            }
        )
    messages.success(request, '已保存返回链接与例图')
    return _redirect_customer_questions_list(request, q.client_id)


def _cq_publish_ajax_payload(request, q: CustomerQuestion):
    """刷新本条问法后返回其文本/视频发布文件的绝对 URL（AJAX 仅更新该行格子）。"""
    q.refresh_from_db(fields=['publish_text_file', 'publish_video_file'])

    def abs_url(field_name):
        f = getattr(q, field_name, None)
        if not f:
            return ''
        try:
            return request.build_absolute_uri(f.url)
        except (ValueError, AttributeError):
            return ''

    def file_display_name(field_name):
        f = getattr(q, field_name, None)
        if not f:
            return ''
        try:
            raw = f.name
        except AttributeError:
            return ''
        if not raw:
            return ''
        return os.path.basename(str(raw).replace('\\', '/'))

    return {
        'ok': True,
        'question_id': q.pk,
        'publish_text_url': abs_url('publish_text_file'),
        'publish_video_url': abs_url('publish_video_file'),
        'publish_text_filename': file_display_name('publish_text_file'),
        'publish_video_filename': file_display_name('publish_video_file'),
    }


def _save_publish_asset(request):
    """管理员上传或清除本条「文本发布」「视频发布」文件（每条问法独立存储）。"""
    wants_ajax = (
        request.POST.get('cq_ajax') == '1'
        or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
    )
    publish_kind = request.POST.get('publish_kind')
    if publish_kind not in ('text', 'video'):
        if wants_ajax:
            return JsonResponse({'ok': False, 'error': '无效的发布类型'}, status=400)
        messages.error(request, '无效的发布类型')
        return _redirect_customer_questions_list(request)
    question_id = request.POST.get('question_id')
    try:
        q = CustomerQuestion.objects.select_related('client').get(id=int(question_id))
    except (ValueError, TypeError, CustomerQuestion.DoesNotExist):
        if wants_ajax:
            return JsonResponse({'ok': False, 'error': '问法示例不存在'}, status=404)
        messages.error(request, '问法示例不存在')
        return _redirect_customer_questions_list(request)
    if q.admin_dispatch_locked:
        err = '该行已派发锁定，请先点击「修改工作内容」后再上传或清除发布文件'
        if wants_ajax:
            return JsonResponse({'ok': False, 'error': err}, status=403)
        messages.error(request, err)
        return _redirect_customer_questions_list(request, q.client_id)
    cid = q.client_id
    field_name = 'publish_text_file' if publish_kind == 'text' else 'publish_video_file'
    clear_key = 'clear_publish_text' if publish_kind == 'text' else 'clear_publish_video'

    if request.POST.get(clear_key) == '1':
        f = getattr(q, field_name)
        if f:
            f.delete(save=False)
            setattr(q, field_name, None)
            q.save(update_fields=[field_name])
            if wants_ajax:
                return JsonResponse(_cq_publish_ajax_payload(request, q))
            messages.success(request, '已清除文件')
        else:
            if wants_ajax:
                return JsonResponse(_cq_publish_ajax_payload(request, q))
            messages.info(request, '当前没有可清除的文件')
        return _redirect_customer_questions_list(request, cid)

    uploaded = request.FILES.get(field_name)
    if not uploaded:
        if wants_ajax:
            return JsonResponse({'ok': False, 'error': '请选择要上传的文件'}, status=400)
        messages.warning(request, '请选择要上传的文件')
        return _redirect_customer_questions_list(request, cid)

    old = getattr(q, field_name)
    setattr(q, field_name, uploaded)
    try:
        q.full_clean()
    except ValidationError as exc:
        setattr(q, field_name, old)
        msg = '文件不符合要求'
        if getattr(exc, 'error_dict', None):
            for err_list in exc.error_dict.values():
                if err_list:
                    msg = str(err_list[0])
                    break
        elif exc.messages:
            msg = exc.messages[0]
        if wants_ajax:
            return JsonResponse({'ok': False, 'error': msg}, status=400)
        messages.error(request, msg)
        return _redirect_customer_questions_list(request, cid)
    if old:
        old.delete(save=False)
    q.save(update_fields=[field_name])
    if wants_ajax:
        return JsonResponse(_cq_publish_ajax_payload(request, q))
    messages.success(request, '上传成功')
    return _redirect_customer_questions_list(request, cid)


class VideoOutputForm(forms.ModelForm):
    class Meta:
        model = VideoOutput
        fields = ('client', 'subject', 'business', 'copy_text')
        widgets = {
            'client': forms.Select(attrs={'id': 'id_vo_client', 'class': 'form-select'}),
            'subject': forms.TextInput(attrs={'placeholder': '必填', 'maxlength': 200, 'class': 'form-control'}),
            'business': forms.TextInput(attrs={'placeholder': '选填', 'maxlength': 500, 'class': 'form-control'}),
            'copy_text': forms.Textarea(attrs={'rows': 5, 'placeholder': '选填', 'class': 'form-control'}),
        }


def _delete_video_output_cascade(video_output: 'VideoOutput'):
    """删除产出条目，并清理关联图片在磁盘上的文件。"""
    for im in list(video_output.images.all()):
        if im.file:
            im.file.delete(save=False)
    VideoOutputImage.objects.filter(video_output=video_output).delete()
    if video_output.return_video:
        video_output.return_video.delete(save=False)
    video_output.delete()


def delete_document_file(document):
    """删除文档对应的物理文件（仅删除文件，不改动其它逻辑）。"""
    if document.file:
        document.file.delete(save=False)


def _parse_staff_access_user_ids(post_data):
    """从 POST 解析普通用户的分发权限 ID 列表。"""
    ids = []
    seen = set()
    for raw in post_data.getlist('staff_access_user_ids'):
        try:
            uid = int(raw)
        except (ValueError, TypeError):
            continue
        if uid in seen:
            continue
        if User.objects.filter(pk=uid, is_superuser=False).exists():
            ids.append(uid)
            seen.add(uid)
    return ids


def _attach_client_kb_documents(client_list):
    """为每个客户附加企业/业务知识库文档（用于客户管理列表展示）。"""
    client_ids = [c.id for c in client_list]
    if not client_ids:
        return
    client_id_set = set(client_ids)
    docs = Document.objects.filter(
        Q(client_id__in=client_ids) | Q(category_id__in=client_ids)
    ).order_by('-uploaded_at')
    enterprise_by_client = {}
    business_by_client = {cid: [] for cid in client_ids}
    for doc in docs:
        cid = doc.client_id or doc.category_id
        if cid not in client_id_set:
            continue
        if doc.document_category == 'enterprise':
            if cid not in enterprise_by_client:
                enterprise_by_client[cid] = doc
        else:
            business_by_client[cid].append(doc)
    for client in client_list:
        client.kb_enterprise_doc = enterprise_by_client.get(client.id)
        client.kb_business_docs = business_by_client.get(client.id, [])


# 客户管理表单
class ClientForm(forms.ModelForm):
    class Meta:
        model = KnowledgeCategory
        fields = ('name',)
        widgets = {
            'name': forms.TextInput(attrs={'class': 'form-control'}),
        }

# 客户管理（/client-management/）列表页
@superuser_required
def client_management(request):
    add_client_form = ClientForm()
    edit_client_form = ClientForm()
    edit_client_obj = None
    edit_staff_access_ids = set()
    open_add_modal = False
    open_edit_modal = False

    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'add':
            add_client_form = ClientForm(request.POST)
            if add_client_form.is_valid():
                client = add_client_form.save(commit=False)
                client.created_by = request.user
                client.save()
                messages.success(request, '客户添加成功')
                return redirect('client_management')
            for field, errors in add_client_form.errors.items():
                for error in errors:
                    messages.error(request, f'{field}: {error}')
            open_add_modal = True

        elif action == 'edit':
            client_id = request.POST.get('client_id')
            edit_staff_access_ids = set(_parse_staff_access_user_ids(request.POST))
            try:
                edit_client_obj = KnowledgeCategory.objects.get(id=int(client_id))
                edit_client_form = ClientForm(request.POST, instance=edit_client_obj)
                if edit_client_form.is_valid():
                    client = edit_client_form.save()
                    client.staff_access_users.set(_parse_staff_access_user_ids(request.POST))
                    messages.success(request, '客户更新成功')
                    return redirect('client_management')
                for field, errors in edit_client_form.errors.items():
                    for error in errors:
                        messages.error(request, f'{field}: {error}')
                open_edit_modal = True
            except (ValueError, TypeError, KnowledgeCategory.DoesNotExist):
                messages.error(request, '客户不存在')

        elif action == 'delete':
            client_id = request.POST.get('client_id')
            try:
                client = KnowledgeCategory.objects.get(id=int(client_id))
                client_documents = Document.objects.filter(Q(category=client) | Q(client=client)).distinct()
                for document in client_documents:
                    delete_document_file(document)
                    document.delete()
                client.delete()
                messages.success(request, '客户删除成功')
                return redirect('client_management')
            except (ValueError, TypeError, KnowledgeCategory.DoesNotExist):
                messages.error(request, '客户不存在')

    clients = KnowledgeCategory.objects.prefetch_related('staff_access_users').order_by('-created_at')
    page_obj = _paginate_list(request, clients)
    staff_user_options = User.objects.filter(is_superuser=False).order_by('username')
    for c in page_obj.object_list:
        c.access_user_id_set = {u.pk for u in c.staff_access_users.all()}
    _attach_client_kb_documents(page_obj.object_list)
    return render(
        request,
        'core/client_management.html',
        {
            'clients': page_obj,
            'page_obj': page_obj,
            'pagination_qs': _pagination_qs(request),
            'add_client_form': add_client_form,
            'edit_client_form': edit_client_form,
            'edit_client_obj': edit_client_obj,
            'edit_staff_access_ids': edit_staff_access_ids,
            'open_add_modal': open_add_modal,
            'open_edit_modal': open_edit_modal,
            'staff_user_options': staff_user_options,
        },
    )

# 添加客户视图
@superuser_required
def add_client(request):
    if request.method == 'POST':
        form = ClientForm(request.POST)
        if form.is_valid():
            client = form.save(commit=False)
            client.created_by = request.user
            client.save()
            messages.success(request, '客户添加成功')
            return redirect('client_management')
    else:
        form = ClientForm()
    return render(request, 'core/add_client.html', {'form': form})


# 编辑客户视图
@superuser_required
def edit_client(request, client_id):
    try:
        client = KnowledgeCategory.objects.get(id=client_id)
    except KnowledgeCategory.DoesNotExist:
        messages.error(request, '客户不存在')
        return redirect('client_management')

    if request.method == 'POST':
        form = ClientForm(request.POST, instance=client)
        if form.is_valid():
            form.save()
            messages.success(request, '客户更新成功')
            return redirect('client_management')
    else:
        form = ClientForm(instance=client)
    return render(request, 'core/edit_client.html', {'form': form, 'client': client})


# 删除客户视图
@superuser_required
def delete_client(request, client_id):
    try:
        client = KnowledgeCategory.objects.get(id=client_id)
        client_documents = Document.objects.filter(
            Q(category=client) | Q(client=client)
        ).distinct()

        for document in client_documents:
            delete_document_file(document)
            document.delete()

        client.delete()
        messages.success(request, '客户删除成功')
    except KnowledgeCategory.DoesNotExist:
        messages.error(request, '客户不存在')
    return redirect('client_management')


# 权限控制视图
@superuser_required
def permission_control(request):
    categories = KnowledgeCategory.objects.all()
    return render(request, 'core/permission_control.html', {'categories': categories})


@superuser_required
def video_output(request):
    search_query = request.GET.get('search', '').strip()
    add_form = VideoOutputForm()
    edit_form = VideoOutputForm(prefix='edit')
    open_add_modal = False
    open_edit_modal = False
    edit_vo = None

    if request.method == 'POST':
        action = request.POST.get('action', '')
        if action == 'add':
            add_form = VideoOutputForm(request.POST)
            image_files = [f for f in request.FILES.getlist('images') if f]
            if len(image_files) > 9:
                messages.error(request, '图片最多只能上传9张')
                open_add_modal = True
            elif add_form.is_valid():
                vo = add_form.save(commit=False)
                vo.created_by = request.user
                vo.save()
                for i, f in enumerate(image_files[:9]):
                    VideoOutputImage.objects.create(video_output=vo, file=f, order=i)
                messages.success(request, '产出条目已添加')
                return redirect('video_output')
            else:
                open_add_modal = True
        elif action == 'update':
            vo_id = request.POST.get('video_output_id')
            try:
                edit_vo = VideoOutput.objects.prefetch_related('images').get(pk=int(vo_id))
            except (ValueError, TypeError, VideoOutput.DoesNotExist):
                messages.error(request, '记录不存在')
            else:
                edit_form = VideoOutputForm(
                    request.POST, request.FILES, instance=edit_vo, prefix='edit'
                )
                image_files = [f for f in request.FILES.getlist('edit_images') if f]
                if len(image_files) > 9:
                    messages.error(request, '图片最多只能上传9张')
                    open_edit_modal = True
                elif edit_form.is_valid():
                    edit_form.save()
                    if image_files:
                        for im in list(edit_vo.images.all()):
                            if im.file:
                                im.file.delete(save=False)
                            im.delete()
                        for i, f in enumerate(image_files[:9]):
                            VideoOutputImage.objects.create(
                                video_output=edit_vo, file=f, order=i
                            )
                    messages.success(request, '产出条目已更新')
                    return redirect('video_output')
                else:
                    open_edit_modal = True
        elif action == 'delete':
            vo_id = request.POST.get('video_output_id')
            try:
                vo = VideoOutput.objects.get(pk=int(vo_id))
            except (ValueError, TypeError, VideoOutput.DoesNotExist):
                messages.error(request, '记录不存在')
            else:
                _delete_video_output_cascade(vo)
                messages.success(request, '产出条目已删除')
            return redirect('video_output')

    if request.method == 'GET':
        eid = request.GET.get('edit')
        if eid:
            try:
                edit_vo = VideoOutput.objects.prefetch_related('images').get(pk=int(eid))
                edit_form = VideoOutputForm(instance=edit_vo, prefix='edit')
                open_edit_modal = True
            except (ValueError, TypeError, VideoOutput.DoesNotExist):
                messages.error(request, '记录不存在或参数无效')

    items = (
        VideoOutput.objects.select_related('client', 'created_by')
        .prefetch_related('images')
        .order_by('-created_at')
    )
    if search_query:
        items = items.filter(
            Q(client__name__icontains=search_query)
            | Q(subject__icontains=search_query)
            | Q(business__icontains=search_query)
            | Q(copy_text__icontains=search_query)
        )
    page_obj = _paginate_list(request, items)
    return render(
        request,
        'core/video_output.html',
        {
            'search_query': search_query,
            'items': page_obj,
            'page_obj': page_obj,
            'pagination_qs': _pagination_qs(request),
            'add_form': add_form,
            'edit_form': edit_form,
            'open_add_modal': open_add_modal,
            'open_edit_modal': open_edit_modal,
            'edit_vo': edit_vo,
        },
    )


@superuser_required
def generate_video_output(request, video_output_id):
    if request.method != 'POST':
        return redirect('video_output')
    try:
        vo = VideoOutput.objects.select_related('client').prefetch_related('images').get(pk=video_output_id)
    except VideoOutput.DoesNotExist:
        messages.error(request, '记录不存在')
        return redirect('video_output')
    from .coze_api import CozeAPI

    coze_api = CozeAPI()
    if not coze_api.api_key:
        messages.error(request, 'Coze API 密钥未配置')
        return redirect('video_output')

    img_urls = [
        request.build_absolute_uri(im.file.url)
        for im in vo.images.all().order_by('order', 'id')
    ]
    can_kao_tu = json.dumps(img_urls, ensure_ascii=False)
    wid = getattr(settings, 'COZE_VIDEO_WORKFLOW_ID', None) or '7631517162754752527'#'7631446109563289635'
    time_val = int(getattr(settings, 'COZE_VIDEO_TIME_DEFAULT', 5))
    api_mi = getattr(settings, 'COZE_VIDEO_API_TOKEN_MI', 'd7ad5e78-83fb-4646-be65-e2cf436f0865')
    api_su = getattr(settings, 'COZE_VIDEO_API_TOKEN_SU', '81430780-6ae3-49ef-a926-feebb33ef2d8')

    workflow_result = coze_api.run_video_generation_workflow(
        wid,
        name=vo.client.name if vo.client else '',
        title=vo.subject,
        yewu=vo.business or '',
        can_kao_tu=can_kao_tu,
        text=vo.copy_text or '',
        time_value=time_val,
        api_token_mi=api_mi,
        api_token_su=api_su,
    )
    if not workflow_result.get('ok'):
        messages.error(request, workflow_result.get('error', '生成视频失败'))
        return redirect('video_output')

    file_url = (workflow_result.get('file_url') or '').strip()
    if not file_url:
        messages.error(request, '工作流未返回有效链接')
        return redirect('video_output')

    vo.return_video_url = file_url[:2000]
    vo.save(update_fields=['return_video_url'])
    messages.success(request, '已保存工作流结果链接（见「返回视频」列）。')
    return redirect('video_output')


_IMAGE_DRAW_GPT_MODEL_SIZES = {
    'gpt-image-2-1k': ('1024x1024', '1536x1024', '1024x1536'),
    'gpt-image-2-2k': ('2048x2048', '2048x1152'),
    'gpt-image-2-4k': ('3840x2160', '2160x3840'),
}
_IMAGE_DRAW_GEMINI_MODELS = frozenset(
    {'gemini-3-pro-image-preview', 'gemini-3.1-flash-image-preview'}
)
_IMAGE_DRAW_GEMINI_ASPECT = frozenset(
    {'1:1', '2:3', '3:2', '3:4', '4:3', '4:5', '5:4', '9:16', '16:9', '21:9'}
)
_IMAGE_DRAW_GEMINI_IMAGE_SIZE = frozenset({'1K', '2K', '4K'})


@superuser_required
def image_draw(request):
    return render(request, 'core/image_draw.html')


@superuser_required
@require_POST
def image_draw_generate(request):
    from .image_draw_api import ImageDrawError, generate_gemini_image, generate_openai_image

    try:
        body = json.loads(request.body.decode('utf-8'))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return JsonResponse({'ok': False, 'error': '无效的请求体'}, status=400)

    provider = (body.get('provider') or '').strip().lower()
    prompt = (body.get('prompt') or '').strip()
    if not prompt:
        return JsonResponse({'ok': False, 'error': '请填写画面描述'}, status=400)
    if len(prompt) > 12000:
        return JsonResponse({'ok': False, 'error': '描述过长（最多 12000 字符）'}, status=400)

    try:
        if provider == 'gpt':
            model = (body.get('model') or '').strip()
            size = (body.get('size') or '').strip()
            allowed = _IMAGE_DRAW_GPT_MODEL_SIZES.get(model)
            if not allowed or size not in allowed:
                return JsonResponse({'ok': False, 'error': '模型与尺寸不匹配'}, status=400)
            result = generate_openai_image(prompt=prompt, model=model, size=size)
            return JsonResponse(
                {
                    'ok': True,
                    'b64_json': result['b64_json'],
                    'mime_type': 'image/png',
                    'revised_prompt': result.get('revised_prompt'),
                    'meta': result.get('meta'),
                }
            )
        if provider == 'gemini':
            model = (body.get('model') or '').strip()
            aspect = (body.get('aspect_ratio') or '').strip()
            image_size = (body.get('image_size') or '').strip()
            if model not in _IMAGE_DRAW_GEMINI_MODELS:
                return JsonResponse({'ok': False, 'error': '不支持的 Gemini 模型'}, status=400)
            if aspect not in _IMAGE_DRAW_GEMINI_ASPECT:
                return JsonResponse({'ok': False, 'error': '不支持的宽高比'}, status=400)
            if image_size not in _IMAGE_DRAW_GEMINI_IMAGE_SIZE:
                return JsonResponse({'ok': False, 'error': '不支持的分辨率档位'}, status=400)
            ref_b64 = body.get('reference_b64')
            ref_mime = body.get('reference_mime')
            if ref_b64 is not None:
                ref_b64 = str(ref_b64).strip()
                if not ref_b64:
                    ref_b64 = None
            if ref_mime is not None:
                ref_mime = str(ref_mime).strip() or None
            result = generate_gemini_image(
                prompt=prompt,
                model=model,
                aspect_ratio=aspect,
                image_size=image_size,
                reference_b64=ref_b64,
                reference_mime=ref_mime,
            )
            mime = result.get('mime_type') or 'image/png'
            return JsonResponse(
                {
                    'ok': True,
                    'b64_json': result['b64_json'],
                    'mime_type': mime,
                }
            )
        return JsonResponse({'ok': False, 'error': '未知的绘图通道'}, status=400)
    except ImageDrawError as exc:
        code = exc.status_code if exc.status_code and exc.status_code >= 400 else 502
        return JsonResponse({'ok': False, 'error': str(exc)}, status=code)


@login_required
def customer_questions_legacy_redirect(request, client_id):
    """旧链接 /customer-questions/client/<id>/ 重定向到统一列表并带上 client_id。"""
    q = request.GET.copy()
    q['client_id'] = str(client_id)
    q.pop('kb_type', None)
    qs = q.urlencode()
    return redirect(f'{reverse("customer_questions_management")}?{qs}')


@login_required
def customer_questions_management(request):
    filter_client_id = _parse_filter_client_id(request.GET.get('client_id'))
    filter_client = (
        KnowledgeCategory.objects.filter(pk=filter_client_id).first() if filter_client_id else None
    )
    if filter_client_id and filter_client is None:
        messages.error(request, '所选客户不存在')
        return redirect('customer_questions_management')

    if (
        not request.user.is_superuser
        and filter_client_id
        and filter_client is not None
        and not user_has_staff_client_access(request.user, filter_client)
    ):
        messages.error(
            request,
            '您未被授予访问该客户的权限；请在上方选择已有权限的客户，或联系管理员在「客户管理」「用户管理」中为您授权。',
        )
        return redirect('customer_questions_management')

    search_query = request.GET.get('search', '').strip()
    questions = CustomerQuestion.objects.select_related(
        'client', 'uploaded_by', 'business_kb_document', 'assigned_to', 'publish_platform'
    )
    if not request.user.is_superuser:
        questions = questions.filter(assigned_to=request.user)
        if not filter_client_id:
            questions = questions.none()
    elif not filter_client_id:
        questions = questions.none()

    staff_work_date_filter = ''
    staff_work_date_label = ''
    staff_work_date_clear_qs = ''
    staff_work_date_nav_options = []

    raw_wd = request.GET.get('work_date', '').strip()
    wd_ok = None
    if raw_wd:
        try:
            wd_ok = date.fromisoformat(raw_wd)
        except ValueError:
            messages.warning(request, '「筛选工作时间」的日期无效，已忽略该筛选条件')
            wd_ok = None

    if filter_client_id:
        questions = questions.filter(client_id=filter_client_id)
        date_scope = CustomerQuestion.objects.filter(client_id=filter_client_id)
        if not request.user.is_superuser:
            date_scope = date_scope.filter(assigned_to=request.user)
        wd_vals = date_scope.exclude(work_date=None).values_list('work_date', flat=True)
        uniq_dates = sorted({d for d in wd_vals if d is not None}, reverse=True)
        staff_work_date_nav_options = [
            {
                'label': f'{d.year}年{d.month}月{d.day}日',
                'qs': _cq_merge_get(request, {'work_date': d.isoformat()}),
            }
            for d in uniq_dates
        ]
        staff_work_date_clear_qs = _cq_merge_get(request, {'work_date': None})

    if wd_ok:
        questions = questions.filter(work_date=wd_ok)
        staff_work_date_filter = wd_ok.isoformat()
        staff_work_date_label = f'{wd_ok.year}年{wd_ok.month}月{wd_ok.day}日'

    if search_query:
        questions = questions.filter(
            Q(client__name__icontains=search_query)
            | Q(business_product__icontains=search_query)
            | Q(question_text__icontains=search_query)
            | Q(scope_dimension__icontains=search_query)
            | Q(scene_customer_type__icontains=search_query)
            | Q(customer_pain_focus__icontains=search_query)
            | Q(customer_search_direction__icontains=search_query)
            | Q(corpus_optimization_goal__icontains=search_query)
            | Q(content_emphasis__icontains=search_query)
            | Q(corpus_writing_dimension__icontains=search_query)
            | Q(llm_prompt__icontains=search_query)
            | Q(business_kb_document__title__icontains=search_query)
            | Q(staff_return_link__icontains=search_query)
            | Q(staff_return_link_for_admin__icontains=search_query)
            | Q(publish_platform__name__icontains=search_query)
        )

    open_upload_modal = (
        request.user.is_superuser and request.GET.get('open_upload') == '1'
    )
    upload_form = _customer_question_form_scoped(filter_client)

    if request.method == 'POST':
        action = request.POST.get('action', 'add')
        if not request.user.is_superuser:
            if action == 'save_staff_returns':
                return _save_staff_customer_returns(request)
            if action == 'staff_submit_returns_to_admin':
                return _staff_submit_returns_to_admin(request)
            if action == 'staff_unlock_returns_edit':
                return _staff_unlock_returns_edit(request)
            wants_ajax = (
                request.POST.get('cq_ajax') == '1'
                or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
            )
            messages.warning(request, '仅限管理员修改内容派发数据。')
            if wants_ajax:
                return JsonResponse(
                    {'ok': False, 'error': '仅限管理员修改内容派发数据。'},
                    status=403,
                )
            return _redirect_customer_questions_list(request)
        if action == 'add':
            upload_form = CustomerQuestionForm(request.POST)
            pcid = _parse_filter_client_id(upload_form.data.get('client'))
            if pcid:
                upload_form.fields['client'].widget = forms.HiddenInput()
                _cq_wire_business_document_field(upload_form, pcid)
            else:
                _cq_wire_business_document_field(upload_form, None)
            if upload_form.is_valid():
                question = upload_form.save(commit=False)
                question.uploaded_by = request.user
                question.save()
                if request.POST.get('from_modal'):
                    messages.success(request, '问法示例上传成功')
                return _redirect_customer_questions_list(request, question.client_id)
            for field, errors in upload_form.errors.items():
                for error in errors:
                    messages.error(request, f'{field}: {error}')
            open_upload_modal = True
        elif action == 'create_blank_row':
            wants_ajax = (
                request.POST.get('cq_ajax') == '1'
                or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
            )
            try:
                cid = int(request.POST.get('client_id', ''))
            except (ValueError, TypeError):
                cid = None
            if cid is None:
                if wants_ajax:
                    return JsonResponse({'ok': False, 'error': '无效的客户'}, status=400)
                messages.error(request, '无效的客户')
                return _redirect_customer_questions_list(request)
            if filter_client_id is None or cid != filter_client_id:
                if wants_ajax:
                    return JsonResponse({'ok': False, 'error': '客户与当前所选不一致'}, status=400)
                messages.error(request, '客户与当前所选不一致')
                return _redirect_customer_questions_list(request)
            if not KnowledgeCategory.objects.filter(pk=cid).exists():
                if wants_ajax:
                    return JsonResponse({'ok': False, 'error': '客户不存在'}, status=400)
                messages.error(request, '客户不存在')
                return _redirect_customer_questions_list(request)
            CustomerQuestion.objects.create(
                client_id=cid,
                uploaded_by=request.user,
            )
            n = CustomerQuestion.objects.filter(client_id=cid).count()
            page = max(1, (n - 1) // CQ_LIST_PER_PAGE + 1)
            qparams = request.GET.copy()
            qparams['client_id'] = str(cid)
            qparams['page'] = str(page)
            qs = qparams.urlencode()
            redirect_url = f'{reverse("customer_questions_management")}?{qs}'
            if wants_ajax:
                return JsonResponse({'ok': True, 'redirect': redirect_url})
            return redirect(redirect_url)
        elif action == 'save_row':
            wants_ajax = (
                request.POST.get('cq_ajax') == '1'
                or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
            )
            question_id = request.POST.get('question_id')
            try:
                q = CustomerQuestion.objects.select_related('client').get(id=int(question_id))
            except (ValueError, TypeError, CustomerQuestion.DoesNotExist):
                if wants_ajax:
                    return JsonResponse({'ok': False, 'error': '问法示例不存在'}, status=404)
                messages.error(request, '问法示例不存在')
                return _redirect_customer_questions_list(request)
            try:
                posted_cid = int(request.POST.get('client', ''))
            except (ValueError, TypeError):
                posted_cid = None
            if posted_cid != q.client_id:
                if wants_ajax:
                    return JsonResponse({'ok': False, 'error': '客户不匹配'}, status=400)
                messages.error(request, '客户不匹配')
                return _redirect_customer_questions_list(request)
            if q.admin_dispatch_locked:
                msg = '该行已派发锁定，请先点击「修改工作内容」后再编辑'
                if wants_ajax:
                    return JsonResponse({'ok': False, 'error': msg}, status=403)
                messages.error(request, msg)
                return _redirect_customer_questions_list(request, q.client_id)
            form = CustomerQuestionForm(request.POST, instance=q)
            form.fields['client'].widget = forms.HiddenInput()
            _cq_wire_business_document_field(form, q.client_id)
            if form.is_valid():
                obj = form.save(commit=False)
                obj.client_id = q.client_id
                # 工作日期仅在尚未设定时可写入；选定后为该条目固定数据，不因后续保存被清空或改写
                # 一律读 POST（若键缺失则视为空），避免个别客户端未带上 work_date 键导致永不写入
                if q.work_date is None:
                    raw_wd = (request.POST.get('work_date') or '').strip()
                    if not raw_wd:
                        obj.work_date = None
                    else:
                        try:
                            obj.work_date = date.fromisoformat(raw_wd)
                        except ValueError:
                            if wants_ajax:
                                return JsonResponse(
                                    {'ok': False, 'error': '工作时间日期格式无效'},
                                    status=400,
                                )
                            messages.error(request, '工作时间日期格式无效')
                            return _redirect_customer_questions_list(request, q.client_id)
                obj.save()
                if wants_ajax:
                    wd_out = obj.work_date.isoformat() if obj.work_date else ''
                    return JsonResponse({'ok': True, 'work_date': wd_out})
                return _redirect_customer_questions_list(request, q.client_id)
            if wants_ajax:
                return JsonResponse(
                    {'ok': False, 'errors': json.loads(form.errors.as_json())},
                    status=400,
                )
            for field, errors in form.errors.items():
                for error in errors:
                    messages.error(request, f'{field}: {error}')
            return _redirect_customer_questions_list(request, q.client_id)
        elif action == 'delete':
            question_id = request.POST.get('question_id')
            try:
                question = CustomerQuestion.objects.get(id=int(question_id))
                cid = question.client_id
                question.delete()
                messages.success(request, '问法示例删除成功')
                return _redirect_customer_questions_list(request, cid)
            except (ValueError, TypeError, CustomerQuestion.DoesNotExist):
                messages.error(request, '问法示例不存在')
            return _redirect_customer_questions_list(request)
        elif action == 'unlock_admin_dispatch_row':
            question_id = request.POST.get('question_id')
            try:
                q = CustomerQuestion.objects.get(id=int(question_id))
            except (ValueError, TypeError, CustomerQuestion.DoesNotExist):
                messages.error(request, '问法示例不存在')
                return _redirect_customer_questions_list(request)
            cid = q.client_id
            if not q.admin_dispatch_locked:
                messages.info(request, '当前条目未锁定，可直接编辑')
            else:
                q.admin_dispatch_locked = False
                q.save(update_fields=['admin_dispatch_locked'])
                messages.success(
                    request,
                    '已允许修改本条工作内容；修改完成后请再次点击「派发给员工」以同步给所选员工。',
                )
            return _redirect_customer_questions_list(request, cid)
        elif action == 'delete_copy':
            question_id = request.POST.get('question_id')
            try:
                question = CustomerQuestion.objects.get(id=int(question_id))
                cid = question.client_id
                if question.copy_docx:
                    question.copy_docx.delete(save=False)
                    question.copy_docx = None
                    question.copy_name = None
                    question.save(update_fields=['copy_docx', 'copy_name'])
                    messages.success(request, '文案已删除')
                else:
                    messages.info(request, '当前没有可删除的文案')
                return _redirect_customer_questions_list(request, cid)
            except (ValueError, TypeError, CustomerQuestion.DoesNotExist):
                messages.error(request, '问法示例不存在')
            return _redirect_customer_questions_list(request)
        elif action == 'save_publish_asset':
            return _save_publish_asset(request)
        elif action == 'save_publish_platform':
            wants_ajax = (
                request.POST.get('cq_ajax') == '1'
                or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
            )
            question_id = request.POST.get('question_id')
            try:
                q = CustomerQuestion.objects.select_related('publish_platform').get(
                    id=int(question_id)
                )
            except (ValueError, TypeError, CustomerQuestion.DoesNotExist):
                if wants_ajax:
                    return JsonResponse({'ok': False, 'error': '问法示例不存在'}, status=404)
                messages.error(request, '问法示例不存在')
                return _redirect_customer_questions_list(request)
            if q.admin_dispatch_locked:
                msg = '该行已派发锁定，请先点击「修改工作内容」后再编辑'
                if wants_ajax:
                    return JsonResponse({'ok': False, 'error': msg}, status=403)
                messages.error(request, msg)
                return _redirect_customer_questions_list(request, q.client_id)
            raw_pid = (request.POST.get('publish_platform_id') or '').strip()
            if raw_pid == '':
                q.publish_platform_id = None
                q.save(update_fields=['publish_platform_id'])
            else:
                try:
                    pid = int(raw_pid)
                except (ValueError, TypeError):
                    if wants_ajax:
                        return JsonResponse({'ok': False, 'error': '无效的平台'}, status=400)
                    messages.error(request, '无效的平台')
                    return _redirect_customer_questions_list(request, q.client_id)
                if not PublishPlatform.objects.filter(pk=pid).exists():
                    if wants_ajax:
                        return JsonResponse({'ok': False, 'error': '所选平台不存在'}, status=400)
                    messages.error(request, '所选平台不存在')
                    return _redirect_customer_questions_list(request, q.client_id)
                q.publish_platform_id = pid
                q.save(update_fields=['publish_platform_id'])
            label = q.publish_platform.name if q.publish_platform_id else ''
            if wants_ajax:
                return JsonResponse({'ok': True, 'label': label})
            messages.success(request, '已更新发布平台')
            return _redirect_customer_questions_list(request, q.client_id)
        elif action == 'add_publish_platform':
            wants_ajax = (
                request.POST.get('cq_ajax') == '1'
                or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
            )
            name = (request.POST.get('name') or '').strip()
            if not name:
                err = '名称不能为空'
                if wants_ajax:
                    return JsonResponse({'ok': False, 'error': err}, status=400)
                messages.error(request, err)
                return _redirect_customer_questions_list(request)
            if PublishPlatform.objects.filter(name=name).exists():
                err = '该平台名称已存在'
                if wants_ajax:
                    return JsonResponse({'ok': False, 'error': err}, status=400)
                messages.error(request, err)
                return _redirect_customer_questions_list(request)
            p = PublishPlatform.objects.create(name=name)
            if wants_ajax:
                return JsonResponse({'ok': True, 'platform': {'id': p.pk, 'name': p.name}})
            messages.success(request, '已添加发布平台')
            return _redirect_customer_questions_list(request)
        elif action == 'edit_publish_platform':
            wants_ajax = (
                request.POST.get('cq_ajax') == '1'
                or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
            )
            try:
                pid = int(request.POST.get('platform_id', ''))
            except (ValueError, TypeError):
                if wants_ajax:
                    return JsonResponse({'ok': False, 'error': '无效的平台'}, status=400)
                messages.error(request, '无效的平台')
                return _redirect_customer_questions_list(request)
            name = (request.POST.get('name') or '').strip()
            if not name:
                err = '名称不能为空'
                if wants_ajax:
                    return JsonResponse({'ok': False, 'error': err}, status=400)
                messages.error(request, err)
                return _redirect_customer_questions_list(request)
            try:
                p = PublishPlatform.objects.get(pk=pid)
            except PublishPlatform.DoesNotExist:
                if wants_ajax:
                    return JsonResponse({'ok': False, 'error': '平台不存在'}, status=404)
                messages.error(request, '平台不存在')
                return _redirect_customer_questions_list(request)
            if PublishPlatform.objects.filter(name=name).exclude(pk=pid).exists():
                err = '该平台名称已存在'
                if wants_ajax:
                    return JsonResponse({'ok': False, 'error': err}, status=400)
                messages.error(request, err)
                return _redirect_customer_questions_list(request)
            p.name = name
            p.save(update_fields=['name'])
            if wants_ajax:
                return JsonResponse({'ok': True, 'platform': {'id': p.pk, 'name': p.name}})
            messages.success(request, '已更新发布平台')
            return _redirect_customer_questions_list(request)
        elif action == 'delete_publish_platform':
            wants_ajax = (
                request.POST.get('cq_ajax') == '1'
                or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
            )
            try:
                pid = int(request.POST.get('platform_id', ''))
            except (ValueError, TypeError):
                if wants_ajax:
                    return JsonResponse({'ok': False, 'error': '无效的平台'}, status=400)
                messages.error(request, '无效的平台')
                return _redirect_customer_questions_list(request)
            deleted, _ = PublishPlatform.objects.filter(pk=pid).delete()
            if wants_ajax:
                return JsonResponse({'ok': True, 'deleted': deleted})
            messages.success(request, '已删除发布平台')
            return _redirect_customer_questions_list(request)
        elif action == 'assign_employee':
            assign_ajax = (
                request.POST.get('cq_ajax') == '1'
                or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
            )
            question_id = request.POST.get('question_id')
            assign_user_id = request.POST.get('assign_user_id')
            try:
                q = CustomerQuestion.objects.get(id=int(question_id))
            except (ValueError, TypeError, CustomerQuestion.DoesNotExist):
                if assign_ajax:
                    return JsonResponse({'ok': False, 'error': '问法示例不存在'}, status=404)
                messages.error(request, '问法示例不存在')
                return _redirect_customer_questions_list(request)
            if q.admin_dispatch_locked:
                err = '该行已派发锁定，请先点击「修改工作内容」后再重新派发'
                if assign_ajax:
                    return JsonResponse({'ok': False, 'error': err}, status=400)
                messages.error(request, err)
                return _redirect_customer_questions_list(request, q.client_id)
            try:
                uid = int(assign_user_id)
            except (ValueError, TypeError):
                if assign_ajax:
                    return JsonResponse({'ok': False, 'error': '请选择要派发的员工'}, status=400)
                messages.error(request, '请选择要派发的员工')
                return _redirect_customer_questions_list(request, q.client_id)
            try:
                assignee = User.objects.get(pk=uid, is_superuser=False)
            except User.DoesNotExist:
                if assign_ajax:
                    return JsonResponse({'ok': False, 'error': '无效的员工账号'}, status=400)
                messages.error(request, '无效的员工账号')
                return _redirect_customer_questions_list(request, q.client_id)
            if not q.client.staff_access_users.filter(pk=assignee.pk).exists():
                err = (
                    '该员工尚未获得此客户的分发权限。请先在「客户管理」本客户的「分发权限」中勾选该员工，'
                    '或在「用户管理」该员工的「权限分发」中勾选本客户，然后再派发。'
                )
                if assign_ajax:
                    return JsonResponse(
                        {'ok': False, 'error': err, 'needs_staff_access': True},
                        status=400,
                    )
                messages.error(request, err)
                return _redirect_customer_questions_list(request, q.client_id)
            update_fields = ['assigned_to', 'assigned_at', 'admin_dispatch_locked']
            # 与 save_row 一致：工作时间仅存于本条 CustomerQuestion；派发时可附带写入，
            # 员工在「内容发布」只读列与管理员此处为同一字段。
            if q.work_date is None:
                raw_wd = (request.POST.get('work_date') or '').strip()
                if raw_wd:
                    try:
                        q.work_date = date.fromisoformat(raw_wd)
                        update_fields.append('work_date')
                    except ValueError:
                        if assign_ajax:
                            return JsonResponse(
                                {'ok': False, 'error': '工作时间日期格式无效'},
                                status=400,
                            )
                        messages.error(request, '工作时间日期格式无效')
                        return _redirect_customer_questions_list(request, q.client_id)
            q.assigned_to = assignee
            q.assigned_at = timezone.now()
            q.admin_dispatch_locked = True
            q.save(update_fields=update_fields)
            if assign_ajax:
                wd_out = q.work_date.isoformat() if q.work_date else ''
                return JsonResponse(
                    {
                        'ok': True,
                        'assigned_username': assignee.username,
                        'work_date': wd_out,
                    },
                )
            messages.success(request, f'已派发给「{assignee.username}」')
            return _redirect_customer_questions_list(request, q.client_id)

    questions = questions.order_by(F('work_date').desc(nulls_last=True), '-id')
    page_obj = _paginate_list(request, questions, per_page=CQ_LIST_PER_PAGE)
    page_rows = list(page_obj.object_list)
    by_c = {}
    for row in page_rows:
        by_c.setdefault(row.client_id, []).append(row)
    biz_docs_for_template = {
        cid: _cq_business_kb_documents_for_ui(cid, rows) for cid, rows in by_c.items()
    }
    question_rows = [{'question': q, 'biz_docs': biz_docs_for_template[q.client_id]} for q in page_rows]

    return render(
        request,
        'core/customer_questions_management.html',
        {
            'question_rows': question_rows,
            'questions': page_obj,
            'page_obj': page_obj,
            'pagination_qs': _pagination_qs(request),
            'search_query': search_query,
            'upload_form': upload_form,
            'open_upload_modal': open_upload_modal,
            'filter_client': filter_client,
            'filter_client_id': filter_client_id,
            'cq_sheet_readonly': not request.user.is_superuser,
            'staff_work_date_filter': staff_work_date_filter,
            'staff_work_date_label': staff_work_date_label,
            'staff_work_date_nav_options': staff_work_date_nav_options,
            'staff_work_date_clear_qs': staff_work_date_clear_qs,
            'dispatch_user_options': (
                User.objects.filter(is_superuser=False)
                .order_by('username')
                if request.user.is_superuser
                else []
            ),
            'publish_platform_options': (
                list(PublishPlatform.objects.order_by('sort_order', 'id'))
                if request.user.is_superuser
                else []
            ),
            'cq_staff_pending_client_names': (
                _cq_staff_pending_publish_client_names(request.user)
                if not request.user.is_superuser
                else []
            ),
        },
    )


CQ_SESSION_TASK_REMINDER_ACK = 'cq_task_reminder_ack_client_ids'


@login_required
def staff_task_reminder(request):
    """普通用户：待处理客户列表；进入本页视为已查看当前快照（清除侧栏数字角标）。"""
    if request.user.is_superuser:
        messages.warning(request, '仅限普通用户使用任务提醒。')
        return redirect('index')

    rows = _cq_staff_pending_publish_client_rows(request.user)
    request.session[CQ_SESSION_TASK_REMINDER_ACK] = [r['client'].pk for r in rows]
    request.session.modified = True

    return render(
        request,
        'core/staff_task_reminder.html',
        {'cq_task_reminder_rows': rows},
    )


@login_required
def generate_question_copy(request, question_id):
    if request.method != 'POST':
        return redirect('customer_questions_management')

    if not request.user.is_superuser:
        messages.warning(request, '仅限管理员执行 coze 生文。')
        try:
            q = CustomerQuestion.objects.only('client_id').get(pk=question_id)
        except CustomerQuestion.DoesNotExist:
            return redirect('customer_questions_management')
        return _redirect_customer_questions_list(request, q.client_id)

    try:
        question = CustomerQuestion.objects.select_related('client').get(id=question_id)
    except CustomerQuestion.DoesNotExist:
        messages.error(request, '问法示例不存在')
        return redirect('customer_questions_management')

    if question.admin_dispatch_locked:
        messages.error(request, '该行已派发锁定，请先点击「修改工作内容」后再执行生文')
        return _redirect_customer_questions_list(request, question.client_id)

    if not question.client_id:
        messages.error(request, '问法示例未绑定客户，无法执行coze生文')
        return redirect('customer_questions_management')
    back = question.client_id
    client_name = (question.client.name or '').strip() if question.client else ''
    if not client_name:
        messages.error(request, '问法示例未绑定客户，无法执行coze生文')
        return _redirect_customer_questions_list(request, back)

    from .coze_api import CozeAPI, safe_copy_filename_from_topic

    coze_api = CozeAPI()
    if not coze_api.api_key:
        messages.error(request, 'Coze API密钥未配置')
        return _redirect_customer_questions_list(request, back)

    # 与文档同步一致：「客户名 + 知识库类型（企业/业务知识库）」；兼容旧版仅客户名的知识库
    composite_name = question.coze_knowledge_base_name()
    kb = coze_api.get_knowledge_base_by_name(composite_name) if composite_name else None
    if not kb:
        kb = coze_api.get_knowledge_base_by_name(client_name)
    knowledge_base_id = coze_api._extract_knowledge_base_id(kb) if kb else None
    if not knowledge_base_id:
        messages.error(
            request,
            f'未找到知识库「{composite_name}」（或旧版「{client_name}」），请先在知识库中上传文档或创建客户以生成对应 Coze 知识库',
        )
        return _redirect_customer_questions_list(request, back)

    workflow_result = coze_api.run_copy_workflow(
        getattr(settings, 'COZE_WORKFLOW_ID', None) or '7626264449306198062',
        customer=client_name,
        question=question.question_text,
        dimensions=question.scope_dimension,
        scene=question.scene_customer_type,
        concerns=question.customer_pain_focus,
        directions=question.customer_search_direction,
        content_optimization=question.corpus_optimization_goal,
        focus=question.content_emphasis,
        corpus_content=question.corpus_writing_dimension,
        business_product=question.business_product,
        knowledge_base_id=knowledge_base_id,
    )
    if not workflow_result.get('ok'):
        messages.error(request, workflow_result.get('error', 'coze生文失败'))
        return _redirect_customer_questions_list(request, back)

    file_url = workflow_result.get('file_url')

    try:
        file_response = requests.get(
            file_url, timeout=int(getattr(settings, 'COZE_LONG_HTTP_TIMEOUT', 1800))
        )
        if file_response.status_code != 200:
            messages.error(request, f'文案下载失败: {file_response.status_code}')
            return _redirect_customer_questions_list(request, back)

        # 保存的文件名以「问法示例」为准（与 Coze 返回名无关）
        safe_name = safe_copy_filename_from_topic(question.question_text)
        question.copy_docx.save(safe_name, ContentFile(file_response.content), save=False)
        question.copy_name = safe_name
        question.save(update_fields=['copy_docx', 'copy_name'])
        messages.success(request, 'coze生文成功，文案已回传')
    except Exception as e:
        messages.error(request, f'文案回传失败: {str(e)}')

    return _redirect_customer_questions_list(request, back)

# 删除用户视图
@superuser_required
def delete_user(request, user_id):
    if user_id == request.user.id:
        messages.error(request, '不能删除自己的账户')
        return redirect('user_management')
    
    try:
        user = User.objects.get(id=user_id)
        if user.is_superuser:
            messages.error(request, '不能删除其他超级用户账户')
            return redirect('user_management')
        user.delete()
        messages.success(request, f'用户 {user.username} 已删除')
    except User.DoesNotExist:
        messages.error(request, '用户不存在')
    
    return redirect('user_management')

# 编辑用户表单
class UserEditForm(forms.ModelForm):
    phone = forms.CharField(
        label='手机号',
        max_length=20,
        required=False,
        widget=forms.TextInput(attrs={'class': 'form-control'}),
    )
    email = forms.EmailField(required=False, help_text='可选，输入邮箱地址')
    is_active = forms.BooleanField(required=False, label='是否活跃', widget=forms.CheckboxInput(attrs={'class': 'form-check-input'}))
    password = forms.CharField(
        required=False,
        widget=forms.PasswordInput(attrs={'class': 'form-control'}),
        label='密码（留空不修改）',
    )

    class Meta:
        model = User
        fields = ('username', 'email', 'is_active')
        labels = {'username': '账户'}
        widgets = {
            'username': forms.TextInput(attrs={'class': 'form-control'}),
            'email': forms.EmailInput(attrs={'class': 'form-control'}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            from .models import UserProfile

            try:
                self.fields['phone'].initial = self.instance.userprofile.phone or ''
            except UserProfile.DoesNotExist:
                pass

    def clean_username(self):
        username = (self.cleaned_data.get('username') or '').strip()
        original_username = self.instance.username
        if username != original_username and User.objects.filter(username=username).exists():
            raise forms.ValidationError('该账户已存在')
        return username

    def clean_email(self):
        email = (self.cleaned_data.get('email') or '').strip()
        original_email = self.instance.email or ''
        if email and email != original_email and User.objects.filter(email=email).exists():
            raise forms.ValidationError('该邮箱已被使用')
        return email

    def save(self, commit=True):
        from .models import UserProfile

        user = super().save(commit=False)
        password = self.cleaned_data.get('password')
        if password:
            user.set_password(password)
        if commit:
            user.save()
            profile, _ = UserProfile.objects.get_or_create(user=user)
            profile.phone = (self.cleaned_data.get('phone') or '').strip()
            if password:
                profile.plain_password = password
            profile.save()
        return user

# 编辑用户视图
@superuser_required
def edit_user(request, user_id):
    try:
        user = User.objects.get(id=user_id)
    except User.DoesNotExist:
        messages.error(request, '用户不存在')
        return redirect('user_management')
    
    if request.method == 'POST':
        form = UserEditForm(request.POST, instance=user)
        if form.is_valid():
            form.save()
            messages.success(request, f'用户 {user.username} 信息已更新')
            return redirect('user_management')
        else:
            # 处理表单错误
            for field, errors in form.errors.items():
                for error in errors:
                    if field == 'username':
                        messages.error(request, f'账户: {error}')
                    elif field == 'email':
                        messages.error(request, f'邮箱: {error}')
                    else:
                        messages.error(request, f'{field}: {error}')
    else:
        form = UserEditForm(instance=user)
    
    categories = KnowledgeCategory.objects.all()
    return render(request, 'core/edit_user.html', {'form': form, 'user': user, 'categories': categories})


# ---------------------------------------------------------------------------
# 媒体发布
# ---------------------------------------------------------------------------

class MediaPublishRecordForm(forms.ModelForm):
    class Meta:
        model = MediaPublishRecord
        fields = ('client', 'publish_date', 'publish_media', 'price', 'backlink', 'remark')
        widgets = {
            'client': forms.Select(attrs={'class': 'form-select'}),
            'publish_date': forms.DateInput(attrs={'class': 'form-control', 'type': 'date'}),
            'publish_media': forms.TextInput(attrs={'class': 'form-control', 'maxlength': '200'}),
            'price': forms.NumberInput(attrs={'class': 'form-control', 'step': '0.01', 'min': '0'}),
            'backlink': forms.URLInput(attrs={'class': 'form-control', 'placeholder': 'https://'}),
            'remark': forms.Textarea(attrs={'class': 'form-control', 'rows': 3}),
        }


def _media_publish_month_bounds(month_str: str):
    """解析 YYYY-MM，返回 (start_date, end_date_exclusive, label)。"""
    today = timezone.localdate()
    raw = (month_str or '').strip()
    if not raw:
        raw = today.strftime('%Y-%m')
    try:
        year_s, month_s = raw.split('-', 1)
        year = int(year_s)
        month = int(month_s)
        if month < 1 or month > 12:
            raise ValueError
        start = date(year, month, 1)
    except (ValueError, TypeError):
        start = today.replace(day=1)
        raw = start.strftime('%Y-%m')
    if start.month == 12:
        end = date(start.year + 1, 1, 1)
    else:
        end = date(start.year, start.month + 1, 1)
    return start, end, raw


def _media_publish_month_options(count: int = 24):
    """最近若干月份下拉选项（含当月）。"""
    today = timezone.localdate()
    y, m = today.year, today.month
    options = []
    for _ in range(count):
        options.append({'value': f'{y:04d}-{m:02d}', 'label': f'{y}年{m}月'})
        m -= 1
        if m < 1:
            m = 12
            y -= 1
    return options


def _media_publish_check_backlink(url: str) -> tuple:
    """检测反链可达性，返回 (status, message)。"""
    from .media_publish_service import media_publish_check_backlink

    return media_publish_check_backlink(url)


@superuser_required
def media_publish_hub(request):
    return render(request, 'core/media_publish_hub.html')


@superuser_required
def media_publish_cost(request):
    month_param = request.GET.get('month', '')
    start, end, month_value = _media_publish_month_bounds(month_param)
    all_total = MediaPublishRecord.objects.aggregate(total=Sum('price'))['total'] or 0
    month_qs = MediaPublishRecord.objects.filter(publish_date__gte=start, publish_date__lt=end)
    month_total = month_qs.aggregate(total=Sum('price'))['total'] or 0
    month_count = month_qs.count()
    client_rows = (
        month_qs.values('client_id', 'client__name')
        .annotate(total=Sum('price'), cnt=Count('id'))
        .order_by('-total', 'client__name')
    )
    return render(request, 'core/media_publish_cost.html', {
        'all_total': all_total,
        'month_total': month_total,
        'month_count': month_count,
        'month_value': month_value,
        'month_options': _media_publish_month_options(),
        'client_rows': client_rows,
    })


@superuser_required
def media_publish_list(request):
    add_form = MediaPublishRecordForm(prefix='add')
    edit_form = MediaPublishRecordForm(prefix='edit')
    edit_obj = None
    open_add_modal = False
    open_edit_modal = False
    client_filter_id = (request.GET.get('client_id') or '').strip()

    if request.method == 'POST':
        action = request.POST.get('action')
        if action == 'add':
            add_form = MediaPublishRecordForm(request.POST, prefix='add')
            if add_form.is_valid():
                record = add_form.save(commit=False)
                record.created_by = request.user
                record.save()
                messages.success(request, '发布记录已添加')
                return redirect('media_publish_list')
            open_add_modal = True
        elif action == 'edit':
            record_id = request.POST.get('record_id')
            try:
                edit_obj = MediaPublishRecord.objects.get(pk=int(record_id))
                edit_form = MediaPublishRecordForm(request.POST, instance=edit_obj, prefix='edit')
                if edit_form.is_valid():
                    edit_form.save()
                    messages.success(request, '发布记录已更新')
                    return redirect('media_publish_list')
                open_edit_modal = True
            except (ValueError, TypeError, MediaPublishRecord.DoesNotExist):
                messages.error(request, '记录不存在')
        elif action == 'delete':
            record_id = request.POST.get('record_id')
            try:
                MediaPublishRecord.objects.get(pk=int(record_id)).delete()
                messages.success(request, '发布记录已删除')
            except (ValueError, TypeError, MediaPublishRecord.DoesNotExist):
                messages.error(request, '记录不存在')
            return redirect('media_publish_list')
        elif action == 'check':
            record_id = request.POST.get('record_id')
            try:
                record = MediaPublishRecord.objects.get(pk=int(record_id))
                status, msg = _media_publish_check_backlink(record.backlink)
                record.check_status = status
                record.check_message = msg
                record.checked_at = timezone.now()
                record.save(update_fields=['check_status', 'check_message', 'checked_at', 'updated_at'])
                messages.success(request, f'检测完成：{record.get_check_status_display()}')
            except (ValueError, TypeError, MediaPublishRecord.DoesNotExist):
                messages.error(request, '记录不存在')
            return redirect('media_publish_list')

    qs = MediaPublishRecord.objects.select_related('client').order_by('-publish_date', '-id')
    if client_filter_id:
        try:
            qs = qs.filter(client_id=int(client_filter_id))
        except (ValueError, TypeError):
            client_filter_id = ''
    page_obj = _paginate_list(request, qs)

    return render(request, 'core/media_publish_list.html', {
        'page_obj': page_obj,
        'records': page_obj,
        'clients': KnowledgeCategory.objects.order_by('name'),
        'client_filter_id': client_filter_id,
        'add_form': add_form,
        'edit_form': edit_form,
        'edit_obj': edit_obj,
        'open_add_modal': open_add_modal,
        'open_edit_modal': open_edit_modal,
        'pagination_qs': _pagination_qs(request),
    })