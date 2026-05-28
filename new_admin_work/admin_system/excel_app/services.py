import base64
import json
import os
import openpyxl
import re
import requests
from django.conf import settings
import time
from datetime import datetime, date
from datetime import time as dt_time
from decimal import Decimal
from urllib.parse import urlparse

from excel_app.coze_oauth import resolve_coze_bearer_token, resolve_coze_bearer_token_with_source

# 从工作流输出里取出主要文章 URL（整段为链接或文本中的第一个 http(s) 链接）
_HTTP_IN_TEXT = re.compile(r'https?://[^\s<>"\'\]]+', re.IGNORECASE)


def extract_article_http_link(text) -> str | None:
    if text is None:
        return None
    s = str(text).strip()
    if not s:
        return None
    first_token = s.split()[0].split('\n')[0].strip()
    if first_token.lower().startswith(('http://', 'https://')):
        u = first_token.rstrip('.,;)\'"」')
        if u.lower().startswith(('http://', 'https://')):
            return u
    m = _HTTP_IN_TEXT.search(s)
    if m:
        return m.group(0).rstrip('.,;)\'"」')
    return None


def _coze_api_origin():
    p = urlparse(getattr(settings, 'COZE_API_URL', '') or 'https://api.coze.cn/v1/workflow/run')
    if not p.netloc:
        return 'https://api.coze.cn'
    return f'{p.scheme}://{p.netloc}'.rstrip('/')


def _coze_headers():
    bearer = resolve_coze_bearer_token()
    if not bearer:
        return None
    return {'Authorization': f'Bearer {bearer}', 'Content-Type': 'application/json'}


def _safe_int(value, default=0):
    try:
        if value is None or value == '':
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def _safe_coze_text(value, default='', max_len=None):
    if value is None:
        text = default
    elif isinstance(value, str):
        text = value
    else:
        text = str(value)
    if max_len is not None:
        return text[:max_len]
    return text


def _list_workspaces(api_base, headers, page_size=50):
    """GET /v1/workspaces → [{id,name}, …]"""
    workspaces = []
    page_num = 1
    try:
        while True:
            r = requests.get(
                f'{api_base}/v1/workspaces',
                headers=headers,
                params={'page_num': page_num, 'page_size': page_size},
                timeout=60,
            )
            try:
                payload = r.json()
            except ValueError:
                return [], f'列举空间接口返回非 JSON（HTTP {r.status_code}）'

            code = payload.get('code')
            if code not in (0, None):
                msg = payload.get('msg', '')
                return [], f'列举空间失败 [{code}]: {msg}'

            data = payload.get('data') or {}
            batch = data.get('workspaces') or []
            for w in batch:
                if isinstance(w, dict) and w.get('id'):
                    workspaces.append({'id': str(w['id']).strip(), 'name': w.get('name') or '(未命名空间)'})

            total = _safe_int(data.get('total_count'), len(workspaces))
            if len(batch) < page_size or len(workspaces) >= total:
                break
            page_num += 1
            if page_num > 200:
                break
    except requests.RequestException as e:
        return [], f'列举空间请求失败: {e}'

    return workspaces, None


def _list_datasets_in_space(api_base, headers, space_id, space_label, page_size=50):
    """GET /v1/datasets → 标准化的 dataset 条目列表"""
    aggregated = []
    page_num = 1
    try:
        while True:
            r = requests.get(
                f'{api_base}/v1/datasets',
                headers=headers,
                params={'space_id': space_id, 'page_num': page_num, 'page_size': page_size},
                timeout=60,
            )
            try:
                payload = r.json()
            except ValueError:
                return None, f'知识库接口返回非 JSON（HTTP {r.status_code}）'

            code = payload.get('code')
            msg = payload.get('msg', '')
            if code not in (0, None):
                hint = ''
                if code == 4100:
                    hint = (
                        '请在扣子「个人访问令牌」中为该 PAT 勾选知识库相关的 Open API 权限 '
                        '(与「执行工作流」是不同权限)。'
                    )
                return (
                    None,
                    f'{space_label} [{code}]: {msg}{" " + hint if hint else ""}',
                )

            data = payload.get('data') or {}
            batch = data.get('dataset_list') or []
            aggregated.extend(batch)
            total = _safe_int(data.get('total_count'), len(aggregated))
            if len(aggregated) >= total or len(batch) < page_size:
                break
            page_num += 1
            if page_num > 500:
                break
    except requests.RequestException as e:
        return None, f'{space_label} 请求异常: {e}'

    out = []
    for item in aggregated:
        if not isinstance(item, dict):
            continue
        ds_id = str(item.get('dataset_id') or item.get('id') or '').strip()
        if not ds_id:
            continue
        out.append(
            {
                'id': ds_id,
                'name': _safe_coze_text(item.get('name'), '(未命名)', 200),
                'description': _safe_coze_text(item.get('description'), '', 200),
                'space_id': str(item.get('space_id') or space_id),
                'space_name': _safe_coze_text(space_label, '', 200),
            }
        )

    return out, None


def list_coze_datasets(space_id=None, page_size=50):
    """
    列举知识库：
    - 默认：先拉取扣子账号下所有工作空间 (/v1/workspaces)，再在「每个空间」下拉取知识库并合并，
      从而在有多团队空间时列出账户内全部 datasets。
    - 若传入 space_id：仅枚举该空间（兼容旧用法）。
    """
    headers = _coze_headers()
    if not headers:
        return {
            'success': False,
            'message': '未配置可用的 Coze 鉴权：请在 .env 配置 COZE_API_KEY（PAT），或点击顶部「扣子 OAuth」完成登录。',
            'datasets': [],
        }

    api_base = _coze_api_origin()
    datasets_out = []
    warnings = []

    if space_id and str(space_id).strip():
        sid = str(space_id).strip()
        label = f'空间 {sid}'
        batch, err = _list_datasets_in_space(api_base, headers, sid, label, page_size=page_size)
        if err:
            return {'success': False, 'message': err, 'datasets': [], 'warnings': warnings}
        return {'success': True, 'message': '', 'datasets': batch or [], 'warnings': [], 'kb_binding': kb_binding_meta()}

    # 账户级：枚举所有 workspace
    workspaces, ws_err = _list_workspaces(api_base, headers, page_size=min(page_size, 50))

    spaces_to_scan = []
    seen = set()

    if workspaces:
        for w in workspaces:
            wid = w['id']
            if wid not in seen:
                seen.add(wid)
                spaces_to_scan.append((wid, w['name']))

    cfg_sid = (getattr(settings, 'COZE_SPACE_ID', None) or '').strip()
    if cfg_sid and cfg_sid not in seen:
        spaces_to_scan.insert(0, (cfg_sid, 'COZE_SPACE_ID（.env）'))

    if ws_err and not workspaces and not cfg_sid:
        return {
            'success': False,
            'message': f'无法枚举工作空间且无 COZE_SPACE_ID：{ws_err}',
            'datasets': [],
            'warnings': warnings,
        }

    if not spaces_to_scan and cfg_sid:
        spaces_to_scan = [(cfg_sid, 'COZE_SPACE_ID')]

    if not spaces_to_scan:
        return {
            'success': False,
            'message': '未找到任何可扫描的团队/工作空间（且未配置 COZE_SPACE_ID）。',
            'datasets': [],
            'warnings': warnings or ([ws_err] if ws_err else []),
        }

    for sid, sname in spaces_to_scan:
        batch, err = _list_datasets_in_space(api_base, headers, sid, sname, page_size=page_size)
        if err:
            warnings.append(err)
            continue
        datasets_out.extend(batch or [])

    if not datasets_out and warnings:
        return {
            'success': False,
            'message': '所有空间的知识库均未拉取成功。' + ' | '.join(warnings[:3]),
            'datasets': [],
            'warnings': warnings,
        }

    if ws_err and not workspaces:
        warnings.insert(0, f'列举工作空间不可用，仅扫描了本地配置的空间：{ws_err}')

    return {
        'success': True,
        'message': '',
        'datasets': datasets_out,
        'warnings': warnings,
        'kb_binding': kb_binding_meta(),
    }


def build_kb_parameter_value(dataset_id: str):
    """
    扣子「开始节点 - 知识库类型」变量在 API 中的常见取值格式。
    plain：直接传 dataset_id 字符串
    dataset_list_json：JSON 字符串 {"dataset_list":[{"dataset_id":"..."}]}
    dataset_list_object：parameters 内嵌对象（非字符串）
    """
    sid = str(dataset_id).strip()
    fmt = (getattr(settings, 'COZE_KNOWLEDGE_VALUE_FORMAT', None) or 'dataset_list_json').strip().lower()
    if fmt == 'plain':
        return sid
    if fmt == 'json':
        return json.dumps({'dataset_id': sid}, ensure_ascii=False)
    if fmt in ('dataset_list_object', 'object'):
        return {'dataset_list': [{'dataset_id': sid}]}
    if fmt == 'dataset_list_array_json':
        return json.dumps([{'dataset_id': sid}], ensure_ascii=False)
    # dataset_list_json（默认）
    return json.dumps({'dataset_list': [{'dataset_id': sid}]}, ensure_ascii=False)


def kb_binding_meta():
    """供前端展示：当前会写入工作流 parameters 的键名与值格式。"""
    raw_param = getattr(settings, 'COZE_KNOWLEDGE_DATASET_PARAM', '') or 'dataset_id'
    keys = [x.strip() for x in raw_param.split(',') if x.strip()] or ['dataset_id']
    fmt = (getattr(settings, 'COZE_KNOWLEDGE_VALUE_FORMAT', None) or 'dataset_list_json').strip().lower()
    return {'param_keys': keys, 'value_format': fmt}


def build_kb_parameter_overrides(dataset_id):
    """勾选的知识库 ID → 写入工作流入参（键名与工作流开始节点变量名一致，可多键逗号分隔）。"""
    if dataset_id is None:
        return None
    s = str(dataset_id).strip()
    if not s:
        return None
    val = build_kb_parameter_value(s)
    keys = kb_binding_meta()['param_keys']
    return dict.fromkeys(keys, val)


# 扣子 CreateDataset / 文档上传 format_type（与 cozepy DocumentFormatType 一致）
FORMAT_DOCUMENT = 0
FORMAT_SPREADSHEET = 1
FORMAT_IMAGE = 2

_DOCUMENT_EXTS = frozenset({'pdf', 'txt', 'doc', 'docx'})
_SPREADSHEET_EXTS = frozenset({'xlsx', 'xls', 'csv'})
_IMAGE_EXTS = frozenset({'png', 'jpg', 'jpeg', 'gif', 'webp'})


def infer_kb_format_from_filename(filename: str) -> tuple[int, str]:
    """根据扩展名推断知识库类型与上传所需的 file_type（不含点）。"""
    base = (filename or '').replace('\\', '/').split('/')[-1]
    ext = base.rsplit('.', 1)[-1].lower() if '.' in base else ''
    if ext in _DOCUMENT_EXTS:
        return FORMAT_DOCUMENT, ext
    if ext in _SPREADSHEET_EXTS:
        return FORMAT_SPREADSHEET, ext
    if ext in _IMAGE_EXTS:
        return FORMAT_IMAGE, ext
    raise ValueError(
        '不支持的文件类型：文档库支持 pdf/txt/doc/docx；表格库支持 xlsx/xls/csv；图片库支持 png/jpg/jpeg/gif/webp'
    )


def resolve_kb_space_id(request_space_id=None) -> tuple[str | None, str | None]:
    """优先表单指定 → COZE_SPACE_ID → OpenAPI 列举的第一个团队空间。"""
    if request_space_id and str(request_space_id).strip():
        return str(request_space_id).strip(), None
    cfg = (getattr(settings, 'COZE_SPACE_ID', None) or '').strip()
    if cfg:
        return cfg, None
    headers = _coze_headers()
    if not headers:
        return None, '未配置可用的 Coze 鉴权'
    workspaces, err = _list_workspaces(_coze_api_origin(), headers)
    if workspaces:
        return workspaces[0]['id'], None
    return None, err or '无法列举工作空间，请在 .env 配置 COZE_SPACE_ID'


def list_coze_workspaces_public():
    """侧栏选用：下拉列出团队空间。"""
    headers = _coze_headers()
    if not headers:
        return {'success': False, 'message': '未配置可用的 Coze 鉴权', 'workspaces': []}
    api_base = _coze_api_origin()
    workspaces, err = _list_workspaces(api_base, headers)
    out = {'success': True, 'message': '', 'workspaces': workspaces}
    if err:
        out['message'] = err
        if not workspaces:
            out['success'] = False
    return out


def _coze_api_err(payload: dict) -> str | None:
    if not isinstance(payload, dict):
        return '接口返回非 JSON 对象'
    code = payload.get('code')
    if code not in (0, None):
        return f"[{code}] {payload.get('msg', '')}"
    return None


def create_coze_dataset(name: str, space_id: str, format_type: int, description: str | None = None):
    """POST /v1/datasets → { dataset_id }"""
    headers = _coze_headers()
    if not headers:
        return {'success': False, 'message': '未配置可用的 Coze 鉴权', 'dataset_id': None}
    api_base = _coze_api_origin()
    body = {
        'name': (name or '').strip(),
        'space_id': (space_id or '').strip(),
        'format_type': int(format_type),
    }
    desc = (description or '').strip()
    if desc:
        body['description'] = desc
    try:
        r = requests.post(f'{api_base}/v1/datasets', headers=headers, json=body, timeout=120)
        payload = r.json()
    except (requests.RequestException, ValueError) as e:
        return {'success': False, 'message': str(e), 'dataset_id': None}
    err = _coze_api_err(payload)
    if err:
        return {'success': False, 'message': err, 'dataset_id': None}
    data = payload.get('data') if isinstance(payload.get('data'), dict) else {}
    ds_id = data.get('dataset_id') or data.get('id')
    if not ds_id and isinstance(payload.get('dataset_id'), str):
        ds_id = payload['dataset_id']
    return {'success': True, 'message': '', 'dataset_id': str(ds_id) if ds_id else None}


def upload_local_file_to_coze_dataset(dataset_id: str, filename: str, raw_bytes: bytes, dataset_format_type: int):
    """POST /open_api/knowledge/document/create（Base64，见扣子 OpenAPI）。"""
    headers = _coze_headers()
    if not headers:
        return {'success': False, 'message': '未配置可用的 Coze 鉴权', 'document_ids': []}
    try:
        fmt_file, ext = infer_kb_format_from_filename(filename)
    except ValueError as e:
        return {'success': False, 'message': str(e), 'document_ids': []}
    if fmt_file != dataset_format_type:
        return {
            'success': False,
            'message': '上传文件类型与新建知识库类型不一致，请更换与扩展名匹配的库类型文件。',
            'document_ids': [],
        }
    api_base = _coze_api_origin()
    safe_name = os.path.basename(filename) or f'document.{ext}'
    b64 = base64.standard_b64encode(raw_bytes).decode('ascii')
    doc_base = {'name': safe_name, 'source_info': {'file_base64': b64, 'file_type': ext}}
    req_headers = {**headers, 'Agw-Js-Conv': 'str'}
    body = {
        'dataset_id': str(dataset_id),
        'document_bases': [doc_base],
        'format_type': int(dataset_format_type),
    }
    if dataset_format_type == FORMAT_DOCUMENT:
        body['chunk_strategy'] = {'chunk_type': 0}
    elif dataset_format_type == FORMAT_SPREADSHEET:
        body['chunk_strategy'] = {'chunk_type': 0}
    elif dataset_format_type == FORMAT_IMAGE:
        body['chunk_strategy'] = {'chunk_type': 0, 'caption_type': 0}

    try:
        r = requests.post(
            f'{api_base}/open_api/knowledge/document/create',
            headers=req_headers,
            json=body,
            timeout=600,
        )
        payload = r.json()
    except (requests.RequestException, ValueError) as e:
        return {'success': False, 'message': str(e), 'document_ids': []}

    err = _coze_api_err(payload)
    if err:
        return {'success': False, 'message': err, 'document_ids': []}

    infos = []
    if isinstance(payload, dict):
        infos = payload.get('document_infos') or []
        if not infos and isinstance(payload.get('data'), dict):
            infos = payload['data'].get('document_infos') or []
    doc_ids = []
    for item in infos:
        if isinstance(item, dict) and item.get('document_id'):
            doc_ids.append(str(item['document_id']))
    return {'success': True, 'message': '', 'document_ids': doc_ids}


def create_knowledge_dataset_and_upload(
    name: str,
    filename: str,
    raw_bytes: bytes,
    *,
    description: str | None = None,
    space_id: str | None = None,
):
    """新建扣子知识库并把本地文件写入其中（类型由扩展名推断）。"""
    name = (name or '').strip()
    if not name:
        return {'success': False, 'message': '知识库名称不能为空'}
    if not raw_bytes:
        return {'success': False, 'message': '文件内容为空'}
    try:
        fmt, _ext = infer_kb_format_from_filename(filename)
    except ValueError as e:
        return {'success': False, 'message': str(e)}
    sid, err = resolve_kb_space_id(space_id)
    if not sid:
        return {'success': False, 'message': err or '无法确定团队空间 ID'}

    created = create_coze_dataset(name, sid, fmt, description)
    if not created['success']:
        return created
    ds_id = created.get('dataset_id')
    if not ds_id:
        return {'success': False, 'message': '创建知识库成功但未返回 dataset_id', 'dataset_id': None}

    uploaded = upload_local_file_to_coze_dataset(ds_id, filename, raw_bytes, fmt)
    if not uploaded['success']:
        return {
            'success': False,
            'message': uploaded['message'],
            'dataset_id': ds_id,
            'space_id': sid,
            'hint': '知识库已在扣子侧创建，但文档上传失败；可在扣子控制台打开该知识库手动补传文件。',
        }
    return {
        'success': True,
        'message': '知识库已创建并已提交文档（切片与入库可能需要几分钟）。',
        'dataset_id': ds_id,
        'space_id': sid,
        'document_ids': uploaded.get('document_ids') or [],
    }


def _json_safe_cell_value(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat(sep=' ')
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dt_time):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, bytes):
        return value.decode('utf-8', errors='replace')
    return value


class ExcelReader:
    def __init__(self, file_path):
        self.file_path = file_path
        self.workbook = None
        self.worksheet = None
    
    def load_workbook(self):
        self.workbook = openpyxl.load_workbook(self.file_path)
        self.worksheet = self.workbook.active
    
    def get_headers(self):
        if not self.worksheet:
            self.load_workbook()
        
        headers = []
        for cell in self.worksheet[1]:
            headers.append(cell.value)
        return headers
    
    def read_rows(self):
        if not self.worksheet:
            self.load_workbook()
        
        headers = self.get_headers()
        rows_data = []
        
        # 与上传时 Article.row_number（1起）一致，便于单行生成与批量更新
        for row_number, row in enumerate(self.worksheet.iter_rows(min_row=2), start=1):
            row_data = {}
            for col_idx, cell in enumerate(row):
                header = headers[col_idx] if col_idx < len(headers) else f"Column_{col_idx + 1}"
                row_data[header] = cell.value
            rows_data.append({
                'row_number': row_number,
                'data': row_data
            })
        
        return rows_data
    
    def close(self):
        if self.workbook:
            self.workbook.close()


class CozeWorkflowClient:
    """调用 Coze 开放平台「执行工作流」接口（参见官方 POST /v1/workflow/run）。"""

    def __init__(self):
        self.workflow_id = (getattr(settings, 'COZE_WORKFLOW_ID', None) or '').strip()
        self.bot_id = (getattr(settings, 'COZE_BOT_ID', None) or '').strip()
        self.app_id = (getattr(settings, 'COZE_APP_ID', None) or '').strip()
        self.api_url = (
            getattr(settings, 'COZE_API_URL', None) or 'https://api.coze.cn/v1/workflow/run'
        ).strip()

        self.field_mapping = {
            # 与 Coze 工作流开始节点入参名一致
            '决策型问法': 'question',
            '场景/客群类型': 'type',
            '客户痛点/关注点': 'focus',
        }
    
    def send_to_workflow(self, data, workflow_parameter_overrides=None):
        bearer, auth_src = resolve_coze_bearer_token_with_source()
        if not bearer:
            raise Exception(
                '未配置 Coze 鉴权：请在 .env 中设置 COZE_API_KEY（PAT），或通过页面顶部「扣子 OAuth」登录。'
            )
        if not self.workflow_id:
            raise Exception('未配置 COZE_WORKFLOW_ID，请在 .env 中填写已发布的工作流 ID。')
        legacy = '/api/workflow/run' in self.api_url and '/v1/workflow/run' not in self.api_url
        if legacy:
            raise Exception(
                'COZE_API_URL 指向了易被拒绝的旧路径。请改为官方接口：'
                'https://api.coze.cn/v1/workflow/run（见 .env.example）。'
            )

        headers = {'Authorization': f'Bearer {bearer}', 'Content-Type': 'application/json'}
        
        mapped_data = self._map_fields(data)

        overrides = workflow_parameter_overrides or {}
        for ov_key, ov_val in overrides.items():
            mapped_data[str(ov_key)] = _json_safe_cell_value(ov_val)

        if settings.DEBUG and overrides:
            print(f'知识库入参覆盖: {json.dumps(overrides, ensure_ascii=False)}')
        
        # 官方 v1：workflow_id + parameters；勿使用已废弃或非开放的 /api/workflow/run + space_id 组合（易触发 700012006）
        payload = {
            'workflow_id': self.workflow_id,
            'parameters': mapped_data,
        }
        if self.bot_id:
            payload['bot_id'] = self.bot_id
        if self.app_id:
            payload['app_id'] = self.app_id
        
        try:
            response = requests.post(self.api_url, headers=headers, json=payload, timeout=600)
            text_snip = (response.text or '')[:2000]

            if settings.DEBUG:
                print(f"请求URL: {self.api_url}")
                print(f"鉴权来源: {auth_src}（PAT=pat，会话 OAuth=oauth）")
                print(f"请求头: Authorization: Bearer ***")
                print(f"请求体: {json.dumps(payload, ensure_ascii=False, indent=2)}")
                print(f"响应状态码: {response.status_code}")
                print(f"响应内容: {text_snip}")

            result = None
            try:
                result = response.json()
            except ValueError:
                pass

            if isinstance(result, dict) and 'code' in result and result.get('code') != 0:
                msg = result.get('msg', '未知错误')
                c = result.get('code')
                hint = ''
                if c in (4100,) or 'authentication' in str(msg).lower():
                    src_note = (
                        f'当前请求使用：{"PAT（.env 中 COZE_API_KEY）" if auth_src == "pat" else "OAuth 会话 access_token" if auth_src == "oauth" else "未知来源"}。'
                    )
                    hint = (
                        f' {src_note}'
                        ' 请检查：1）PAT 是否在扣子控制台重新生成且未过期，且账号与工作流所在空间一致；'
                        '2）.env 勿写「Bearer 」前缀、勿带引号或全角空格；'
                        '3）若用 OAuth，应用权限需含工作流，且 COZE_OAUTH_REDIRECT_URI 与控制台一致；'
                        '4）接口域名为 https://api.coze.cn 。'
                    )
                if c == 700012006 or 'Login verification' in str(msg):
                    hint = (
                        '（确认 COZE_API_URL 为 https://api.coze.cn/v1/workflow/run，勿使用旧的 /api/workflow/run）。'
                        + hint
                    )
                logid = (result.get('detail') or {}).get('logid') if isinstance(result.get('detail'), dict) else None
                logpart = f' logid={logid}' if logid else ''
                raise Exception(f"Coze API错误 [{c}]: {msg}{hint}{logpart}")

            if not response.ok:
                response.raise_for_status()

            if not isinstance(result, dict):
                raise Exception(f'Coze 返回非 JSON（HTTP {response.status_code}）: {text_snip}')

            return self._extract_article_from_response(result)
        
        except requests.exceptions.RequestException as e:
            print(f"请求异常: {str(e)}")
            resp = getattr(e, 'response', None)
            if resp is not None and getattr(resp, 'text', ''):
                print(f"响应内容: {resp.text[:2000]}")
            raise Exception(f"Coze API请求失败: {str(e)}")
        except json.JSONDecodeError as e:
            print(f"JSON解析异常: {str(e)}")
            raise Exception(f"解析Coze响应失败: {str(e)}")
    
    def _map_fields(self, data):
        mapped_data = {}
        for excel_key, value in data.items():
            coze_key = self.field_mapping.get(excel_key, excel_key)
            mapped_data[coze_key] = _json_safe_cell_value(value)
        return mapped_data
    
    def _format_data_for_workflow(self, data):
        formatted_data = []
        for key, value in data.items():
            if value is not None:
                formatted_data.append(f"{key}: {value}")
        
        return "\n".join(formatted_data)
    
    def _extract_article_from_response(self, response):
        try:
            if settings.DEBUG:
                preview = json.dumps(response, ensure_ascii=False, indent=2)
                print(f"解析响应(截断): {preview[:4000]}...")

            c = response.get('code')
            if c is not None and c != 0:
                return json.dumps(response, ensure_ascii=False, indent=2)

            raw = response.get('data')

            # v1 常见：`data` 为 JSON 字符串，如 '{"output":"https://..."}'
            parsed = raw
            if isinstance(raw, str):
                stripped = raw.strip()
                try:
                    parsed = json.loads(stripped)
                except json.JSONDecodeError:
                    return stripped

            article_text = self._coerce_output_to_text(parsed)
            if article_text is not None:
                return article_text

            if 'messages' in response and len(response['messages']) > 0:
                last_message = response['messages'][-1]
                if 'content' in last_message:
                    return str(last_message['content'])

            if parsed is None:
                return ''
            return json.dumps(parsed, ensure_ascii=False, indent=2)

        except Exception as e:
            print(f"提取文章内容异常: {str(e)}")
            raise Exception(f"提取文章内容失败: {str(e)}") from e


    @staticmethod
    def _coerce_output_to_text(parsed):
        if parsed is None:
            return ''

        if isinstance(parsed, str):
            return parsed

        if isinstance(parsed, (int, float, bool)):
            return str(parsed)

        if isinstance(parsed, dict):
            for key in ('output', 'content', 'text', 'result', 'answer', 'url', 'link'):
                if key in parsed and parsed[key] is not None and parsed[key] != '':
                    val = parsed[key]
                    if isinstance(val, (dict, list)):
                        return json.dumps(val, ensure_ascii=False, indent=2)
                    return str(val)

            if 'data' in parsed:
                return CozeWorkflowClient._coerce_output_to_text(parsed['data'])

            nested = parsed.get('result')
            if nested is not None:
                txt = CozeWorkflowClient._coerce_output_to_text(nested)
                if txt != '' or nested == '' or nested == {}:
                    return txt

        if isinstance(parsed, list) and parsed:
            return CozeWorkflowClient._coerce_output_to_text(parsed[0])

        return None


class ArticleGenerator:
    def __init__(self, excel_file_path, workflow_parameter_overrides=None):
        self.excel_reader = ExcelReader(excel_file_path)
        self.coze_client = CozeWorkflowClient()
        self.workflow_parameter_overrides = workflow_parameter_overrides
    
    def generate_articles(self, progress_callback=None):
        try:
            rows = self.excel_reader.read_rows()
            results = []
            
            for idx, row_info in enumerate(rows):
                if progress_callback:
                    progress_callback(idx + 1, len(rows), row_info['row_number'])
                
                try:
                    article = self.coze_client.send_to_workflow(
                        row_info['data'],
                        workflow_parameter_overrides=self.workflow_parameter_overrides,
                    )
                    results.append({
                        'row_number': row_info['row_number'],
                        'input_data': row_info['data'],
                        'generated_article': article,
                        'status': 'success',
                        'error_message': None
                    })
                    
                    time.sleep(1)
                
                except Exception as e:
                    results.append({
                        'row_number': row_info['row_number'],
                        'input_data': row_info['data'],
                        'generated_article': '',
                        'status': 'error',
                        'error_message': str(e)
                    })
            
            return results
        
        finally:
            self.excel_reader.close()