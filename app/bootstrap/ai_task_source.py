"""Inspect a bounded set of local Python modules without importing or executing task code."""
import ast
from pathlib import PurePosixPath

from app.bootstrap.task_source import SourceError, read_source

MAX_FILES, MAX_FILE_BYTES, MAX_TOTAL_BYTES = 20, 128 * 1024, 1024 * 1024
MAX_AST_NODES = 12000


def call_name(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return (call_name(node.value) or '?') + '.' + node.attr
    return ''


def operation(name):
    last = name.lower().split('.')[-1]
    for names, label, kind in [
        (('print','debug','info','warning','error','exception','log'), '输出日志', 'log'),
        (('read','read_text','read_bytes','read_csv','read_excel','load','open'), '读取或打开数据', 'read'),
        (('write','write_text','write_bytes','to_csv','to_excel','dump','save'), '写入数据', 'write'),
        (('execute','executemany','execute_sql','execute_query_sql','query','fetchall','fetchone','commit'), '数据库操作', 'database'),
        (('send','sendmail','send_message','send_sms','send_email'), '发送消息', 'notify'),
        (('sleep',), '等待', 'wait')]:
        if last in names:
            return label, kind
    if name.startswith(('subprocess.', 'os.system', 'os.popen')) or last in ('eval','exec','__import__'):
        return '外部或动态执行', 'external'
    if name.startswith(('requests.', 'httpx.', 'urllib.')):
        return '调用外部接口', 'external'
    return ('调用方法 ' + last if name.startswith('?.') else '调用 ' + (name or '动态函数')), 'call'


class TaskSources:
    def __init__(self, spec):
        self.spec = spec
        self.files = {}
        self.warnings = []
        self.total_bytes = 0
        self.missing = set()
        self.read_attempts = 0

    def warn(self, message):
        if message not in self.warnings and len(self.warnings) < 30:
            self.warnings.append(message)

    def read(self, filename, required=False):
        if filename in self.files:
            return filename
        if filename in self.missing:
            return None
        self.read_attempts += 1
        if self.read_attempts > 200 and not required:
            self.warn('模块查找达到 200 次上限，其余调用未展开。')
            return None
        if len(self.files) >= MAX_FILES:
            self.warn('关联文件超过 20 个，其余模块未展开。')
            return None
        try:
            source = read_source(self.spec, filename)
        except SourceError:
            if required:
                raise
            self.missing.add(filename)
            return None
        if source['kind'] != 'text' or source['size'] > MAX_FILE_BYTES:
            if required:
                raise SourceError('入口文件超过 128 KiB 或不是可分析的文本，请查看源码。', 422)
            self.warn(filename + ' 超过分析大小上限或不是文本，未展开。')
            return None
        if self.total_bytes + source['size'] > MAX_TOTAL_BYTES:
            self.warn('关联代码超过 1 MiB，其余模块未展开。')
            return None
        try:
            tree = ast.parse(source['content'], filename=filename)
            if sum(1 for _ in ast.walk(tree)) > MAX_AST_NODES:
                raise ValueError('代码结构过大')
        except (SyntaxError, ValueError, RecursionError) as exc:
            if required:
                raise SourceError('入口代码无法解析，请检查 Python 语法或代码大小。', 422) from exc
            self.warn(filename + ' 无法解析，未展开。')
            return None
        self.total_bytes += source['size']
        self.files[filename] = (source, tree)
        return filename

    def module(self, file, name, level=0):
        parts = name.split('.') if name else []
        if not all(part.isidentifier() for part in parts):
            return None
        parent = PurePosixPath(file).parent
        bases = [parent, PurePosixPath(self.spec['main_file']).parent, PurePosixPath('.')]
        if level:
            for _ in range(level - 1):
                if parent == PurePosixPath('.'):
                    return None
                parent = parent.parent
            bases = [parent]
        for base in dict.fromkeys(bases):
            path = base.joinpath(*parts)
            for candidate in (str(path) + '.py', str(path / '__init__.py')):
                if self.read(candidate):
                    return candidate
        return None

    def discover(self):
        self.read(self.spec['main_file'], required=True)
        index = 0
        while index < len(self.files):
            filename = list(self.files)[index]
            index += 1
            for node in ast.walk(self.files[filename][1]):
                if isinstance(node, ast.Import):
                    for item in node.names:
                        self.module(filename, item.name)
                elif isinstance(node, ast.ImportFrom):
                    module = self.module(filename, node.module or '', node.level)
                    if not module or module.endswith('__init__.py'):
                        for item in node.names:
                            if item.name != '*':
                                child = '.'.join(filter(None, (node.module, item.name)))
                                self.module(filename, child, node.level)


def description_sources(spec):
    """Use declared purpose and named operations, never the contents of SQL, arguments or literals."""
    sources = TaskSources(spec)
    sources.discover()
    rows = [dict(label='任务', text=f"名称 {spec.get('task_name') or spec['pid']}，入口 {spec['main_file']}。")]
    try:
        readme = read_source(spec, 'README.md')
    except SourceError:
        readme = {}
    if readme.get('kind') == 'text' and readme['content'].strip():
        rows.append(dict(label='随代码发布的说明', text=readme['content'][:1800]))
    for filename, (_, tree) in sources.files.items():
        details = []
        doc = ast.get_docstring(tree, clean=True)
        if doc:
            details.append(doc[:350])
        # Declarations and call sites suggest intent. Sorting by location retains
        # the author's order without claiming these branches ran in production.
        calls = {}
        functions = []
        for node in sorted(ast.walk(tree), key=lambda item: getattr(item, 'lineno', 0)):
            if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef)) and len(functions) < 8:
                summary = (ast.get_docstring(node) or '').splitlines()
                functions.append(node.name + (' — ' + summary[0][:120] if summary else ''))
            if isinstance(node, ast.Call):
                name = call_name(node.func)
                if name and len(calls) < 20:
                    label, kind = operation(name)
                    calls[name] = name if kind == 'call' else f'{name}（{label}）'
        if functions:
            details.append('定义：' + '、'.join(functions))
        if calls:
            details.append('调用：' + '、'.join(calls.values()))
        if details:
            rows.append(dict(label=filename, text='\n'.join(details)))
    return rows
