"""DeepSeek 生文服务。"""
import io
import os
import re
from datetime import datetime

import requests
from django.conf import settings
from django.core.files.base import ContentFile

EXCEL_FIELD_TO_PROMPT = {
    '决策型问法': 'question',
    '场景/客群类型': 'type',
    '客户痛点/关注点': 'focus',
}

_TEXT_EXTS = frozenset({'txt', 'md', 'markdown', 'csv'})
_DOCX_EXTS = frozenset({'docx'})
_PDF_EXTS = frozenset({'pdf'})


def _ext(name: str) -> str:
    return (os.path.splitext(name or '')[1] or '').lower().lstrip('.')


def extract_text_from_upload(filename: str, raw: bytes) -> str:
    ext = _ext(filename)
    try:
        if ext in _TEXT_EXTS:
            for enc in ('utf-8', 'utf-8-sig', 'gbk', 'gb18030'):
                try:
                    return raw.decode(enc)
                except UnicodeDecodeError:
                    continue
            return raw.decode('utf-8', errors='replace')

        if ext in _DOCX_EXTS:
            from docx import Document

            doc = Document(io.BytesIO(raw))
            parts = [p.text.strip() for p in doc.paragraphs if p.text and p.text.strip()]
            for table in doc.tables:
                for row in table.rows:
                    cells = [c.text.strip() for c in row.cells if c.text and c.text.strip()]
                    if cells:
                        parts.append(' | '.join(cells))
            return '\n'.join(parts)

        if ext in _PDF_EXTS:
            from pypdf import PdfReader

            reader = PdfReader(io.BytesIO(raw))
            parts = []
            for page in reader.pages:
                t = (page.extract_text() or '').strip()
                if t:
                    parts.append(t)
            return '\n\n'.join(parts)

        if ext == 'doc':
            raise ValueError('暂不支持旧版 .doc，请用 Word 另存为 .docx 或转为 pdf/txt')

        raise ValueError(f'暂不支持 .{ext}，请上传 txt/md/csv/docx/pdf')
    except ValueError:
        raise
    except Exception as e:
        raise ValueError(f'无法解析文件「{filename}」：{e}') from e


def extract_text_from_document_file(file_field) -> str:
    path = file_field.path
    name = os.path.basename(file_field.name)
    with open(path, 'rb') as f:
        return extract_text_from_upload(name, f.read())


def _normalize_document_ids(doc_ids) -> list:
    if not doc_ids:
        return []
    out = []
    for x in doc_ids:
        try:
            out.append(int(x))
        except (TypeError, ValueError):
            continue
    return out


def build_kb_sections_from_document_ids(doc_ids) -> list:
    """从 core.Document 读取文本，构建 DeepSeek 知识库块。"""
    from core.models import Document

    ids = _normalize_document_ids(doc_ids)
    if not ids:
        return []

    docs = list(Document.objects.filter(id__in=ids))
    max_kb = int(getattr(settings, 'DEEPSEEK_KB_MAX_CHARS', 80000) or 80000)
    per_doc = max(8000, max_kb // max(len(docs), 1))
    sections = []
    for doc in docs:
        name = doc.document_display_name or f'文档{doc.id}'
        try:
            if not doc.file or not os.path.exists(doc.file.path):
                raise ValueError('文件不存在')
            content = extract_text_from_document_file(doc.file)
        except Exception as e:
            content = f'（无法读取文档「{name}」：{e}）'
        sections.append({'name': name, 'content': content, 'max_chars': per_doc})
    return sections


def _truncate_kb(text: str, max_chars: int) -> str:
    if not text or len(text) <= max_chars:
        return text or ''
    return text[:max_chars] + '\n\n…（知识库内容已截断）'


def map_row_to_prompt_fields(row_data: dict) -> dict:
    out = {}
    for excel_key, prompt_key in EXCEL_FIELD_TO_PROMPT.items():
        val = row_data.get(excel_key)
        if val is not None and str(val).strip() != '':
            out[prompt_key] = str(val).strip()
    return out


def format_row_content_for_prompt(row_data: dict) -> str:
    """将 Excel 行全部非空列格式化为 DeepSeek 提示词块。"""
    if not row_data:
        return ''
    lines = []
    for key, val in row_data.items():
        if val is None:
            continue
        text = str(val).strip()
        if text:
            lines.append(f'【{key}】\n{text}')
    return '\n\n'.join(lines)


def build_deepseek_messages(
    row_data: dict,
    kb_sections: list = None,
    prompt_content: str = None,
    selected_columns: list = None,
) -> list:
    row_block = format_row_content_for_prompt(row_data)
    kb_sections = kb_sections or []
    kb_parts = []
    for sec in kb_sections:
        name = sec.get('name') or '未命名'
        body = _truncate_kb(sec.get('content') or '', sec.get('max_chars') or 120000)
        if body.strip():
            kb_parts.append(f'### {name}\n{body}')
    kb_block = '\n\n'.join(kb_parts) if kb_parts else '（未选择知识库文档）'

    cols = [str(c) for c in (selected_columns or list(row_data.keys())) if c]
    cols_label = '、'.join(cols) if cols else '（无）'
    prompt_block = (
        str(prompt_content).strip()
        if prompt_content and str(prompt_content).strip()
        else '（未选择附加提示词）'
    )

    user_content = f"""请根据以下「已选 Excel 字段」「参考知识库」与「提示词要求」，撰写一篇结构完整、可直接发布的文章（含标题与正文，语言专业、有说服力）。

【已选 Excel 字段】
{cols_label}

【字段内容】
{row_block or '（无有效数据）'}

【参考知识库】
{kb_block}

【提示词要求】
{prompt_block}

要求：
1. 紧密结合上述已选字段、知识库内容与提示词要求，不要编造与知识库明显矛盾的事实。
2. 文章需有清晰标题与分段小标题，**正文总字数严格控制在 2000–3000 字（汉字计）**，不得少于 2000 字、不得超过 3000 字。
3. 只输出文章正文（含标题），不要输出解释性前后缀。"""

    system_content = (
        '你是资深营销文案与行业内容专家，擅长将业务要点与知识库资料融合成高质量文章。'
    )

    return [
        {'role': 'system', 'content': system_content},
        {'role': 'user', 'content': user_content},
    ]


def call_deepseek_chat(messages: list) -> str:
    api_key = (getattr(settings, 'DEEPSEEK_API_KEY', None) or '').strip()
    if not api_key:
        raise ValueError('未配置 DEEPSEEK_API_KEY，请在 .env 中设置 DeepSeek API Key')

    base = (getattr(settings, 'DEEPSEEK_API_BASE', None) or 'https://api.deepseek.com').rstrip('/')
    model = (getattr(settings, 'DEEPSEEK_MODEL', None) or 'deepseek-chat').strip()
    url = f'{base}/v1/chat/completions'
    headers = {
        'Authorization': f'Bearer {api_key}',
        'Content-Type': 'application/json',
    }
    payload = {
        'model': model,
        'messages': messages,
        'temperature': 0.7,
        'stream': False,
    }
    timeout = int(getattr(settings, 'DEEPSEEK_TIMEOUT', 600) or 600)

    r = requests.post(url, headers=headers, json=payload, timeout=timeout)
    try:
        data = r.json()
    except ValueError:
        raise RuntimeError(f'DeepSeek 返回非 JSON（HTTP {r.status_code}）: {(r.text or "")[:500]}') from None

    if not r.ok:
        err = data.get('error') if isinstance(data.get('error'), dict) else {}
        msg = err.get('message') or data.get('message') or r.text[:500]
        if r.status_code == 402 or 'insufficient balance' in str(msg).lower():
            raise RuntimeError(
                'DeepSeek 账户余额不足（HTTP 402）。请登录 https://platform.deepseek.com 充值，'
                '或在 .env 中更换有余额的 DEEPSEEK_API_KEY 后重启服务。'
            )
        if r.status_code == 401:
            raise RuntimeError(
                'DeepSeek API Key 无效或未授权（HTTP 401）。请检查 .env 中的 DEEPSEEK_API_KEY 是否正确。'
            )
        raise RuntimeError(f'DeepSeek API 错误（HTTP {r.status_code}）: {msg}')

    choices = data.get('choices') or []
    if not choices:
        raise RuntimeError('DeepSeek 未返回 choices')
    message = choices[0].get('message') or {}
    content = (message.get('content') or '').strip()
    if not content:
        raise RuntimeError('DeepSeek 返回内容为空')
    return content


def article_text_to_docx_bytes(article_text: str) -> bytes:
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    style = doc.styles['Normal']
    style.font.name = '宋体'
    style.font.size = Pt(12)

    lines = article_text.replace('\r\n', '\n').split('\n')
    for i, line in enumerate(lines):
        text = line.rstrip()
        if not text:
            continue
        if i == 0 and len(text) < 80 and not text.startswith('#'):
            doc.add_heading(text, level=1)
        elif text.startswith('## '):
            doc.add_heading(text[3:].strip(), level=2)
        elif text.startswith('# '):
            doc.add_heading(text[2:].strip(), level=1)
        elif text.startswith('### '):
            doc.add_heading(text[4:].strip(), level=3)
        else:
            doc.add_paragraph(text)

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _safe_filename_part(s: str, max_len: int = 40) -> str:
    s = re.sub(r'[^\w\u4e00-\u9fff\-]+', '_', s or 'article')
    return (s[:max_len] or 'article').strip('_')


def _title_seed_from_row(row_data: dict) -> str:
    fields = map_row_to_prompt_fields(row_data)
    title_seed = fields.get('question') or ''
    if not title_seed:
        for val in row_data.values():
            if val is not None and str(val).strip():
                title_seed = str(val).strip()
                break
    return title_seed


def _resolve_copywriting_prompt(prompt_id, field_type=None):
    from .models import CopywritingPrompt

    if not prompt_id:
        return None, ''
    try:
        obj = CopywritingPrompt.objects.get(id=int(prompt_id))
    except (CopywritingPrompt.DoesNotExist, ValueError, TypeError):
        return None, ''
    if field_type and obj.field_type != field_type:
        raise ValueError(f'请选择「{field_type}」类型的提示词')
    return obj, obj.content or ''


def _generate_article_docx(
    row_data: dict,
    upload_id: int,
    row_number: int,
    kb_sections: list = None,
    prompt_content: str = None,
    selected_columns: list = None,
) -> tuple:
    """生成正文与 docx 字节，返回 (article_text, docx_bytes, filename)。"""
    if not format_row_content_for_prompt(row_data):
        raise ValueError('当前行没有可用的列数据，请至少保留一列有效内容')

    title_seed = _title_seed_from_row(row_data)
    messages = build_deepseek_messages(
        row_data,
        kb_sections=kb_sections,
        prompt_content=prompt_content,
        selected_columns=selected_columns,
    )
    article_text = call_deepseek_chat(messages)
    docx_bytes = article_text_to_docx_bytes(article_text)

    ts = datetime.now().strftime('%Y%m%d_%H%M%S')
    title_part = _safe_filename_part(title_seed or 'article')
    filename = f'deepseek_u{upload_id}_r{row_number}_{title_part}_{ts}.docx'
    return article_text, docx_bytes, filename


def generate_deepseek_docx(
    row_data: dict,
    upload_id: int,
    row_number: int,
    document_ids=None,
    prompt_id=None,
    selected_columns=None,
) -> dict:
    """调用 DeepSeek 生文并保存 docx。返回 { success, message, download_url, filename, article_preview }"""
    from .models import CopywritingPrompt, DeepSeekArticle

    doc_ids = _normalize_document_ids(document_ids)
    kb_sections = build_kb_sections_from_document_ids(doc_ids)
    prompt_obj, prompt_content = _resolve_copywriting_prompt(
        prompt_id,
        field_type=CopywritingPrompt.FIELD_TYPE_ORIGINAL,
    )
    cols = list(selected_columns or row_data.keys())

    try:
        article_text, docx_bytes, filename = _generate_article_docx(
            row_data,
            upload_id,
            row_number,
            kb_sections=kb_sections,
            prompt_content=prompt_content,
            selected_columns=cols,
        )
    except ValueError as e:
        return {'success': False, 'message': str(e)}

    record = DeepSeekArticle(
        excel_upload_id=upload_id,
        row_number=row_number,
        input_data=row_data,
        local_doc_ids=doc_ids,
        prompt=prompt_obj,
        article_text=article_text,
    )
    record.docx_file.save(filename, ContentFile(docx_bytes), save=True)

    return {
        'success': True,
        'message': '',
        'download_url': record.docx_file.url,
        'filename': filename,
        'article_id': record.id,
        'article_preview': article_text[:500] + ('…' if len(article_text) > 500 else ''),
    }


def regenerate_deepseek_docx(article, row_data: dict = None, document_ids=None, prompt_id=None) -> dict:
    """基于已有记录重新生文，覆盖正文与 docx 文件。"""
    from .models import CopywritingPrompt

    row_data = dict(row_data or article.input_data or {})
    upload_id = article.excel_upload_id
    row_number = article.row_number

    if document_ids is None:
        doc_ids = _normalize_document_ids(article.local_doc_ids or [])
    else:
        doc_ids = _normalize_document_ids(document_ids)

    if prompt_id is None and article.prompt_id:
        prompt_id = article.prompt_id

    kb_sections = build_kb_sections_from_document_ids(doc_ids)
    prompt_obj, prompt_content = _resolve_copywriting_prompt(
        prompt_id,
        field_type=CopywritingPrompt.FIELD_TYPE_ORIGINAL,
    )
    cols = list(row_data.keys())

    try:
        article_text, docx_bytes, filename = _generate_article_docx(
            row_data,
            upload_id,
            row_number,
            kb_sections=kb_sections,
            prompt_content=prompt_content,
            selected_columns=cols,
        )
    except ValueError as e:
        return {'success': False, 'message': str(e)}

    if article.docx_file:
        article.docx_file.delete(save=False)

    article.input_data = row_data
    article.local_doc_ids = doc_ids
    article.prompt = prompt_obj
    article.article_text = article_text
    article.status = 'success'
    article.error_message = None
    article.docx_file.save(filename, ContentFile(docx_bytes), save=True)
    article.save()

    return {
        'success': True,
        'message': '',
        'download_url': article.docx_file.url,
        'filename': filename,
        'article_id': article.id,
        'article_preview': article_text[:500] + ('…' if len(article_text) > 500 else ''),
    }
