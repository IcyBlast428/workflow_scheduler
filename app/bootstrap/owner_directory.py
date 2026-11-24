"""Read task owner choices and notification recipients from the business directory."""

from collections import Counter
from email.errors import HeaderParseError
from email.headerregistry import Address
import hashlib
import hmac
import json
import logging
import os
import re

from app.common.database import NewDB


logger = logging.getLogger(__name__)
OWNER_MAIL_FIELDS = ('owner_email_on_success', 'owner_email_on_failure')
_OWNER_ID = re.compile(r'[0-9a-f]{64}')
_CONTACT_SQL = (
    'SELECT cnname, email FROM immp_cfg_user_mail_sms '
    'WHERE cnname IS NOT NULL AND email IS NOT NULL'
)


class OwnerDirectoryUnavailable(RuntimeError):
    pass


def _connection_id():
    return os.environ.get('WFS_OWNER_DIRECTORY_DB_ID', '').strip()


def _address(value):
    try:
        address = Address(addr_spec=str(value or '').strip())
    except (HeaderParseError, ValueError, IndexError):
        return None
    if not address.username or not address.domain:
        return None
    return Address(username=address.username, domain=address.domain.lower()).addr_spec


def _entries(connection_id):
    key = os.environ.get('WFS_CONNECTIONS_KEY') or os.environ.get('WFS_SECRET_KEY')
    if not key:
        raise OwnerDirectoryUnavailable('负责人名录缺少平台密钥。')
    try:
        with NewDB(connection_id) as db:
            if db.dialect not in {'mysql', 'postgresql'}:
                raise ValueError('unsupported owner directory database family')
            rows = db.query(_CONTACT_SQL)
    except Exception as exc:
        logger.warning('Owner directory query failed (%s)', type(exc).__name__)
        raise OwnerDirectoryUnavailable('负责人名录暂不可用，请检查生产库连接配置。') from None

    entries = {}
    for raw_name, raw_email in rows:
        name = str(raw_name or '').strip()
        email = _address(raw_email)
        if not name or not email:
            continue
        # Only cnname and email are guaranteed. An address change invalidates the
        # selection rather than redirecting output to a different mailbox.
        identity = json.dumps(['wfs:owner-directory:v1', connection_id, name, email], ensure_ascii=False)
        identifier = hmac.digest(key.encode(), identity.encode(), hashlib.sha256).hex()
        entries[identifier] = (name, email)
    return entries


def owner_options():
    connection_id = _connection_id()
    if not connection_id:
        return {'configured': False, 'items': []}

    entries = _entries(connection_id)
    counts = Counter(name for name, _ in entries.values())
    items = []
    for identifier, (name, email) in sorted(entries.items(), key=lambda item: item[1]):
        label = name
        if counts[name] > 1:
            local, domain = email.rsplit('@', 1)
            label = f'{name}（{local[0]}***@{domain[0]}*** · {identifier[:6]}）'
        items.append({'id': identifier, 'name': name, 'label': label})
    return {'configured': True, 'items': items}


def _validated_ids(value):
    if not isinstance(value, list) or any(
        not isinstance(item, str) or not _OWNER_ID.fullmatch(item) for item in value
    ):
        raise ValueError('请从负责人名录选择人员。')
    return list(dict.fromkeys(value))


def _require_entries():
    connection_id = _connection_id()
    if not connection_id:
        raise OwnerDirectoryUnavailable('请先配置负责人名录的数据库连接。')
    return _entries(connection_id)


def resolve_owner_emails(owner_ids):
    identifiers = _validated_ids(owner_ids)
    if not identifiers:
        return []
    entries = _require_entries()
    return list(dict.fromkeys(entries[item][1] for item in identifiers if item in entries))


def normalize_owner_settings(form, previous, *, allow_legacy_owner):
    """Validate choices and keep existing free-text names readable during upgrade."""
    previous = previous if isinstance(previous, dict) else {}
    previous_ids = previous.get('owner_ids', [])
    identifiers = _validated_ids(form.get('owner_ids', previous_ids))
    for field in OWNER_MAIL_FIELDS:
        enabled = form.get(field, previous.get(field, False))
        if not isinstance(enabled, bool):
            raise ValueError('邮件通知开关必须为布尔值。')
        form[field] = enabled
    if not identifiers and any(form[field] for field in OWNER_MAIL_FIELDS):
        raise ValueError('开启邮件通知前，请先选择负责人。')

    enabling_mail = any(form[field] and not previous.get(field, False) for field in OWNER_MAIL_FIELDS)
    previous_owner = previous.get('owner') or ''
    if identifiers and (identifiers != previous_ids or enabling_mail):
        entries = _require_entries()
        if any(item not in entries for item in identifiers):
            raise ValueError('有负责人已不在名录中，请重新选择。')
        owner = '、'.join(entries[item][0] for item in identifiers)
    elif identifiers:
        owner = previous_owner
    elif allow_legacy_owner:
        owner = str(form.get('owner', '' if previous_ids else previous_owner) or '')
        if len(owner) > 200:
            raise ValueError('负责人过长。')
    elif previous_ids:
        owner = ''
    else:
        if form.get('owner', previous_owner) != previous_owner:
            raise ValueError('请从负责人名录选择人员。')
        owner = previous_owner
    form.update(owner=owner, owner_ids=identifiers)
