"""Read-only GitLab discovery. Scans never merge, deploy or execute source code."""
from contextlib import contextmanager
import copy
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import threading
import time
from urllib.parse import quote, urlencode, urlsplit, urlunsplit
import uuid
import requests
SHA = re.compile('(?:[a-f0-9]{40}|[a-f0-9]{64})\\Z')
DEFAULTS = dict(enabled=False, url='', project='', target='main', token='', ca_bundle='', allow_http=False, interval=300, task_roots=['app/jobs'], shared_paths=['app/common', 'requirements.txt', 'requirements-databases.txt'], platform_project='', platform_target='main', platform_token='', platform_commit='', tasks=[], revision=0)
_start_lock = threading.Lock()
_started = False

class GitLabError(ValueError):

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status

@contextmanager
def store():
    from app.bootstrap.auxiliary_store import gauss_store
    with gauss_store('gitlab') as db:
        yield db

def _cipher():
    from app.bootstrap.connection_settings import _cipher as derived_cipher
    return derived_cipher('gitlab-updates')

def _config(db):
    row = db.execute('SELECT revision,payload FROM configuration WHERE id=1').fetchone()
    if not row:
        return copy.deepcopy(DEFAULTS)
    try:
        value = json.loads(_cipher().decrypt(row[1]))
    except Exception:
        raise GitLabError('GitLab 配置无法解密，请恢复原配置密钥。', 503) from None
    return {**DEFAULTS, **value, 'revision': row[0]}

def configuration():
    with store() as db:
        return _config(db)

def public_configuration():
    value = configuration()
    from app.bootstrap.code_version import _release
    revision = _release()
    return {**{key: val for key, val in value.items() if key not in ('token', 'platform_token')},
            'token_set': bool(value['token']), 'platform_token_set': bool(value['platform_token']),
            'running_commit': revision if SHA.fullmatch(revision) else ''}

def _text(value, label, maximum=200):
    if not isinstance(value, str) or len(value) > maximum or any((ord(c) < 32 for c in value)):
        raise GitLabError(label + '格式或长度无效。')
    return value.strip()

def _path(value):
    value = _text(value, '目录', 500)
    if value.startswith('/'):
        raise GitLabError('目录必须是仓库内的相对路径。')
    value = value.rstrip('/')
    parts = PurePosixPath(value).parts
    if not value or '\\' in value or any((p in ('.', '..', '.git') for p in value.split('/'))) or (':' in value):
        raise GitLabError('目录必须是仓库内的相对路径，不能包含上级目录或 .git。')
    return '/'.join(parts)

def _paths(value):
    if not isinstance(value, list) or not 1 <= len(value) <= 20:
        raise GitLabError('目录规则需要 1 至 20 项。')
    return list(dict.fromkeys((_path(path) for path in value)))

def _project(value):
    value = _text(value, '项目', 300).strip('/')
    if not re.fullmatch('[A-Za-z0-9_-][A-Za-z0-9_./-]*', value) or any(p in ('', '.', '..') for p in value.split('/')):
        raise GitLabError('项目请填写数字 ID 或 group/project。')
    return value

def _branch(value):
    value = _text(value, '目标分支')
    if not value or any(char.isspace() for char in value):
        raise GitLabError('请填写有效的目标分支。')
    return value

def save_configuration(form):
    with store() as db:
        db.execute('BEGIN')
        previous = _config(db)
        if type(form.get('revision')) is not int or form['revision'] != previous['revision']:
            raise GitLabError('设置已被修改，请刷新后重试。', 409)
        value = {**previous, **{key: form[key] for key in DEFAULTS if key in form and key not in ('token', 'platform_token', 'revision')}}
        if type(value['enabled']) is not bool or type(value['allow_http']) is not bool:
            raise GitLabError('启用开关格式无效。')
        raw_url = _text(value['url'], 'GitLab 地址', 1000)
        try:
            parsed = urlsplit(raw_url)
            port = parsed.port
        except ValueError:
            raise GitLabError('GitLab 地址端口无效。') from None
        if parsed.scheme not in ('https', 'http') or not parsed.hostname or parsed.username is not None or (parsed.password is not None) or parsed.query or parsed.fragment or ('\\' in raw_url) or any((p in ('.', '..') for p in parsed.path.split('/'))) or ('%' in parsed.path) or (port is not None and (not 1 <= port <= 65535)):
            raise GitLabError('请填写 GitLab HTTP/HTTPS 根地址，不包含账号、密码或参数。')
        if parsed.scheme == 'http' and (not value['allow_http']):
            raise GitLabError('请使用 HTTPS；内网 HTTP 连接需要明确启用对应选项。')
        value['url'] = urlunsplit((parsed.scheme, parsed.netloc, parsed.path.rstrip('/'), '', ''))
        value['project'] = _project(value['project'])
        value['target'] = _branch(value['target'])
        value['platform_project'] = _project(value['platform_project']) if value['platform_project'] != '' else ''
        value['platform_target'] = _branch(value['platform_target'])
        if value['platform_project'] == value['project']:
            raise GitLabError('使用同一仓库时请留空独立平台项目。')
        if type(value['interval']) is not int or not 60 <= value['interval'] <= 3600:
            raise GitLabError('自动检查间隔应为 60 至 3600 秒。')
        for key in ('token', 'platform_token'):
            token = form.get(key, '')
            if not isinstance(token, str) or len(token) > 2048 or any(ord(c) <= 32 for c in token):
                raise GitLabError('访问令牌格式无效。')
            if previous['url'] and previous['url'] != value['url'] and not token:
                value[key] = ''
            else:
                value[key] = '' if form.get('clear_' + key) is True else token or previous[key]
        if not value['platform_project']:
            value['platform_token'] = ''
        value['ca_bundle'] = _text(value['ca_bundle'], 'CA 路径', 1024)
        if value['ca_bundle'] and (parsed.scheme != 'https' or not Path(value['ca_bundle']).is_file()):
            raise GitLabError('CA 文件需为服务可读的文件，并用于 HTTPS。')
        value['task_roots'] = _paths(value['task_roots'])
        value['shared_paths'] = _paths(value['shared_paths'])
        value['platform_commit'] = _text(value['platform_commit'], '平台已部署提交', 64)
        if value['platform_commit'] and (not SHA.fullmatch(value['platform_commit'])):
            raise GitLabError('平台基线需要完整 Git 提交 SHA。')
        if not isinstance(value['tasks'], list) or len(value['tasks']) > 100:
            raise GitLabError('最多绑定 100 个任务。')
        tasks = []
        for item in value['tasks']:
            if not isinstance(item, dict):
                raise GitLabError('任务绑定格式无效。')
            pid = _text(item.get('pid', ''), '任务编号')
            if not re.fullmatch('[A-Za-z0-9][A-Za-z0-9_-]{0,199}', pid):
                raise GitLabError('请为目录选择有效任务编号。')
            commit = _text(item.get('commit', ''), '任务已发布提交', 64)
            if commit and (not SHA.fullmatch(commit)):
                raise GitLabError('任务基线需要完整 Git 提交 SHA。')
            path = _path(item.get('path', ''))
            if any((t['pid'] == pid or _under(path, t['path']) or _under(t['path'], path) for t in tasks)):
                raise GitLabError('任务编号和绑定目录不能重复或互相包含。')
            tasks.append(dict(pid=pid, path=path, commit=commit))
        value['tasks'] = tasks
        revision = previous['revision'] + 1
        value['revision'] = revision
        db.replace('configuration', ('id', 'revision', 'payload'), (1, revision, _cipher().encrypt(json.dumps(value).encode())))
        db.execute('DELETE FROM snapshot')
        db.execute('DELETE FROM scan_lease')
    return public_configuration()

def _under(path, prefix):
    return path == prefix or path.startswith(prefix + '/')

def _category(path, config):
    if config.get('repository_role') == 'platform':
        return ('platform', '')
    for item in config['tasks']:
        if _under(path, item['path']):
            return ('task', item['pid'])
    for root in config['task_roots']:
        if _under(path, root):
            suffix = path[len(root):].strip('/').split('/')
            return ('task', root + '/' + '/'.join(suffix[:2]))
    if any((_under(path, root) for root in config['shared_paths'])):
        return ('shared', '')
    return ('task' if config.get('repository_role') == 'tasks' else 'platform', '')

class Client:

    def __init__(self, config):
        self.config = config
        self.session = requests.Session()
        self.session.trust_env = False
        self.project = quote(config['project'], safe='')

    def get(self, suffix='', params=None, *, binary=False, maximum=4 * 1024 ** 2):
        url = self.config['url'] + '/api/v4/projects/' + self.project + suffix
        headers = {'PRIVATE-TOKEN': self.config['token']} if self.config['token'] else {}
        try:
            with self.session.get(url, params=params, headers=headers, timeout=(5, 10), stream=True, allow_redirects=False, verify=self.config['ca_bundle'] or True) as response:
                messages = {401: 'GitLab 认证失败，请检查只读令牌。', 403: 'GitLab 访问被拒绝，请检查项目权限。', 404: 'GitLab 项目、分支或提交不存在，或当前凭据没有访问权限。', 429: 'GitLab 请求限流，将在下次检查重试。'}
                if response.status_code != 200:
                    raise GitLabError(messages.get(response.status_code, 'GitLab 返回异常状态，请检查地址与服务。'), 502)
                chunks, size = ([], 0)
                deadline = time.monotonic() + 45
                for block in response.iter_content(65536):
                    if time.monotonic() > deadline:
                        raise GitLabError('GitLab 响应读取超时，请稍后重试。', 502)
                    size += len(block)
                    if size > maximum:
                        raise GitLabError('GitLab 比对结果过大，请在 GitLab 中查看完整差异。', 502)
                    chunks.append(block)
                content = b''.join(chunks)
                return (content if binary else json.loads(content), response.headers)
        except GitLabError:
            raise
        except requests.RequestException:
            raise GitLabError('无法连接 GitLab，请检查网络、地址和 CA 证书。', 502) from None
        except (ValueError, TypeError):
            raise GitLabError('GitLab 返回了无效数据。', 502) from None

    def close(self):
        self.session.close()

def _sha(value):
    if not isinstance(value, str) or not SHA.fullmatch(value):
        raise GitLabError('GitLab 返回的提交编号无效。', 502)
    return value

def _safe_text(value, maximum=500):
    return ''.join((c for c in str(value or '') if ord(c) >= 32))[:maximum]

def comparison(client, base, head, straight, warnings):
    raw, _ = client.get('/repository/compare', {'from': base, 'to': head, 'straight': str(straight).lower()})
    if not isinstance(raw, dict) or not isinstance(raw.get('diffs'), list):
        raise GitLabError('GitLab 返回的差异格式无效。', 502)
    incomplete = bool(raw.get('compare_timeout') or raw.get('overflow') or len(raw['diffs']) > 200)
    files, remaining = ([], 250000)
    for value in raw['diffs'][:200]:
        if not isinstance(value, dict):
            raise GitLabError('GitLab 文件差异格式无效。', 502)
        old = _safe_text(value.get('old_path'), 1000)
        new = _safe_text(value.get('new_path'), 1000)
        text = value.get('diff') or ''
        if not isinstance(text, str):
            raise GitLabError('GitLab 文件差异内容无效。', 502)
        truncated = bool(value.get('too_large') or value.get('collapsed') or len(text) > min(80000, remaining))
        text = text[:max(0, min(80000, remaining))]
        remaining -= len(text)
        files.append(dict(old_path=old, path=new or old, diff=text, truncated=truncated, kind='deleted' if value.get('deleted_file') else 'added' if value.get('new_file') else 'renamed' if value.get('renamed_file') else 'modified'))
    if incomplete:
        warnings.append('部分比对达到 GitLab 或平台显示上限，请到 GitLab 核对完整差异；分类可能不完整。')
    commits = raw.get('commits') if isinstance(raw.get('commits'), list) else []
    return dict(files=files, incomplete=incomplete, fetched_at=time.time(), commits=[dict(sha=_sha(c['id']), title=_safe_text(c.get('title')), author=_safe_text(c.get('author_name')), date=_safe_text(c.get('committed_date'))) for c in commits[-20:] if isinstance(c, dict) and SHA.fullmatch(str(c.get('id', '')))])

def _item(config, web, kind, branch, base, head, compared, select=None, pid=''):
    files = []
    for source in compared['files']:
        if select and (not select(source)):
            continue
        categories, tasks = (set(), set())
        for path in (source['path'], source['old_path']):
            if not path:
                continue
            category, task_id = _category(path, config)
            categories.add(category)
            if task_id:
                tasks.add(task_id)
        files.append({**source, 'categories': sorted(categories), 'tasks': sorted(tasks)})
    if not files and (not compared['incomplete']):
        return None
    identity = [kind, branch, base, head, pid]
    if config.get('repository_role'):
        identity.append(web)
    identifier = hashlib.sha256(json.dumps(identity).encode()).hexdigest()[:32]
    return dict(id=identifier, kind=kind, branch=branch, target=config['target'], base=base, head=head, pid=pid, categories=sorted({c for f in files for c in f['categories']}), tasks=sorted({t for f in files for t in f['tasks']}), files=files, incomplete=compared['incomplete'], commits=compared['commits'], compare_url=web + '/-/compare/' + base + '...' + head + '?straight=' + ('false' if kind == 'branch' else 'true'), merge_url=web + '/-/merge_requests?' + urlencode({'state': 'opened', 'source_branch': branch, 'target_branch': config['target']}) if kind == 'branch' else '')

def scan(config, previous=None):
    if not config.get('platform_project'):
        return _scan_repository(config, previous)
    result = _scan_repository({**config, 'repository_role': 'tasks'}, previous)
    for item in result['items']:
        item['repository_role'] = 'tasks'
    platform = {**config, 'project': config['platform_project'], 'target': config['platform_target'],
                'token': config['platform_token'], 'repository_role': 'platform', 'tasks': [], 'task_roots': []}
    cached = (previous or {}).get('platform_cache', {})
    try:
        checked = _scan_repository(platform, cached)
    except GitLabError as exc:
        # A platform repository outage must not block reviewing the healthy task repository.
        result['warnings'].append('平台仓库检查失败：' + str(exc))
        result['items'].extend(item for item in (previous or {}).get('items', []) if item.get('repository_role') == 'platform')
        result['platform_cache'] = cached
    else:
        for item in checked['items']:
            item['repository_role'] = 'platform'
        result['items'].extend(checked['items'])
        result['warnings'].extend('平台仓库：' + warning for warning in checked['warnings'])
        result['platform_cache'] = {key: checked[key] for key in ('ancestry', 'comparisons')}
    return result

def _scan_repository(config, previous):
    """Bounded, incremental comparisons pinned to full source and target SHAs."""
    client, warnings, items = (Client(config), [], [])
    cache = (previous or {}).get('comparisons', {})
    ancestry = dict((previous or {}).get('ancestry', {}))
    used = {}
    deadline = time.monotonic() + 45
    count = 0
    try:
        project, _ = client.get()
        namespace = project.get('path_with_namespace', config['project']) if isinstance(project, dict) else ''
        if not re.fullmatch('[A-Za-z0-9_-][A-Za-z0-9_./-]*', str(namespace)) or any((p in ('', '.', '..') for p in str(namespace).split('/'))):
            raise GitLabError('GitLab 返回的项目路径无效。', 502)
        web = config['url'] + '/' + quote(namespace, safe='/')
        target, _ = client.get('/repository/branches/' + quote(config['target'], safe=''))
        target_sha = _sha(target['commit']['id'])
        branches = []
        for page in (1, 2):
            values, headers = client.get('/repository/branches', {'per_page': 50, 'page': page})
            if not isinstance(values, list):
                raise GitLabError('GitLab 分支列表格式无效。', 502)
            branches.extend(values[:50])
            if len(values) < 50 and (not headers.get('X-Next-Page')):
                break
        if len(branches) >= 100:
            warnings.append('本项目分支较多，仅检查 API 排序中的前 100 个分支，请清理旧分支或到 GitLab 核对。')
        from app.bootstrap.operational_policy import load as policy
        import fnmatch
        filters = policy('release')['branches']
        branches = [b for b in branches if any((fnmatch.fnmatchcase(str(b.get('name', '')), pattern) for pattern in filters))]

        def compare(base, head, straight):
            nonlocal count
            key = '|'.join([base, head, str(straight)])
            if key in cache and (not cache[key].get('incomplete') or time.time() - cache[key].get('fetched_at', 0) < 60):
                result = cache[key]
                if result.get('incomplete'):
                    warnings.append('部分比对显示不完整，请到 GitLab 查看完整差异。')
            else:
                if count >= 25 or time.monotonic() > deadline:
                    warnings.append('本轮比对达到数量或时间上限，结果可能不完整；后续检查将复用缓存继续比对。')
                    return None
                result = comparison(client, base, head, straight, warnings)
                count += 1
            used[key] = result
            return result
        unique_branches = {branch.get('name'): branch for branch in branches if isinstance(branch, dict) and isinstance(branch.get('name'), str)}
        for branch in unique_branches.values():
            name = branch.get('name')
            if not isinstance(name, str) or name == config['target']:
                continue
            head = _sha(branch['commit']['id'])
            if head == target_sha:
                continue
            result = compare(target_sha, head, False)
            if result is not None:
                item = _item(config, web, 'branch', _safe_text(name, 300), target_sha, head, result)
                if item:
                    items.append(item)
        role = config.get('repository_role')
        task_baselines = {item['pid']: item for item in config['tasks']}
        from app.bootstrap.gitlab_tasks import project_key
        from app.bootstrap.task_packages import registry
        for record in (registry().values() if role != 'platform' else ()):
            source = record.get('git_source') or {}
            if not record.get('deleted_at') and source.get('project_key') == project_key(config):
                task_baselines[record['pid']] = dict(pid=record['pid'], path=source['path'], commit=source.get('sha', ''))
        baselines = [] if role == 'tasks' else [('platform', config['platform_commit'], None)]
        baselines.extend(('task', item['commit'], item) for item in task_baselines.values())
        for kind, base, task in baselines:
            if not base:
                warnings.append('未设置平台部署基线，暂不比较平台已部署版本；任务发现与发布不受影响。' if kind == 'platform' else '任务 ' + task['pid'] + ' 尚未确认已发布提交。')
                continue
            if base == target_sha:
                continue
            try:
                ancestry_key = base + '|' + target_sha
                if ancestry_key not in ancestry:
                    if count >= 25 or time.monotonic() > deadline:
                        warnings.append('部署基线检查达到本轮上限，请稍后再次检查。')
                        continue
                    ancestor, _ = client.get('/repository/merge_base', {'refs[]': [base, target_sha]})
                    ancestry[ancestry_key] = _sha(ancestor['id']) == base
                    count += 1
                if not ancestry[ancestry_key]:
                    warnings.append(('平台' if task is None else '任务 ' + task['pid']) + '目标分支未包含确认的已部署提交，请核对基线与分支历史。')
                    continue
                result = compare(base, target_sha, True)
                if result is None:
                    continue

                def select(file):
                    paths = (file['path'], file['old_path'])
                    return any((_under(path, task['path']) for path in paths if path)) if task else any((_category(path, config)[0] in ('platform', 'shared') for path in paths if path))
                item = _item(config, web, kind, config['target'], base, target_sha, result, select, task['pid'] if task else '')
                if item:
                    items.append(item)
            except GitLabError as exc:
                warnings.append(('平台' if task is None else '任务 ' + task['pid']) + '已部署基线比对失败：' + str(exc))
        if not config['tasks'] and not role:
            warnings.append('任务新增、修改与删除请在任务列表查看；任务标识由平台自动生成；目录移动请绑定已有任务。')
        task_catalog = {}
        if role != 'platform':
            from app.bootstrap.gitlab_tasks import catalog
            try:
                task_catalog = catalog(client, config, target_sha, (previous or {}).get('task_catalog'))
            except GitLabError as exc:
                task_catalog = dict(complete=False, error=str(exc), tasks=[], sha=target_sha)
            if not task_catalog['complete']:
                warnings.append('任务目录检查未完成，已禁止发布和删除：' + task_catalog.get('error', '请重新检查。'))
        active_baselines = {base + '|' + target_sha for _, base, _ in baselines if base}
        return dict(items=items, comparisons=used, ancestry={key: val for key, val in ancestry.items() if key in active_baselines}, warnings=list(dict.fromkeys(warnings)), error='', checked_at=time.time(), revision=config['revision'], project_url=web, target_sha=target_sha, task_catalog=task_catalog)
    except (KeyError, TypeError, AttributeError):
        raise GitLabError('GitLab 返回的数据缺少必要字段。', 502) from None
    finally:
        client.close()

def _snapshot(db):
    row = db.execute('SELECT payload FROM snapshot WHERE id=1').fetchone()
    return json.loads(row[0]) if row else dict(items=[], warnings=[], error='', checked_at=None, comparisons={})

def _summarize_snapshot(config, data):
    items = data['items']
    fingerprint = hashlib.sha256(
        json.dumps([config['revision'], sorted(item['id'] for item in items)]).encode()
    ).hexdigest()
    pending_merge = sum(item['kind'] == 'branch' for item in items)
    return dict(revision=config['revision'], checked_at=data['checked_at'], error=data['error'],
                warnings=data['warnings'], fingerprint=fingerprint, count=len(items),
                pending_merge=pending_merge, pending_release=len(items) - pending_merge)

def _read_snapshot_summary(db, revision):
    # A second row keeps the frequently read fields separate without a schema migration.
    row = db.execute('SELECT payload FROM snapshot WHERE id=2').fetchone()
    if row:
        summary = json.loads(row[0])
        if summary['revision'] == revision:
            return summary
    return None

def _write_snapshot_summary(db, summary):
    db.replace('snapshot', ('id', 'payload'), (2, json.dumps(summary)))

def state(username, brief=False):
    with store() as db:
        config = _config(db)
        summary = _read_snapshot_summary(db, config['revision']) if brief else None
        if summary is None:
            data = _snapshot(db)
            summary = _summarize_snapshot(config, data)
        lease = db.execute('SELECT expires FROM scan_lease WHERE id=1').fetchone()
        acknowledged = db.execute('SELECT fingerprint FROM acknowledgements WHERE username=?', (username,)).fetchone()
    result = {key: value for key, value in summary.items() if key != 'revision'}
    result.update(enabled=config['enabled'], scanning=bool(lease and lease[0] > time.time()),
                  unread=bool(summary['count'] and
                              (not acknowledged or acknowledged[0] != summary['fingerprint'])))
    if not brief:
        result['items'] = [{**{key: value for key, value in item.items() if key != 'files'}, 'files': [{key: value for key, value in file.items() if key != 'diff'} for file in item['files']]} for item in data['items']]
    return result

def acknowledge(username, fingerprint):
    if fingerprint != state(username, True)['fingerprint']:
        raise GitLabError('更新列表发生变化，请重新查看后标记已读。', 409)
    with store() as db:
        db.replace('acknowledgements', ('username', 'fingerprint'), (username, fingerprint))

def diff(identifier, index):
    with store() as db:
        data = _snapshot(db)
    item = next((item for item in data['items'] if item['id'] == identifier), None)
    if not item:
        raise GitLabError('更新已变化，请刷新列表后重试。', 409)
    if type(index) is not int or not 0 <= index < len(item['files']):
        raise GitLabError('文件不存在。', 404)
    return {**item['files'][index], 'base': item['base'], 'head': item['head']}

def _worker(token, config):
    previous = dict(items=[], warnings=[], error='', checked_at=None, comparisons={})
    try:
        with store() as db:
            previous = _snapshot(db)
        result = scan(config, previous)
    except Exception as exc:
        result = {**previous, 'error': str(exc) if isinstance(exc, GitLabError) else 'GitLab 检查失败，请重试或检查连接设置。', 'checked_at': time.time()}
    with store() as db:
        db.execute('BEGIN')
        lease = db.execute('SELECT token FROM scan_lease WHERE id=1').fetchone()
        if not lease or lease[0] != token or _config(db)['revision'] != config['revision']:
            return
        db.replace('snapshot', ('id', 'payload'), (1, json.dumps(result)))
        _write_snapshot_summary(db, _summarize_snapshot(config, result))
        db.execute('DELETE FROM scan_lease')

def _scan_is_due(summary, now, interval):
    checked_at = summary and summary['checked_at']
    return not checked_at or now - checked_at >= interval

def request_scan(force=False):
    with store() as db:
        config = _config(db)
        if not config['enabled']:
            raise GitLabError('请先保存并启用 GitLab 连接。')
        now = time.time()
        lease = db.execute('SELECT expires FROM scan_lease WHERE id=1').fetchone()
        if lease and lease[0] > now:
            return False
        summary = _read_snapshot_summary(db, config['revision'])
        if not _scan_is_due(summary, now, 10 if force else config['interval']):
            return False

        # Only contenders for a scan take the shared writer lock. Recheck after
        # taking it because another process may have reserved or completed a scan.
        db.execute('BEGIN')
        config = _config(db)
        if not config['enabled']:
            raise GitLabError('请先保存并启用 GitLab 连接。')
        now = time.time()
        lease = db.execute('SELECT expires FROM scan_lease WHERE id=1').fetchone()
        if lease and lease[0] > now:
            return False
        summary = _read_snapshot_summary(db, config['revision'])
        if summary is None:
            summary = _summarize_snapshot(config, _snapshot(db))
            _write_snapshot_summary(db, summary)
        if not _scan_is_due(summary, now, 10 if force else config['interval']):
            return False
        token = uuid.uuid4().hex
        db.replace('scan_lease', ('id', 'token', 'expires'), (1, token, now + 180))
    threading.Thread(target=_worker, args=(token, config), daemon=True, name='wfs-gitlab-scan').start()
    return True

def start():
    global _started
    with _start_lock:
        if _started:
            return
        _started = True

    def loop():
        while True:
            try:
                if configuration()['enabled']:
                    from app.bootstrap.gitlab_webhook import request_pending
                    if not request_pending():
                        request_scan()
            except Exception:
                pass
            time.sleep(5)
    threading.Thread(target=loop, daemon=True, name='wfs-gitlab-monitor').start()
