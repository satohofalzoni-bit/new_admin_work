import re
import time
import requests
from urllib.parse import parse_qs, urlparse
import os
import base64
import json
from django.conf import settings

_HTTP_URL_IN_TEXT = re.compile(r"https?://\S+")
# Windows/通用非法文件名字符
_INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\n\r\x00-\x1f]')


def _coze_long_timeout():
    return int(getattr(settings, 'COZE_LONG_HTTP_TIMEOUT', 1800))


def _coze_start_workflow_timeout():
    return int(getattr(settings, 'COZE_WORKFLOW_START_TIMEOUT', 120))


def _coze_poll_interval():
    return float(getattr(settings, 'COZE_WORKFLOW_POLL_INTERVAL', 2))


def _coze_async_max_wait():
    return int(getattr(settings, 'COZE_WORKFLOW_ASYNC_MAX_WAIT', 86400))


def _coze_history_get_timeout():
    return int(getattr(settings, 'COZE_WORKFLOW_HISTORY_TIMEOUT', 60))


def safe_copy_filename_from_topic(topic_text, max_stem=100, default_stem="文案"):
    """
    用问法示例文本生成可安全用作文件名的 .docx 名（去非法字符、截断长度）。
    """
    if not topic_text or not str(topic_text).strip():
        return f"{default_stem}.docx"
    stem = str(topic_text).strip()
    stem = _INVALID_FILENAME_CHARS.sub("_", stem)
    stem = re.sub(r"_{2,}", "_", stem).strip(" .")
    if not stem:
        stem = default_stem
    low = stem.lower()
    if low.endswith(".docx"):
        stem = stem[: -len(".docx")].rstrip(" .")
        if not stem:
            stem = default_stem
    if len(stem) > max_stem:
        stem = stem[:max_stem].rstrip(" .")
    return f"{stem}.docx"


class CozeAPI:
    def __init__(self):
        self.base_url = settings.COZE_API_BASE_URL
        self.api_key = settings.COZE_API_KEY
        self.space_id = getattr(settings, 'COZE_SPACE_ID', None) or '7623996340574109734'
        # 正确的认证头
        self.headers = {
            'Authorization': f'Bearer {self.api_key}',
            'Content-Type': 'application/json',
            'Agw-Js-Conv': 'str'  # 官方要求的请求头
        }
        print(f"Coze API初始化: Base URL={self.base_url}, API Key={self.api_key[:10]}...")
        # 检查API密钥格式
        if not (self.api_key.startswith('cz-') or self.api_key.startswith('pat_') or self.api_key.startswith('sat_')):
            print("警告: Coze API密钥格式不正确，应该以'cz-'、'pat-'或'sat-'开头")

    @staticmethod
    def _first_http_url_in_text(text):
        if not text or not isinstance(text, str):
            return None
        m = _HTTP_URL_IN_TEXT.search(text)
        if not m:
            return None
        return m.group(0).rstrip('.,;，。')

    @staticmethod
    def _extract_file_from_workflow_payload(payload):
        """
        尝试从工作流结果中提取文件URL与名称。
        兼容字符串化JSON、嵌套字典、数组等常见返回格式。
        Coze 常见：data 为 JSON 字符串，或内含 output 节点文本中带下载链接。
        """
        if payload is None:
            return None, None

        if isinstance(payload, str):
            stripped = payload.strip()
            if stripped.startswith('http://') or stripped.startswith('https://'):
                return stripped, None
            if (stripped.startswith('{') and stripped.endswith('}')) or (
                stripped.startswith('[') and stripped.endswith(']')
            ):
                try:
                    parsed = json.loads(stripped)
                    return CozeAPI._extract_file_from_workflow_payload(parsed)
                except Exception:
                    return None, None
            url = CozeAPI._first_http_url_in_text(stripped)
            if url:
                return url, None
            return None, None

        if isinstance(payload, list):
            for item in payload:
                file_url, file_name = CozeAPI._extract_file_from_workflow_payload(item)
                if file_url:
                    return file_url, file_name
            return None, None

        if isinstance(payload, dict):
            url_keys = ['file_url', 'url', 'download_url', 'docx_url']
            name_keys = ['file_name', 'name', 'filename', 'docx_name', 'title']

            file_url = None
            file_name = None

            for key in url_keys:
                value = payload.get(key)
                if isinstance(value, str) and value.startswith('http'):
                    file_url = value
                    break

            for key in name_keys:
                value = payload.get(key)
                if isinstance(value, str) and value.strip():
                    file_name = value.strip()
                    break

            if not file_url:
                out = payload.get('output')
                if isinstance(out, str):
                    if out.strip().startswith('http://') or out.strip().startswith('https://'):
                        file_url = out.strip()
                    else:
                        file_url = CozeAPI._first_http_url_in_text(out)

            if file_url:
                return file_url, file_name

            for value in payload.values():
                nested_url, nested_name = CozeAPI._extract_file_from_workflow_payload(value)
                if nested_url:
                    return nested_url, nested_name

        return None, None

    @staticmethod
    def _is_video_url(u):
        if not u or not isinstance(u, str):
            return False
        b = u.split('?')[0].lower()
        return any(b.endswith(ext) for ext in ('.mp4', '.webm', '.mov', '.m4v', '.avi'))

    @staticmethod
    def _collect_http_urls_in_payload(payload, out):
        if payload is None:
            return
        if isinstance(payload, str):
            for m in re.finditer(r'https?://[^\s\"\'<>\]）\]]+', payload):
                out.append(m.group(0).rstrip('.,;，。）'))
        elif isinstance(payload, (list, tuple)):
            for v in payload:
                CozeAPI._collect_http_urls_in_payload(v, out)
        elif isinstance(payload, dict):
            for v in payload.values():
                CozeAPI._collect_http_urls_in_payload(v, out)

    @staticmethod
    def _extract_video_url_from_workflow_payload(payload):
        file_url, file_name = CozeAPI._extract_file_from_workflow_payload(payload)
        if file_url and CozeAPI._is_video_url(file_url):
            return file_url, file_name
        extra = []
        CozeAPI._collect_http_urls_in_payload(payload, extra)
        for u in extra:
            if CozeAPI._is_video_url(u):
                return u, None
        if file_url:
            return file_url, file_name
        if extra:
            return extra[0], None
        return None, None

    @staticmethod
    def _extract_workflow_result_url_from_payload(payload):
        """
        工作流最终结果：优先结构化字段中的链接，再扫描 payload 中任意 http(s)（含网页页、非 .mp4 直链）。
        """
        file_url, file_name = CozeAPI._extract_file_from_workflow_payload(payload)
        if file_url:
            return file_url, file_name
        extra = []
        CozeAPI._collect_http_urls_in_payload(payload, extra)
        if extra:
            return extra[0], None
        return None, None

    @staticmethod
    def _extract_last_http_url_from_workflow_payload(payload):
        """
        取 payload 中按深度优先扫描到的最后一个 http(s) 链接，作为结束节点等最终输出（避免误用中间节点 URL）。
        """
        extra = []
        CozeAPI._collect_http_urls_in_payload(payload, extra)
        if not extra:
            return None, None
        return extra[-1].rstrip('.,;，。）'), None

    @staticmethod
    def _execute_id_from_debug_url(debug_url):
        """Coze 常把 execute_id 只放在 debug_url 查询参数中，与 data 字段解耦。"""
        if not debug_url or not isinstance(debug_url, str):
            return None
        s = debug_url.strip()
        try:
            qs = parse_qs(urlparse(s).query)
            for key in ('execute_id', 'executeId'):
                vals = qs.get(key)
                if vals and vals[0]:
                    return str(vals[0]).strip()
        except Exception:
            pass
        m = re.search(r'execute_id=(\d+)', s, re.I)
        if m:
            return m.group(1)
        return None

    @staticmethod
    def _extract_execute_id_from_run_response(data):
        """解析 POST /v1/workflow/run 在 is_async=true 时返回的 execute_id。"""
        if data is None:
            return None, ''
        if isinstance(data, dict):
            eid = data.get('execute_id') or data.get('executeId')
            dbg = data.get('debug_url') or ''
            if eid:
                return str(eid).strip(), dbg
            return None, dbg
        if isinstance(data, str):
            s = data.strip()
            if not s:
                return None, ''
            try:
                parsed = json.loads(s)
                return CozeAPI._extract_execute_id_from_run_response(parsed)
            except Exception:
                return None, ''
        return None, ''

    @staticmethod
    def _parse_history_output_body(history_row):
        """run_histories 单条记录中 output 字段常为 JSON 字符串，转为与同步 data 相同解析结构。"""
        if not history_row:
            return None
        out_raw = history_row.get('output')
        if out_raw is None:
            return None
        if isinstance(out_raw, dict):
            return out_raw
        if not isinstance(out_raw, str):
            return out_raw
        s = out_raw.strip()
        if not s:
            return None
        if (s.startswith('{') and s.endswith('}')) or (s.startswith('[') and s.endswith(']')):
            try:
                return json.loads(s)
            except Exception:
                return out_raw
        return out_raw

    def _get_workflow_run_history(self, workflow_id, execute_id):
        url = f'{self.base_url}/v1/workflows/{workflow_id}/run_histories/{execute_id}'
        try:
            r = requests.get(url, headers=self.headers, timeout=_coze_history_get_timeout())
        except Exception as e:
            return None, f'查询执行状态请求异常: {e}'
        if r.status_code != 200:
            return None, f'查询执行状态失败: {r.status_code} - {r.text}'
        try:
            j = r.json()
        except Exception as e:
            return None, f'解析执行状态失败: {e}'
        if j.get('code', 0) != 0:
            return None, j.get('msg', 'unknown')
        rows = j.get('data')
        if rows is None:
            return None, '执行历史为空'
        if isinstance(rows, dict):
            rows = rows.get('items') or rows.get('histories') or rows.get('list')
        if not isinstance(rows, list) or len(rows) == 0:
            return None, '执行历史格式异常'
        return rows[0], None

    def _poll_workflow_history_until_terminal(self, workflow_id, execute_id, initial_debug_url=''):
        deadline = time.monotonic() + _coze_async_max_wait()
        interval = _coze_poll_interval()
        last_debug = (initial_debug_url or '').strip()
        while time.monotonic() < deadline:
            hist, err = self._get_workflow_run_history(workflow_id, execute_id)
            if err:
                return {'ok': False, 'error': err, 'debug_url': last_debug}
            last_debug = (hist.get('debug_url') or '').strip() or last_debug
            st = str(hist.get('execute_status') or '').strip().lower()
            if st == 'fail':
                msg = hist.get('error_message') or '工作流执行失败'
                return {'ok': False, 'error': msg, 'debug_url': last_debug}
            if st == 'success':
                return {'ok': True, 'history': hist, 'debug_url': last_debug}
            time.sleep(interval)
        return {
            'ok': False,
            'error': f'异步工作流等待超时（已超过 {_coze_async_max_wait()} 秒）',
            'debug_url': last_debug,
        }

    def _workflow_run_async_and_poll(self, workflow_id, parameters):
        """
        is_async 启动工作流并轮询 run_histories，直至 Success / Fail 或总超时。
        适用于长耗时任务（官方异步模式工作流整体可达约 24 小时）。
        """
        url = f'{self.base_url}/v1/workflow/run'
        payload = {
            'workflow_id': str(workflow_id),
            'parameters': parameters,
            'is_async': True,
        }
        bot_id = (getattr(settings, 'COZE_WORKFLOW_BOT_ID', None) or '').strip()
        if bot_id:
            payload['bot_id'] = bot_id
        try:
            response = requests.post(
                url, headers=self.headers, json=payload, timeout=_coze_start_workflow_timeout()
            )
        except Exception as e:
            return {'ok': False, 'error': f'工作流启动请求异常: {str(e)}', 'debug_url': ''}
        if response.status_code != 200:
            return {
                'ok': False,
                'error': f'Coze工作流调用失败: {response.status_code} - {response.text}',
                'debug_url': '',
            }
        try:
            envelope = response.json()
        except Exception as e:
            return {'ok': False, 'error': f'解析启动响应失败: {e}', 'debug_url': ''}
        debug_url = (envelope.get('debug_url') or '').strip()
        if envelope.get('code', 0) != 0:
            err = f"Coze工作流返回错误: {envelope.get('msg', 'unknown')}"
            if debug_url:
                err += f' 调试页: {debug_url}'
            return {'ok': False, 'error': err, 'debug_url': debug_url}
        inner = envelope.get('data')
        execute_id, dbg2 = self._extract_execute_id_from_run_response(inner)
        debug_url = debug_url or (dbg2 or '').strip()
        if not execute_id:
            teid = envelope.get('execute_id') or envelope.get('executeId')
            if teid:
                execute_id = str(teid).strip()
        if not execute_id:
            execute_id = CozeAPI._execute_id_from_debug_url(debug_url)
        if not execute_id:
            err = (
                '无法在响应中解析 execute_id（若接口不支持异步，请在 settings 中设置 '
                'COZE_WORKFLOW_USE_ASYNC = False）'
            )
            if debug_url:
                err += f' 调试页: {debug_url}'
            return {'ok': False, 'error': err, 'debug_url': debug_url}
        return self._poll_workflow_history_until_terminal(workflow_id, execute_id, debug_url)

    def run_copy_workflow(
        self,
        workflow_id,
        *,
        customer: str,
        question: str,
        dimensions: str = '',
        scene: str = '',
        concerns: str = '',
        directions: str = '',
        content_optimization: str = '',
        focus: str = '',
        corpus_content: str = '',
        business_product: str = '',
        knowledge_base_id=None,
    ):
        """
        调用工作流生成文档，并尝试返回生成文档URL与名称。

        与 CustomerQuestion 及 Coze 画布变量一一对应：
        - customer  <- 客户名称
        - question  <- 问法示例 (question_text)
        - dimensions  <- 涉及维度 (scope_dimension)
        - Scene  <- 场景/客群类型 (scene_customer_type)
        - concerns  <- 客户痛点/关注点 (customer_pain_focus)
        - directions  <- 客户寻找方向 (customer_search_direction)
        - content_optimization  <- 语料内容优化目标 (corpus_optimization_goal)
        - focus  <- 内容侧重方向 (content_emphasis)
        - Corpus_content  <- 语料内容撰写维度 (corpus_writing_dimension)
        - business_product  <- 业务/产品 (可选，工作流可引用)
        另附 target_knowledge_base_* 供写入知识库。
        """
        if not workflow_id:
            return {'ok': False, 'error': 'workflow_id 为空'}

        api_path = '/v1/workflow/run'
        url = f'{self.base_url}{api_path}'

        customer = (customer or '').strip()
        question = (question or '').strip()

        parameters = {
            'customer': customer,
            'question': question,
            'dimensions': (dimensions or '').strip(),
            'Scene': (scene or '').strip(),
            'concerns': (concerns or '').strip(),
            'directions': (directions or '').strip(),
            'content_optimization': (content_optimization or '').strip(),
            'focus': (focus or '').strip(),
            'Corpus_content': (corpus_content or '').strip(),
            'business_product': (business_product or '').strip(),
            # 写入客户同名知识库（非画布 {{}} 变量名，由接口使用）
            'client_name': customer,
            'target_knowledge_base_name': customer,
            'target_knowledge_base_names': [customer] if customer else [],
        }
        if knowledge_base_id is not None and knowledge_base_id != '':
            parameters['target_knowledge_base_id'] = knowledge_base_id
            parameters['target_knowledge_base_ids'] = [knowledge_base_id]

        payload = {
            'workflow_id': str(workflow_id),
            'parameters': parameters,
        }
        bot_id = (getattr(settings, 'COZE_WORKFLOW_BOT_ID', None) or '').strip()
        if bot_id:
            payload['bot_id'] = bot_id

        use_async = getattr(settings, 'COZE_WORKFLOW_USE_ASYNC', True)
        if use_async:
            try:
                poll = self._workflow_run_async_and_poll(workflow_id, parameters)
                if not poll.get('ok'):
                    err = poll.get('error', '工作流失败')
                    du = poll.get('debug_url', '')
                    if du and '调试页' not in err:
                        err = f'{err} 调试页: {du}'
                    return {'ok': False, 'error': err}
                hist = poll['history']
                debug_url = poll.get('debug_url') or hist.get('debug_url', '')
                body = self._parse_history_output_body(hist)
                file_url, file_name = self._extract_file_from_workflow_payload(body)
                if not file_url:
                    err = '工作流执行成功但未找到可下载的 http(s) 链接（请检查结束节点或输出中是否含文件 URL）'
                    if debug_url:
                        err += f' 调试页: {debug_url}'
                    return {'ok': False, 'error': err, 'raw': body, 'debug_url': debug_url}
                if not file_name:
                    file_name = safe_copy_filename_from_topic(question)
                return {
                    'ok': True,
                    'file_url': file_url,
                    'file_name': file_name,
                    'raw': body,
                    'debug_url': debug_url,
                }
            except Exception as e:
                return {'ok': False, 'error': f'工作流请求异常: {str(e)}'}

        try:
            # 同步整次等待；超时见 settings.COZE_LONG_HTTP_TIMEOUT
            response = requests.post(
                url, headers=self.headers, json=payload, timeout=_coze_long_timeout()
            )
            if response.status_code != 200:
                return {'ok': False, 'error': f'Coze工作流调用失败: {response.status_code} - {response.text}'}

            data = response.json()
            debug_url = data.get('debug_url') or ''
            if data.get('code', 0) != 0:
                err = f"Coze工作流返回错误: {data.get('msg', 'unknown')}"
                if debug_url:
                    err += f' 调试页: {debug_url}'
                return {'ok': False, 'error': err}

            body = data.get('data')
            file_url, file_name = self._extract_file_from_workflow_payload(body)
            if not file_url:
                err = '工作流执行成功但未找到可下载的 http(s) 链接（请检查结束节点或输出中是否含文件 URL）'
                if debug_url:
                    err += f' 调试页: {debug_url}'
                return {'ok': False, 'error': err, 'raw': body, 'debug_url': debug_url}

            if not file_name:
                file_name = safe_copy_filename_from_topic(question)

            return {
                'ok': True,
                'file_url': file_url,
                'file_name': file_name,
                'raw': body,
                'debug_url': debug_url,
            }
        except Exception as e:
            return {'ok': False, 'error': f'工作流请求异常: {str(e)}'}

    def run_video_generation_workflow(
        self,
        workflow_id,
        *,
        name,
        title,
        yewu,
        can_kao_tu,
        text,
        time_value=5,
        api_token_mi=None,
        api_token_su=None,
    ):
        """
        视频产出工作流：开始节点参数字段 name、title、yewu、can_kao_tu、text、
        time、api_token_mi、api_token_su。
        can_kao_tu 一般为参考图地址列表的 JSON 字符串。
        """
        if not workflow_id:
            return {'ok': False, 'error': 'workflow_id 为空'}
        api_token_mi = (
            api_token_mi
            or getattr(settings, 'COZE_VIDEO_API_TOKEN_MI', None)
            or 'd7ad5e78-83fb-4646-be65-e2cf436f0865'
        )
        api_token_su = (
            api_token_su
            or getattr(settings, 'COZE_VIDEO_API_TOKEN_SU', None)
            or '81430780-6ae3-49ef-a926-feebb33ef2d8'
        )
        parameters = {
            'name': name or '',
            'title': title or '',
            'yewu': yewu or '',
            'can_kao_tu': can_kao_tu or '[]',
            'text': text or '',
            'time': int(time_value) if time_value is not None else 5,
            'api_token_mi': str(api_token_mi).strip(),
            'api_token_su': str(api_token_su).strip(),
        }
        url = f'{self.base_url}/v1/workflow/run'
        payload = {
            'workflow_id': str(workflow_id),
            'parameters': parameters,
        }
        bot_id = (getattr(settings, 'COZE_WORKFLOW_BOT_ID', None) or '').strip()
        if bot_id:
            payload['bot_id'] = bot_id

        use_async = getattr(settings, 'COZE_WORKFLOW_USE_ASYNC', True)
        if use_async:
            try:
                poll = self._workflow_run_async_and_poll(workflow_id, parameters)
                if not poll.get('ok'):
                    err = poll.get('error', '工作流失败')
                    du = poll.get('debug_url', '')
                    if du and '调试页' not in err:
                        err = f'{err} 调试页: {du}'
                    return {'ok': False, 'error': err}
                hist = poll['history']
                debug_url = poll.get('debug_url') or hist.get('debug_url', '')
                body = self._parse_history_output_body(hist)
                file_url, file_name = self._extract_last_http_url_from_workflow_payload(body)
                if not file_url:
                    file_url, file_name = self._extract_file_from_workflow_payload(body)
                if not file_url:
                    err = '工作流执行成功但未解析到 http(s) 结果链接（请检查结束节点输出或原始 JSON 中是否含 URL）'
                    if debug_url:
                        err += f' 调试页: {debug_url}'
                    return {'ok': False, 'error': err, 'raw': body, 'debug_url': debug_url}
                if (not file_name) and file_url and CozeAPI._is_video_url(file_url):
                    file_name = f'{_INVALID_FILENAME_CHARS.sub("_", (title or "video")[:80]) or "out"}.mp4'
                return {
                    'ok': True,
                    'file_url': file_url,
                    'file_name': file_name,
                    'is_direct_video': bool(file_url and CozeAPI._is_video_url(file_url)),
                    'raw': body,
                    'debug_url': debug_url,
                }
            except Exception as e:
                return {'ok': False, 'error': f'工作流请求异常: {str(e)}'}

        try:
            response = requests.post(
                url, headers=self.headers, json=payload, timeout=_coze_long_timeout()
            )
            if response.status_code != 200:
                return {'ok': False, 'error': f'Coze工作流调用失败: {response.status_code} - {response.text}'}
            data = response.json()
            debug_url = data.get('debug_url') or ''
            if data.get('code', 0) != 0:
                err = f"Coze工作流返回错误: {data.get('msg', 'unknown')}"
                if debug_url:
                    err += f' 调试页: {debug_url}'
                return {'ok': False, 'error': err}
            body = data.get('data')
            file_url, file_name = self._extract_last_http_url_from_workflow_payload(body)
            if not file_url:
                file_url, file_name = self._extract_file_from_workflow_payload(body)
            if not file_url:
                err = '工作流执行成功但未解析到 http(s) 结果链接（请检查结束节点输出或原始 JSON 中是否含 URL）'
                if debug_url:
                    err += f' 调试页: {debug_url}'
                return {'ok': False, 'error': err, 'raw': body, 'debug_url': debug_url}
            if (not file_name) and file_url and CozeAPI._is_video_url(file_url):
                file_name = f'{_INVALID_FILENAME_CHARS.sub("_", (title or "video")[:80]) or "out"}.mp4'
            return {
                'ok': True,
                'file_url': file_url,
                'file_name': file_name,
                'is_direct_video': bool(file_url and CozeAPI._is_video_url(file_url)),
                'raw': body,
                'debug_url': debug_url,
            }
        except Exception as e:
            return {'ok': False, 'error': f'工作流请求异常: {str(e)}'}

    @staticmethod
    def _extract_knowledge_base_id(knowledge_base):
        """从知识库对象中提取可用ID（优先dataset_id）。"""
        if not knowledge_base:
            return None
        return knowledge_base.get('dataset_id') or knowledge_base.get('id')
    
    def create_knowledge_base(self, name, description=""):
        """创建Coze知识库"""
        # 先检查是否已存在同名知识库
        existing_kb = self.get_knowledge_base_by_name(name)
        if existing_kb:
            print(f"知识库 '{name}' 已存在，返回现有知识库")
            # 返回知识库对象，确保包含 id 或 dataset_id
            kb_id = existing_kb.get('dataset_id') or existing_kb.get('id')
            if kb_id:
                return existing_kb
            print(f"警告: 现有知识库缺少ID字段: {existing_kb}")
        
        # 使用正确的API路径
        api_path = "/v1/datasets"
        url = f"{self.base_url}{api_path}"
        print(f"尝试创建知识库: {url}")
        # 注意：这里需要添加space_id参数，否则会失败
        # space_id可以从Coze开放平台获取，这里使用一个示例值
        # 实际使用时需要替换为真实的space_id
        data = {
            "name": name,
            "description": description,
            "space_id": self.space_id,
            "format_type": 0  # 0=文本知识库
        }
        
        try:
            response = requests.post(url, headers=self.headers, json=data, timeout=10)
            print(f"响应状态码: {response.status_code}")
            print(f"响应内容: {response.text[:500]}...")
            
            if response.status_code == 200:
                # 检查响应是否包含错误码
                try:
                    data = response.json()
                    if 'code' in data and data['code'] != 0:
                        print(f"Coze API错误: {data['msg']}")
                        return None
                    # 提取知识库ID
                    if 'data' in data:
                        # Coze API返回的是dataset_id而不是id
                        if 'dataset_id' in data['data']:
                            return {'dataset_id': data['data']['dataset_id']}
                        elif 'id' in data['data']:
                            return {'id': data['data']['id']}
                    return data
                except Exception as e:
                    print(f"解析响应失败: {str(e)}")
                    return None
            elif response.status_code == 401:
                print("Coze API认证失败，请检查API密钥是否正确")
                return None
            else:
                print(f"创建知识库失败: {response.status_code} - {response.text}")
        except Exception as e:
            print(f"请求失败: {str(e)}")
        
        return None
    
    def upload_document(self, knowledge_base_id, file_path, file_name):
        """上传文档到Coze知识库"""
        # 使用正确的API路径
        api_path = "/open_api/knowledge/document/create"
        url = f"{self.base_url}{api_path}"
        print(f"尝试上传文档: {url}")
        
        # 读取文件并转换为Base64
        try:
            with open(file_path, 'rb') as f:
                file_content = f.read()
            file_base64 = base64.b64encode(file_content).decode('utf-8')
            
            # 准备请求数据
            # 显式使用“自动分段与清洗”策略，避免接口按参数缺失报错
            data = {
                "dataset_id": knowledge_base_id,  # 使用dataset_id而不是knowledge_base_id
                "format_type": 0,  # 0=文本知识库
                "document_bases": [
                    {
                        "name": file_name,
                        "source_info": {
                            "file_base64": file_base64,
                            "file_type": os.path.splitext(file_name)[1][1:],  # 提取文件扩展名
                            "document_source": 0  # 0=本地文件上传
                        }
                    }
                ],
                "chunk_strategy": {
                    "chunk_type": 0
                }
            }
            
            # 发送请求
            response = requests.post(url, headers=self.headers, json=data, timeout=30)
            print(f"响应状态码: {response.status_code}")
            print(f"响应内容: {response.text[:500]}...")
            
            if response.status_code == 200:
                try:
                    response_data = response.json()
                except Exception as e:
                    print(f"解析响应失败: {str(e)}")
                    return None

                if response_data.get('code', 0) != 0:
                    print(f"上传文档失败: code={response_data.get('code')}, msg={response_data.get('msg')}")
                    return None

                return response_data
            elif response.status_code == 401:
                print("Coze API认证失败，请检查API密钥是否正确")
                return None
            else:
                print(f"上传文档失败: {response.status_code} - {response.text}")
        except Exception as e:
            print(f"请求失败: {str(e)}")
        
        return None
    
    def get_knowledge_bases(self):
        """获取所有知识库"""
        # 使用正确的API路径
        api_path = "/v1/datasets"
        url = f"{self.base_url}{api_path}"
        print(f"尝试获取知识库列表: {url}")
        
        try:
            # datasets 列表接口要求带 space_id，否则会报 4000 参数错误
            params = {
                "space_id": self.space_id,
                "page": 1,
                "page_size": 100,
            }
            response = requests.get(url, headers=self.headers, params=params, timeout=10)
            print(f"响应状态码: {response.status_code}")
            print(f"响应内容: {response.text[:1000]}...")
            
            if response.status_code == 200:
                # 检查响应是否包含错误码
                try:
                    data = response.json()
                    print(f"完整响应数据: {data}")  # 打印完整响应
                    
                    # 如果响应中包含 code 字段且不为0，说明有错误
                    if 'code' in data and data['code'] != 0:
                        print(f"Coze API错误: code={data['code']}, msg={data.get('msg', 'Unknown')}")
                        return None
                    
                    # 检查响应格式
                    if 'data' not in data:
                        print(f"Coze API响应格式错误，缺少data字段")
                        print(f"响应的keys: {list(data.keys())}")
                        return None
                    
                    print(f"成功获取知识库列表，data类型: {type(data['data'])}")
                    if isinstance(data['data'], dict):
                        print(f"data是字典，keys: {list(data['data'].keys())}")
                    elif isinstance(data['data'], list):
                        print(f"data是列表，长度: {len(data['data'])}")
                    
                    return data
                except Exception as e:
                    print(f"解析响应失败: {str(e)}")
                    return None
            elif response.status_code == 401:
                print("Coze API认证失败，请检查API密钥是否正确")
                return None
            else:
                print(f"获取知识库列表失败: {response.status_code} - {response.text}")
        except Exception as e:
            print(f"请求失败: {str(e)}")
        
        return None
    
    def get_knowledge_base_by_name(self, name):
        """根据名称获取知识库"""
        print(f"尝试根据名称查找知识库: {name}")
        knowledge_bases = self.get_knowledge_bases()
        if not knowledge_bases:
            print("未获取到知识库列表")
            return None
        
        print(f"获取到知识库响应: {knowledge_bases}")
        
        # 检查data字段的类型
        data = knowledge_bases.get('data', {})
        
        # 处理不同的响应格式
        kb_list = []
        
        if isinstance(data, list):
            # 格式1: {data: [kb1, kb2, ...]}
            kb_list = data
            print(f"识别为列表格式，共 {len(kb_list)} 个知识库")
        elif isinstance(data, dict):
            # Coze datasets接口常见格式: {data: {total_count: x, dataset_list: [...]}}
            if 'dataset_list' in data and isinstance(data['dataset_list'], list):
                kb_list = data['dataset_list']
                print(f"识别为dataset_list格式，共 {len(kb_list)} 个知识库")
            # 检查是否是 {datasets: [...]} 格式
            elif 'datasets' in data and isinstance(data['datasets'], list):
                kb_list = data['datasets']
                print(f"识别为datasets格式，共 {len(kb_list)} 个知识库")
            # 检查是否是 {items: [...]} 格式
            elif 'items' in data and isinstance(data['items'], list):
                kb_list = data['items']
                print(f"识别为items格式，共 {len(kb_list)} 个知识库")
            else:
                # 其他字典格式，打印所有key
                print(f"未识别的字典格式，keys: {list(data.keys())}")
                # 尝试在字典值中查找列表
                for key, value in data.items():
                    if isinstance(value, list):
                        kb_list = value
                        print(f"从key '{key}' 找到知识库列表")
                        break
        
        # 遍历知识库列表进行精确匹配
        print(f"开始遍历知识库列表，查找: '{name}'")
        for kb in kb_list:
            kb_name = kb.get('name', '')
            print(f"  检查: '{kb_name}' (类型: {type(kb_name)})")
            # 使用strip()去除空格，并进行不区分大小写的比较
            if kb_name and kb_name.strip().lower() == name.strip().lower():
                print(f"找到匹配的知识库: {kb}")
                return kb
        
        print(f"未找到名为 '{name}' 的知识库")
        return None

    def ensure_knowledge_base_by_name(self, name, description=""):
        """
        确保指定名称的知识库存在，并返回知识库ID。
        - 已存在：直接返回现有知识库ID
        - 不存在：自动创建后返回新知识库ID
        """
        if not name or not name.strip():
            return None

        normalized_name = name.strip()
        existing_kb = self.get_knowledge_base_by_name(normalized_name)
        if existing_kb:
            knowledge_base_id = self._extract_knowledge_base_id(existing_kb)
            if knowledge_base_id:
                return knowledge_base_id

        new_kb = self.create_knowledge_base(
            normalized_name,
            description or f"{normalized_name}的知识库"
        )
        return self._extract_knowledge_base_id(new_kb)

    def ensure_knowledge_base_by_name_with_action(self, name, description=""):
        """
        确保指定名称的知识库存在，并返回(id, action)：
        - action = reused: 复用已有知识库
        - action = created: 新建知识库
        """
        if not name or not name.strip():
            return None, 'unknown'

        normalized_name = name.strip()
        existing_kb = self.get_knowledge_base_by_name(normalized_name)
        if existing_kb:
            knowledge_base_id = self._extract_knowledge_base_id(existing_kb)
            if knowledge_base_id:
                return knowledge_base_id, 'reused'

        new_kb = self.create_knowledge_base(
            normalized_name,
            description or f"{normalized_name}的知识库"
        )
        knowledge_base_id = self._extract_knowledge_base_id(new_kb)
        if knowledge_base_id:
            return knowledge_base_id, 'created'

        return None, 'unknown'