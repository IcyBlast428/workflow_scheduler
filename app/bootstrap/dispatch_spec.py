"""Named launch arguments. Keep the APScheduler ABI and existing spool identities stable."""
from dataclasses import dataclass


@dataclass(frozen=True)
class TaskInvocation:
    main_file_path: str
    pid: str
    task_name: str = ''
    dir_name: str = ''
    timeout_seconds: int = 0
    group_name: str = ''
    folder_name: str = ''
    python_executable: str = ''
    max_instances: int = 1

    @classmethod
    def from_spec(cls, pid, spec, *, trial_replay=False):
        return cls(main_file_path=str(spec.get('main_file_path')), pid=pid,
                   task_name=spec.get('task_name'), dir_name=spec.get('dir_name'),
                   timeout_seconds=600 if trial_replay else spec.get('timeout_seconds') or 0,
                   group_name=spec.get('group_name') or '', folder_name=spec.get('folder_name') or '',
                   python_executable=spec.get('python_executable') or '', max_instances=spec.get('max_instances') or 1)

    def scheduler_args(self):
        return [self.main_file_path, self.pid, self.task_name, self.dir_name, self.timeout_seconds,
                self.group_name, self.folder_name, self.python_executable, self.max_instances]

    @classmethod
    def from_args(cls, args):
        # Some older firings only stored path and pid. Omitted fields are inherited
        # from the current spec after its schedule revision has been verified.
        if not isinstance(args, (tuple, list)) or not 2 <= len(args) <= 9:
            raise ValueError('计划执行参数数量无效。')
        return cls(*args)

    def snapshot(self, release):
        return {'schema': 1, 'release': release, 'arguments': vars(self).copy()}


def scheduled_fields(pid, context):
    """Read both queue generations. Never silently downgrade an unknown schema."""
    args = context.get('scheduled_args')
    if 'invocation' in context:
        data = context['invocation']
        if (not isinstance(data, dict) or type(data.get('schema')) is not int or data['schema'] != 1
                or not isinstance(data.get('release'), str) or data['release'] != context.get('version', '')
                or not isinstance(data.get('arguments'), dict)
                or data['arguments'].keys() != TaskInvocation.__dataclass_fields__.keys()):
            raise ValueError('计划快照版本或字段不匹配。')
        call = TaskInvocation(**data['arguments'])
        if args is not None and (not isinstance(args, (list, tuple)) or call.scheduler_args() != list(args)):
            raise ValueError('计划执行参数与兼容快照不一致。')
        fields = vars(call)
    else:
        call = TaskInvocation.from_args(args)
        fields = dict(list(vars(call).items())[:len(args)])
    if call.pid != pid:
        raise ValueError('计划快照的任务标识不匹配。')
    return fields


def dispatch_group(pid, context):
    """Only apply the group capacity shortcut to complete, verified snapshots."""
    try:
        fields = scheduled_fields(pid, context)
    except (ValueError, TypeError):
        return ''
    limit = fields.get('max_instances')
    return fields['group_name'] if type(limit) is int and limit >= 1 else ''
