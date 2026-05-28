"""仿写文案：抓取参考链接 + 知识库 → DeepSeek 生成。"""
import html
import re
from datetime import datetime
from urllib.parse import urlparse

import requests
from django.conf import settings
from django.core.files.base import ContentFile

from .deepseek_service import (
    article_text_to_docx_bytes,
    build_kb_sections_from_document_ids,
    call_deepseek_chat,
    _normalize_document_ids,
    _resolve_copywriting_prompt,
    _safe_filename_part,
    _truncate_kb,
)


def _validate_source_url(url: str) -> str:
    url = (url or '').strip()
    if not url:
        raise ValueError('请填写仿写链接')
    parsed = urlparse(url)
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        raise ValueError('仿写链接格式无效，请输入以 http:// 或 https:// 开头的完整 URL')
    return url


def fetch_url_text(url: str, max_chars: int = 30000) -> str:
    headers = {
        'User-Agent': (
            'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
            '(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        ),
    }
    timeout = int(getattr(settings, 'REWRITE_FETCH_TIMEOUT', 30) or 30)
    r = requests.get(url, timeout=timeout, headers=headers)
    r.raise_for_status()
    if r.encoding is None or r.encoding.lower() == 'iso-8859-1':
        r.encoding = r.apparent_encoding or 'utf-8'
    raw = r.text or ''
    raw = re.sub(r'<script[^>]*>[\s\S]*?</script>', '', raw, flags=re.I)
    raw = re.sub(r'<style[^>]*>[\s\S]*?</style>', '', raw, flags=re.I)
    raw = re.sub(r'<[^>]+>', '\n', raw)
    text = html.unescape(raw)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    body = '\n'.join(lines)
    if not body.strip():
        raise ValueError('未能从链接页面提取有效正文，请更换链接或稍后重试')
    if len(body) > max_chars:
        body = body[:max_chars] + '\n\n…（原文已截断）'
    return body


def build_rewrite_messages(
    source_url: str,
    source_text: str,
    kb_sections: list,
    prompt_content: str = None,
) -> list:
    kb_parts = []
    for sec in kb_sections or []:
        name = sec.get('name') or '未命名'
        body = _truncate_kb(sec.get('content') or '', sec.get('max_chars') or 120000)
        if body.strip():
            kb_parts.append(f'### {name}\n{body}')
    kb_block = '\n\n'.join(kb_parts) if kb_parts else '（未选择知识库文档）'

    prompt_block = (
        str(prompt_content).strip()
        if prompt_content and str(prompt_content).strip()
        else '（未选择附加提示词）'
    )

    user_content = f"""请根据下方「仿写链接」对应文章的行文风格，结合「参考知识库」与「提示词要求」，撰写一篇新的仿写文案（含标题与正文）。

【仿写链接】
{source_url or '（无）'}

【仿写参考原文】
{source_text or '（未能提取正文）'}

【参考知识库】
{kb_block}

【提示词要求】
{prompt_block}

要求：
1. 仿写参考原文的篇章结构与表达风格，但内容须基于仿写链接原文、知识库与提示词要求的合理融合，不要照搬原文大段句子。
2. 不得编造与知识库明显矛盾的事实；知识库未覆盖的信息可适度概括，避免虚构细节。
3. 文章需有清晰标题与分段小标题，**正文总字数严格控制在 2000–3000 字（汉字计）**。
4. 只输出文章正文（含标题），不要输出解释性前后缀。"""

    system_content = (
        '你是资深营销文案专家，擅长在保持参考文章风格的前提下，'
        '结合知识库资料与提示词要求完成高质量仿写。'
    )
    return [
        {'role': 'system', 'content': system_content},
        {'role': 'user', 'content': user_content},
    ]


def generate_rewrite_copywriting(
    client_id: int,
    source_url: str,
    document_ids=None,
    prompt_id=None,
    user=None,
) -> dict:
    from .models import CopywritingPrompt, RewriteCopywriting

    url = _validate_source_url(source_url)
    normalized_ids = _normalize_document_ids(document_ids)
    kb_sections = build_kb_sections_from_document_ids(normalized_ids)
    prompt_obj, prompt_content = _resolve_copywriting_prompt(
        prompt_id,
        field_type=CopywritingPrompt.FIELD_TYPE_REWRITE,
    )

    source_text = fetch_url_text(url)
    messages = build_rewrite_messages(
        source_url=url,
        source_text=source_text,
        kb_sections=kb_sections,
        prompt_content=prompt_content,
    )
    article_text = call_deepseek_chat(messages)
    docx_bytes = article_text_to_docx_bytes(article_text)

    ts = datetime.now().strftime('%Y%m%d_%H%M%S')
    title_part = _safe_filename_part(article_text.split('\n')[0][:40] if article_text else 'rewrite')
    filename = f'rewrite_c{client_id}_{title_part}_{ts}.docx'

    record = RewriteCopywriting(
        client_id=client_id,
        source_url=url,
        knowledge_doc_ids=normalized_ids,
        prompt=prompt_obj,
        article_text=article_text,
        created_by=user if getattr(user, 'is_authenticated', False) else None,
    )
    record.docx_file.save(filename, ContentFile(docx_bytes), save=True)

    return {
        'success': True,
        'message': '仿写完成',
        'item_id': record.id,
        'download_url': record.docx_file.url,
        'filename': filename,
        'article_preview': article_text[:500] + ('…' if len(article_text) > 500 else ''),
    }
