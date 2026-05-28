import os
import re

from django import template
from django.utils.html import urlize
from django.utils.safestring import mark_safe

register = template.Library()

_ANCHOR_NO_TAB_RE = re.compile(r"<a\s+href=", re.IGNORECASE)


def _anchors_open_new_tab(html: str) -> str:
    return _ANCHOR_NO_TAB_RE.sub(
        '<a target="_blank" rel="noopener noreferrer" href=',
        html,
    )

@register.filter
def get_item(dictionary, key):
    return dictionary.get(key)

@register.filter
def get_attr(obj, attr):
    return getattr(obj, attr, None)


@register.filter
def cq_file_basename(file_field):
    """Uploaded FileField/FileFieldFile：展示文件名（不含路径）。"""
    if not file_field:
        return ''
    name = getattr(file_field, 'name', None)
    if name is None:
        name = str(file_field)
    if not name:
        return ''
    return os.path.basename(str(name).replace('\\', '/'))


@register.filter(needs_autoescape=True)
def cq_urlize_multiline(value, autoescape=True):
    """Split by lines, urlize each line so http(s)://… become links; join with <br>."""
    if value is None:
        return ''
    raw = str(value)
    if not raw.strip():
        return ''
    lines = raw.splitlines()
    parts = [_anchors_open_new_tab(urlize(line, autoescape=autoescape)) for line in lines]
    return mark_safe('<br>\n'.join(parts))