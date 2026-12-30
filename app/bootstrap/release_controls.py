"""Server-enforced trial and time-window release gates."""
import json
from app.bootstrap import operational_policy as policy
from app.bootstrap.database import GaussDB
from app.shared.errors import PackageError


def effective_entry(data):
    """The schedule can select a different Python file in this release."""
    from app.bootstrap.schedule_config import _load_schedule_record
    config = _load_schedule_record(data['pid']) or {}
    return config.get('main_file') or data['main_file']


def _matches_release(run, data, entry):
    code = run.get('code_version') or {}
    if code.get('entry') != entry or code.get('task_release') != data['version']:
        return False
    expected = next((f for f in data['manifest'] if f['path'] == entry), None)
    if not expected or code.get('entry_sha256') != expected['sha256']:
        return False
    return (code.get('package_sha256') == data['checksum']
            and code.get('dependency_bundle_sha256', 'stdlib') == data.get('dependency_bundle_sha256', 'stdlib')
            and code.get('shared_sdk_sha256') == data.get('shared_sdk_sha256'))


def trial_evidence(pid, version, data=None, entry=None):
    """Page matching candidates only. A JSON string in user parameters is not proof."""
    cursor = None
    with GaussDB() as db:
        while True:
            sql = ("SELECT created_at,run_id,payload FROM wfs_executions WHERE pid=? AND status='success' "
                   "AND POSITION(? IN payload)>0 AND POSITION(? IN payload)>0 ")
            params = (pid, '"trial"', json.dumps(version))
            if cursor:
                sql += "AND (created_at<? OR (created_at=? AND run_id<?)) "
                params += (cursor[0], cursor[0], cursor[1])
            rows = db.execute_query_sql(sql + 'ORDER BY created_at DESC,run_id DESC LIMIT 50', params=params)
            for _, run_id, raw in rows:
                run = json.loads(raw)
                if run.get('source') != 'trial' or run.get('requested_version') != version:
                    continue
                if data is not None and not _matches_release(run, data, entry):
                    continue
                return {'passed': True, 'run_id': run_id, 'at': run.get('end_time', '')}
            if len(rows) < 50:
                return {'passed': False}
            cursor = rows[-1][:2]


def preview(data, entry=None):
    if entry is None and 'main_file' in data:
        entry = effective_entry(data)
    p=policy.load('release')
    result={'environment':p['environment'],'policy_revision':p['revision'],'window_open':policy.in_window(p),
            'require_trial':p['require_trial'],'trial_entry':entry,
            'trial':trial_evidence(data['pid'],data['version'],data if entry else None,entry)}
    return result

def enforce(data):
    p=policy.load('release')
    if not policy.in_window(p): raise PackageError('当前不在允许的发布窗口内。',409)
    if p['require_trial']:
        entry = effective_entry(data)
        if not trial_evidence(data['pid'], data['version'], data, entry)['passed']:
            raise PackageError('此版本的生效入口和运行环境尚无匹配的成功试运行记录。', 409)
        return dict(p, trial_entry=entry)
    return p

def recheck(receipt):
    current=policy.load('release')
    if current['revision']!=receipt['revision']:
        raise PackageError('发布策略已变化，请刷新预览并重新检查。',409)
    if not policy.in_window(current):
        raise PackageError('发布窗口已结束，请在允许的时间重新操作。',409)
