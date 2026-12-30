"""Validate JSON task arguments at policy and request boundaries."""
import json
import re


def parameters(value):
    if not isinstance(value, dict) or len(value) > 50:
        raise ValueError('运行参数必须是最多 50 项的 JSON 对象。')
    try:
        encoded = json.dumps(value, allow_nan=False)
    except (ValueError, TypeError):
        raise ValueError('运行参数不支持此类型。') from None
    if len(encoded) > 16000:
        raise ValueError('运行参数最多 16 KiB。')
    if any((not re.fullmatch('[A-Za-z][A-Za-z0-9_]{0,63}', k) for k in value)):
        raise ValueError('参数名只允许字母开头的字母、数字与下划线。')
    return value
