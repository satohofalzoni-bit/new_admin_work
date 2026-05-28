"""管理员「图片绘制」后台调用 xykjy 聚合接口（密钥见 settings）。"""
from __future__ import annotations

import json
from typing import Any

import requests
from django.conf import settings


class ImageDrawError(Exception):
    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


def _api_base() -> str:
    return getattr(settings, 'XY_API_BASE_URL', 'https://api-i.xykjy.com').rstrip('/')


def generate_openai_image(*, prompt: str, model: str, size: str) -> dict[str, Any]:
    key = (getattr(settings, 'XY_GPT_IMAGE_API_KEY', None) or '').strip()
    if not key:
        raise ImageDrawError('未配置 XY_GPT_IMAGE_API_KEY')
    url = f'{_api_base()}/v1/images/generations'
    headers = {'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'}
    payload = {'model': model, 'prompt': prompt, 'size': size}
    try:
        r = requests.post(url, json=payload, headers=headers, timeout=600)
    except requests.RequestException as exc:
        raise ImageDrawError(f'网络错误：{exc}') from exc
    try:
        data = r.json()
    except json.JSONDecodeError:
        raise ImageDrawError((r.text or '')[:800] or f'HTTP {r.status_code}', status_code=r.status_code)
    if r.status_code >= 400:
        err = data.get('error') if isinstance(data, dict) else None
        msg = err.get('message') if isinstance(err, dict) else None
        if not msg:
            msg = str(data)[:800]
        raise ImageDrawError(msg or f'HTTP {r.status_code}', status_code=r.status_code)
    items = data.get('data') or []
    if not items:
        raise ImageDrawError('接口未返回图片数据')
    first = items[0]
    b64 = first.get('b64_json')
    if not b64:
        raise ImageDrawError('响应中缺少 b64_json')
    return {
        'b64_json': b64,
        'revised_prompt': first.get('revised_prompt'),
        'meta': {
            k: data.get(k)
            for k in ('background', 'output_format', 'quality', 'size', 'usage', 'created')
            if isinstance(data, dict) and k in data
        },
    }


def _extract_gemini_inline(resp: dict) -> tuple[str, str]:
    for cand in resp.get('candidates') or []:
        content = cand.get('content') or {}
        for part in content.get('parts') or []:
            inline = part.get('inlineData') or part.get('inline_data')
            if not inline:
                continue
            mime = inline.get('mimeType') or inline.get('mime_type') or 'image/png'
            raw = inline.get('data')
            if raw:
                return mime, raw
    return '', ''


def generate_gemini_image(
    *,
    prompt: str,
    model: str,
    aspect_ratio: str,
    image_size: str,
    reference_b64: str | None = None,
    reference_mime: str | None = None,
) -> dict[str, Any]:
    key = (getattr(settings, 'XY_GEMINI_IMAGE_API_KEY', None) or '').strip()
    if not key:
        raise ImageDrawError('未配置 XY_GEMINI_IMAGE_API_KEY')
    url = f'{_api_base()}/v1beta/models/{model}:generateContent'
    headers = {'Authorization': f'Bearer {key}', 'Content-Type': 'application/json'}
    parts: list[dict[str, Any]] = [{'text': prompt}]
    if reference_b64:
        parts.append(
            {
                'inlineData': {
                    'mimeType': (reference_mime or 'image/png').strip(),
                    'data': reference_b64.strip(),
                }
            }
        )
    body = {
        'contents': [{'parts': parts}],
        'generationConfig': {
            'responseModalities': ['IMAGE'],
            'imageConfig': {'aspectRatio': aspect_ratio, 'imageSize': image_size},
        },
    }
    try:
        r = requests.post(url, json=body, headers=headers, timeout=600)
    except requests.RequestException as exc:
        raise ImageDrawError(f'网络错误：{exc}') from exc
    try:
        data = r.json()
    except json.JSONDecodeError:
        raise ImageDrawError((r.text or '')[:800] or f'HTTP {r.status_code}', status_code=r.status_code)
    if r.status_code >= 400:
        err = data.get('error') if isinstance(data, dict) else None
        msg = err.get('message') if isinstance(err, dict) else None
        if not msg:
            msg = str(data)[:800]
        raise ImageDrawError(msg or f'HTTP {r.status_code}', status_code=r.status_code)
    mime, b64 = _extract_gemini_inline(data)
    if not b64:
        raise ImageDrawError('Gemini 响应中未找到图片数据')
    return {'b64_json': b64, 'mime_type': mime}
