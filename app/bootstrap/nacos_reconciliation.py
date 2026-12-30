"""Durable receipts for a Nacos CAS followed by a local database registration."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import uuid

from app.bootstrap import connection_settings, nacos_bindings, nacos_config, nacos_connections, platform_config
from app.bootstrap.timebase import business_now
from app.bootstrap.recovery_files import sync_directory
from app.common.nacos import Nacos, NacosConflict, NacosDocumentMissing, NacosError, NacosInvalidDocument


class ReconciliationUnavailable(RuntimeError):
    pass


def _directory():
    from app.bootstrap.global_vars import DATA_DIR
    root = Path(os.environ.get('WFS_DATA_DIR', DATA_DIR)) / 'nacos-reconciliation'
    if root.is_symlink():
        raise ValueError('Nacos 对账目录无效。')
    return root


def _stamp():
    return business_now().isoformat(sep=' ', timespec='seconds')


def _path(identifier):
    if not isinstance(identifier, str) or not re.fullmatch(r'[0-9a-f]{64}', identifier):
        raise ValueError('Nacos 对账编号无效。')
    return _directory() / (identifier + '.enc')


def _read(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 131072:
        raise ValueError('Nacos 对账记录无法读取。')
    try:
        item = json.loads(connection_settings._cipher('nacos-reconciliation').decrypt(path.read_bytes()))
        public = _public(item)
        if (item['id'] != path.stem or item['status'] not in ('pending','confirmed','closed')
                or not all(isinstance(value, str) for key, value in public.items()
                           if key not in ('base_revision','can_close'))
                or (item['status'] == 'pending' and not isinstance(item.get('options'), dict))):
            raise ValueError()
        return item
    except Exception as exc:
        raise ValueError('Nacos 对账记录无法解密，请核对原加密密钥。') from exc


def _write(item):
    # The intent is durable before the first network write. It contains local
    # options and binding information; DB credentials are re-read on recovery.
    path = _path(item['id'])
    if not path.parent.exists():
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        sync_directory(path.parent.parent)
    temp = path.with_suffix('.' + uuid.uuid4().hex + '.tmp')
    data = connection_settings._cipher('nacos-reconciliation').encrypt(json.dumps(item).encode())
    try:
        with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        from app.bootstrap.recovery_files import replace_recovery
        replace_recovery(temp, path)
        sync_directory(path.parent)
    finally:
        temp.unlink(missing_ok=True)


def _public(item):
    return {key: item[key] for key in (
        'id', 'change_id', 'kind', 'connection', 'name', 'base_revision', 'target_md5', 'remote_md5',
        'status', 'message', 'created_at', 'checked_at', 'confirmed_at', 'can_close')}


def listing():
    rows, unreadable = [], 0
    try:
        for path in _directory().iterdir():
            if path.suffix != '.enc':
                continue
            try:
                rows.append(_public(_read(path)))
            except (ValueError, OSError):
                unreadable += 1
    except FileNotFoundError:
        pass  # The directory is created lazily on the first publication.
    rows.sort(key=lambda row: row['created_at'], reverse=True)
    return dict(items=sorted(rows, key=lambda row: row['status'] != 'pending'), unreadable_count=unreadable)


def _current(kind, name):
    return platform_config.saved() if kind == 'platform' else connection_settings.profiles().get(name, {})


def _save(kind, profile, expected):
    if kind == 'platform':
        return platform_config.save(profile)
    return connection_settings.save(profile, expected=expected)


def _signature(value):
    raw = json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(',', ':')).encode()
    return hmac.new(connection_settings._key('nacos-reconciliation'), raw, hashlib.sha256).hexdigest()


def _confirmed(item):
    item.update(status='confirmed', can_close=False, message='远端配置与本地登记已核对。',
                checked_at=_stamp(), remote_md5=item['target_md5'])
    item['confirmed_at'] = item['checked_at']
    item.pop('options', None)
    _write(item)


def publish(kind, profile, session, expected):
    binding = profile['nacos']
    values = {key: profile[key] for key in nacos_bindings.DEFAULT_FIELDS if key in profile}
    document = nacos_bindings.merge(binding, session['document'], values)
    _, target = Nacos.encode_document(document)
    name = 'platform' if kind == 'platform' else profile['id']
    identifier = hashlib.sha256((kind + ':' + name).encode()).hexdigest()
    path = _path(identifier)
    with nacos_config.edit_lock():
        nacos_connections.check_context(session)
        previous = _read(path) if path.exists() or path.is_symlink() else {}
        if previous.get('status') == 'pending':
            raise NacosConflict('此连接有待核对的写入，请到「数据库连接 → Nacos 连接」重新核对。')
        current = _current(kind, name)
        if current != expected or current.get('revision', 0) != profile['revision']:
            raise NacosConflict('本地连接版本已变化，请刷新后重试。')
        item = dict(id=identifier, change_id=uuid.uuid4().hex, kind=kind, connection=name,
                    name=profile.get('name') or name, status='pending', base_revision=profile['revision'],
                    token=session['token'], target_md5=target, remote_md5=profile['nacos_md5'],
                    base_signature=_signature(current),
                    platform_signature=_signature(platform_config.active()) if kind == 'business' else '',
                    options={k: v for k, v in profile.items() if k not in nacos_bindings.DEFAULT_FIELDS},
                    created_at=_stamp(), checked_at='', confirmed_at=previous.get('confirmed_at', ''),
                    can_close=False, message='写入结果待核对。')
        _write(item)
        try:
            session['client'].publish_document(binding, document, profile['nacos_md5'])
        except NacosError as exc:
            raise type(exc)(str(exc) + ' 可在「数据库连接 → Nacos 连接」核对本次写入。') from None
        try:
            item.update(remote_md5=target, checked_at=_stamp(), message='远端已确认写入，等待核对本地登记。')
            _write(item)
            result = _save(kind, {**profile, 'nacos_md5': target}, current)
            _confirmed(item)
            return result
        except Exception:
            raise ReconciliationUnavailable('Nacos 已更新，本地登记结果待确认。请到「数据库连接 → Nacos 连接」重新核对。') from None


def review(identifier, change_id, close=False):
    path = _path(identifier)
    with nacos_config.edit_lock():
        item = _read(path)
        if item['change_id'] != change_id:
            raise NacosConflict('此连接已有新的对账记录，请刷新。')
        if item['status'] != 'pending':
            return _public(item)
        if close:
            if not item['can_close']:
                raise NacosConflict('请先重新核对远端与本地版本。')
            item.update(status='closed', can_close=False, message='管理员已结束核对，保留双方现状。')
            item.pop('options', None)
            _write(item)
            return _public(item)
        # A changed bootstrap must never send the original credentials or use a
        # different endpoint as evidence for this operation.
        if nacos_config.version_token() != item['token']:
            return _mismatch(item, 'Nacos 服务设置已变化，请人工核实原端点。', '')
        opts = item['options']
        client = Nacos()
        try:
            remote = client.read_document(opts['nacos'], force_refresh=True)
        except (NacosDocumentMissing, NacosInvalidDocument):
            return _mismatch(item, '远端配置缺失或格式已变化，请核实原文档。', '')
        if remote['md5'] != item['target_md5']:
            return _mismatch(item, '远端版本与本次目标不同。请核实外部变更，再决定是否重新编辑。', remote['md5'])
        kind = item['kind']
        if kind == 'business' and item['platform_signature'] != _signature(platform_config.active()):
            return _mismatch(item, '平台数据库的启动配置已变化，请核实原业务连接目录。', remote['md5'])
        current = _current(kind, item['connection'])
        revision = current.get('revision', 0)
        # Business profiles only consume fields their normal validation supports.
        desired = {**opts, **nacos_bindings.connection_values(opts['nacos'], remote['document']), 'nacos_md5': remote['md5']}
        config = platform_config if kind == 'platform' else connection_settings
        try:
            candidate = config.validate(desired, previous={**current, 'revision': item['base_revision']})
        except ValueError:
            return _mismatch(item, '目标连接已无法通过配置校验，请核实当前设置和服务器环境。', remote['md5'])
        if revision == item['base_revision']:
            if _signature(current) != item['base_signature']:
                return _mismatch(item, '本地连接内容已变化，请核实当前登记。', remote['md5'])
            try:
                if kind == 'platform':
                    from app.bootstrap.platform_probe import probe
                    probe(candidate)
                else:
                    connection_settings.probe_business(candidate)
            except ValueError:
                return _mismatch(item, '目标配置已读回，数据库连接测试未通过。可在恢复后重新核对。', remote['md5'])
            # A probe can take seconds. Check the exact document once more before
            # staging the local candidate. Never issue a second Nacos POST.
            try:
                latest = client.read_document(opts['nacos'], force_refresh=True)
            except (NacosDocumentMissing, NacosInvalidDocument):
                return _mismatch(item, '测试期间远端配置已被删除或格式变化。', '')
            if latest['md5'] != remote['md5']:
                return _mismatch(item, '测试期间远端版本已变化，请核实外部变更。', latest['md5'])
            try:
                _save(kind, candidate, current)
            except connection_settings.ProfileConflict:
                return _mismatch(item, '数据库连接登记在测试期间已被修改，请核实当前连接。', remote['md5'])
        elif revision != item['base_revision'] + 1 or current != {**candidate, 'revision': revision}:
            return _mismatch(item, '本地登记已被其他编辑修改，请核实当前连接。', remote['md5'])
        elif kind == 'platform' and not platform_config.confirm_saved(current):
            return _mismatch(item, '平台登记在核对期间已变化，请核实当前配置。', remote['md5'])
        _confirmed(item)
        return _public(item)


def _mismatch(item, message, version):
    item.update(can_close=True, checked_at=_stamp(), message=message, remote_md5=version)
    _write(item)
    return _public(item)
