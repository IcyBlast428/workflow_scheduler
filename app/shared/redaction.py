"""Apply the same credential filters to evidence, code reviews and failure reports."""
import re

_MASK = '［已脱敏］'
_SECRET_KEY = re.compile(
    r'''(?ix)(?:(?<![\w.-])[\w.-]{0,80}(?:password|passwd|pwd|secret|token|api[_-]?key|private[_-]?key|
    access[_-]?key|authorization|cookie|credential|connection[_-]?string|dsn)|
    密码|密钥|令牌)["']?\s*(?:[:=]|\s+--?\s*|\s+(?=["']))'''
)
_URI = re.compile(r'(?i)\b(?:[a-z][\w+.-]*://[^\s\'"<>]+|jdbc:[^\s\'"<>]+)')
_AUTH = re.compile(r'(?i)\b(?:Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+')
_TOKEN = re.compile(r'\b(?:eyJ[\w-]+\.[\w-]+\.[\w-]+|(?:sk-|glpat-|gh[pousr]_)[\w-]{8,})\b')
_PEM = re.compile(r'-----BEGIN [^-\r\n]*PRIVATE KEY-----[\s\S]*?(?:-----END [^-\r\n]*PRIVATE KEY-----|\Z)')
_KEY_BODY = re.compile(r'^\s*[+\- ]?\s*[a-zA-Z0-9+/]{48,}={0,2}\s*$')
_MULTILINE_SECRET = re.compile(r'''(?:[:=]\s*(?:[\[(\\|>]|"""|\x27\x27\x27)?|-----BEGIN .*PRIVATE KEY-----)\s*$''')


def redact_text(text):
    """Drop complete credential-bearing lines before excerpting logs, diff or questions."""
    text = _PEM.sub(_MASK, str(text or ''))
    lines = []
    for line in text.splitlines():
        if _SECRET_KEY.search(line) or _KEY_BODY.fullmatch(line) or re.search(
                r'(?i)(?:^|\s)--?(?:password|token|secret|api-key)\s+\S', line):
            lines.append(_MASK)
            if _MULTILINE_SECRET.search(line):
                # Continuation syntax varies across logs, YAML and Python. Drop the remainder of this excerpt.
                break
        else:
            lines.append(_TOKEN.sub(_MASK, _AUTH.sub(_MASK, _URI.sub(_MASK, line))))
    return '\n'.join(lines).strip()


def redact_excerpt(lines, start, end):
    """An excerpt may start inside a private key or multiline credential literal."""
    prefix = ''.join(lines[:start])
    if prefix.rfind('-----BEGIN ') > prefix.rfind('-----END ') or any(
            _SECRET_KEY.search(line) and _MULTILINE_SECRET.search(line)
            for line in lines[max(0, start - 8):start]):
        return '［可能包含多行凭据，本片段已省略］'
    return redact_text(''.join(lines[start:end]))
