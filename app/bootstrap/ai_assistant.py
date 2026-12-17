"""Versioned task knowledge and private, read-only conversations."""
import hashlib
import json
import re
import time
from uuid import uuid4

from cryptography.fernet import InvalidToken

from app.bootstrap import ai_evidence as evidence, ai_run_context, task_access, task_loader
from app.bootstrap.auxiliary_store import gauss_store
from app.bootstrap.connection_settings import _cipher

MAX_TASKS = 3
MAX_CHATS = 30
MAX_TURNS = 20
PREFIX = 'ai-knowledge:'
Error = evidence.EvidenceError


def _encode(key, value):
    return _cipher(key).encrypt(json.dumps(value, ensure_ascii=False).encode())


def _decode(key, payload):
    try:
        return json.loads(_cipher(key).decrypt(payload))
    except (InvalidToken, ValueError, TypeError):
        raise Error('无法读取助手数据，请管理员检查平台加密密钥。', 503) from None


def _history_key(username):
    return 'ai-chats:' + hashlib.sha256(username.encode()).hexdigest()


def _history(db, key):
    row = db.execute('SELECT payload FROM settings WHERE name=?', (key,)).fetchone()
    return _decode(key, row[0]) if row else []


def _write(db, key, value):
    db.replace('settings', ('name', 'revision', 'payload'), (key, 1, _encode(key, value)))


def stamp(spec):
    return [spec['task_release'], spec['main_file']]


def memories(specs):
    """Read only current, authorized versions, in bounded batches."""
    result = {}
    keys = [PREFIX + pid for pid in specs]
    if not keys:
        return result
    with gauss_store('publishing') as db:
        for start in range(0, len(keys), 200):
            batch = keys[start:start + 200]
            rows = db.execute('SELECT name,payload FROM settings WHERE name IN (' +
                              ','.join('?' for _ in batch) + ')', tuple(batch))
            for key, payload in rows:
                pid = key[len(PREFIX):]
                item = _decode(key, payload)
                if item['version'] == stamp(specs[pid]):
                    result[pid] = item
    return result


def visible(identity):
    if identity['role'] not in ('admin', 'maintainer'):
        raise Error('请先获取任务源码查看权限。', 403)
    return {s['pid']: s for s in task_loader.discover_task_specs()
            if s.get('task_release') and s.get('main_file') and not s.get('error') and not s.get('main_file_error')
            and 'view_code' in task_access.for_task(identity, s['pid'], s.get('group_name'))}


def _refs(specs, pids):
    return [dict(pid=pid, name=specs[pid].get('task_name') or pid, version=stamp(specs[pid])) for pid in pids]


def _can_read(chat, specs):
    return all(ref['pid'] in specs for turn in chat['turns'] for ref in turn['sources'])


def history(identity, specs):
    with gauss_store('publishing') as db:
        chats = _history(db, _history_key(identity['username']))
    return [chat for chat in chats if _can_read(chat, specs)]


def remove(identity, chat_id):
    key = _history_key(identity['username'])
    with gauss_store('publishing') as db:
        db.execute('BEGIN')
        chats = _history(db, key)
        _write(db, key, [chat for chat in chats if chat['id'] != chat_id])


def authorize(form, identity):
    specs = visible(identity)
    if form.get('owner', identity['username']) != identity['username']:
        raise Error('无权访问此会话。', 403)
    for ref in form['scope']:
        if ref['pid'] not in specs:
            raise Error('没有该任务的源码查看权限。', 403)
        if stamp(specs[ref['pid']]) != ref['version']:
            raise Error('任务版本已经变化，请新建对话。', 409)


def catalog(identity, activity, include_history):
    specs = visible(identity)
    records = memories(specs)
    tasks = []
    for pid, spec in specs.items():
        item = records.get(pid, {})
        state = activity.get((pid, tuple(stamp(spec))), 'pending')
        if state not in ('running', 'queued', 'failed'):
            state = 'ready' if item else 'pending'
        tasks.append(dict(pid=pid, name=spec.get('task_name') or pid, group=spec.get('group_name', ''),
                          version=stamp(spec), state=state, **{k:item[k] for k in
                          ('summary','model','saved_at','files') if k in item}))
    result = {'tasks': sorted(tasks, key=lambda t: t['name'])}
    if include_history:
        result['chats'] = history(identity, specs)
    return result


def _terms(text):
    # Identifier matching and overlapping CJK bigrams need no separate embedding server.
    text = text.lower()
    return set(re.findall(r'[a-z0-9_]{2,}', text) + re.findall(r'(?=([\u3400-\u9fff]{2}))', text))


def select_tasks(question, specs, records, previous):
    terms = _terms(question) - {'任务', '哪些', '这个', '什么', '如何', '一个', '分析', '一下', '文件', '入口',
                                '最近', '失败', '运行', '执行', '日志', '报错', '错误', '重试', '成功', '异常'}
    named = []
    for pid, spec in specs.items():
        short = (spec.get('task_name') or pid).split('·')[-1].strip()
        if pid in question or (len(short) >= 2 and short in question):
            named.append(pid)
    if named:
        return named[:MAX_TASKS]
    if previous and re.search('它|这些|以上|刚才|前面|上面|该任务|这个任务|继续|还有', question):
        return previous
    scores = []
    for pid, spec in specs.items():
        name = spec.get('task_name') or pid
        note = records.get(pid, {})
        score = 6 * len(terms & _terms(name)) + len(terms & _terms(note.get('summary','')))
        if score:
            scores.append((score, pid))
    ranked = sorted(scores, reverse=True)
    if previous and (not ranked or ranked[0][0] < 12):
        return previous
    if not ranked:
        return []
    return [pid for score, pid in ranked if score >= ranked[0][0] / 3][:MAX_TASKS]


def learning_form(spec):
    return dict(pid=spec['pid'], scope=_refs({spec['pid']:spec}, [spec['pid']]))


def prepare(body, identity):
    specs = visible(identity)
    if body.get('action') == 'learn':
        if identity['role'] != 'admin':
            raise Error('仅管理员可手动学习任务。', 403)
        pid = body.get('pid')
        if not isinstance(pid, str) or pid not in specs:
            raise Error('任务不可用。', 404)
        return 'knowledge', learning_form(specs[pid]), []
    question = body.get('question')
    if body.get('action') != 'ask' or not isinstance(question, str) or not 1 <= len(question.strip()) <= 500:
        raise Error('请填写不超过 500 字的问题。')
    question = evidence.redact_text(question)
    if not question or question == evidence._MASK:
        raise Error('请移除敏感信息后再提问。')
    pids = body.get('pids', [])
    if not isinstance(pids, list) or len(pids) > MAX_TASKS or not all(isinstance(p, str) for p in pids):
        raise Error('一次最多指定 3 个任务。')
    if any(pid not in specs for pid in pids):
        raise Error('没有该任务的源码查看权限。', 403)
    chat_id = body.get('chat_id')
    turns = []
    if chat_id:
        chat = next((c for c in history(identity, specs) if c['id'] == chat_id), None)
        if not chat:
            raise Error('会话不存在或已无权限。', 404)
        turns = chat['turns']
        if len(turns) >= MAX_TURNS:
            raise Error('已达到 20 轮，请新建对话。')
    if body.get('turn', 0) != len(turns):
        raise Error('会话已更新，请刷新后再提问。', 409)
    records = memories({pid:specs[pid] for pid in pids} if pids else specs)
    previous = [r['pid'] for r in turns[-1]['sources']] if turns and len(turns[-1]['sources']) <= MAX_TASKS else []
    selected = list(dict.fromkeys(pids)) or select_tasks(question, specs, records, previous)
    directory = not pids and re.fullmatch(
        r'(?:请|帮我|这里|当前|你|平台|可见|项目|里|一共|已发布|的|有|列出|展示|查看|所有|全部|一下|都|多少|哪些|几个|个|什么|\s)*'
        r'任务(?:列表|清单|总数)?[呢吗？?。\s]*', question)
    if directory:
        selected = sorted(specs)[:24]
    if not selected:
        raise Error('没有找到匹配的任务，请用 @ 指定任务后再提问。')
    scope = {r['pid']:r for t in turns for r in t['sources']}
    if any(stamp(specs[r['pid']]) != r['version'] for r in scope.values()):
        raise Error('历史对话引用的任务已更新，请新建对话。', 409)
    refs = _refs(specs, selected)
    scope.update({r['pid']:r for r in refs})
    form = dict(owner=identity['username'], chat_id=chat_id or uuid4().hex, turn=len(turns),
                question=question, sources=refs, scope=list(scope.values()))
    rows = [dict(label='最近对话（只用于理解追问）', text='\n'.join(
        t['question'][:150] + ' → ' + t['answer'][:300] for t in turns[-3:]))] if turns else []
    if directory:
        rows.append(dict(label='可见任务总数及名称（最多列出前24个）',
                         text=str(len(specs)) + ' 个\n' + '\n'.join(r['name'][:48] for r in refs)))
        return 'chat', form, rows
    intent = question
    for ref in refs:
        name = ref['name'].split('·')[-1].strip()
        if len(name) >= 2:
            intent = intent.replace(name, '')
    prior = turns[-1].get('runs', []) if turns and previous == selected else []
    options = ai_run_context.plan(intent, prior)
    if options:
        form.update(runtime=options, role=identity['role'])
        return 'chat', form, rows
    for ref in refs:
        note = records.get(ref['pid'])
        rows.append(dict(label=ref['name'], text=note['summary'][:750] if note else '', pid=ref['pid']))
    return 'chat', form, rows


def _current(ref):
    spec = task_loader.get_task_spec(ref['pid'])
    if not spec or stamp(spec) != ref['version']:
        raise Error('任务版本已更新，请刷新后重试。', 409)
    return spec


def _facts(ref):
    from app.bootstrap.ai_optimization import _python_lines
    from app.bootstrap.ai_task_source import description_sources
    from app.bootstrap.task_source import SourceError, read_source
    spec = _current(ref)
    try:
        rows = description_sources(spec)
    except SourceError as exc:
        raise Error(str(exc), exc.status) from exc
    # Only files resolved by TaskSources, never a filename supplied by the chat.
    for row in [r for r in rows if r['label'].endswith('.py')][:3]:
        try:
            lines = _python_lines(read_source(spec, row['label'])['content'])
        except (SourceError, ValueError, OSError):
            continue
        snippet = '\n'.join(f'{i}: {line[:110]}' for i,line in enumerate(lines, 1)
                            if line.strip() and not line.startswith(('import ', 'from ')))
        row['text'] += '\n' + snippet[:550]
    manual = spec.get('task_description') or {}
    if manual.get('source') == 'manual' and manual.get('text'):
        rows.insert(1, dict(label='人工说明', text=manual['text'][:600]))
    return evidence._bound(rows)


def worker_evidence(kind, form, rows):
    """Read bounded source facts only on the AI worker, never on the dispatch thread."""
    if kind == 'knowledge':
        return _facts(form['scope'][0])
    if form.get('runtime'):
        authorize(form, dict(username=form['owner'], role=form['role']))
        return ai_run_context.collect(form, rows)
    for row in rows:
        if not row.get('pid'):
            continue
        ref = next(r for r in form['sources'] if r['pid'] == row['pid'])
        facts = _facts(ref) if not row['text'] or len(form['sources']) == 1 else []
        if facts:
            details = '\n'.join(r['label'] + ' ' + r['text'][:300] for r in facts[1:])
            row['text'] += '\n发布资料：' + (details or facts[0]['text'])
        row['text'] = ('入口 ' + ref['version'][1] + '\n' + row['text'])[:min(1300, 2600 // len(form['sources']))]
    return evidence._bound(rows)


def persist(kind, form, rows, result):
    answer = evidence.redact_text(result['answer'])
    if not answer:
        raise Error('未收到有效的分析正文。')
    result['answer'] = answer
    if kind == 'knowledge':
        ref = form['scope'][0]
        _current(ref)
        data = dict(version=ref['version'], summary=answer[:2000], saved_at=result['saved_at'],
                    model=result['model'], files=[r['label'] for r in rows if r['label'].endswith('.py')])
        with gauss_store('publishing') as db:
            _write(db, PREFIX + ref['pid'], data)
        return
    key = _history_key(form['owner'])
    with gauss_store('publishing') as db:
        db.execute('BEGIN')
        chats = _history(db, key)
        chat = next((c for c in chats if c['id'] == form['chat_id']), None)
        if not chat:
            chat = dict(id=form['chat_id'], title=form['question'][:48], turns=[])
        if len(chat['turns']) != form['turn']:
            raise Error('会话已删除或有新消息，请刷新。', 409)
        chat['turns'].append(dict(question=form['question'], answer=answer[:4000], sources=form['sources'],
                                  runs=form.get('runs', []),
                                  model=result['model'], at=result['saved_at'], timing=result['timing']))
        others = [c for c in chats if c['id'] != chat['id']]
        _write(db, key, [chat, *others[:MAX_CHATS-1]])
