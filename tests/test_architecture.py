"""Dependency checks include function-local imports without importing the application."""
import ast
from graphlib import TopologicalSorter
from importlib.util import resolve_name
from pathlib import Path
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]


def imports(nodes, package):
    for node in nodes:
        if isinstance(node, ast.Import):
            for item in node.names:
                yield item.name
        elif isinstance(node, ast.ImportFrom):
            module = resolve_name('.' * node.level + (node.module or ''), package)
            yield module
            for item in node.names:
                yield f'{module}.{item.name}'


def dependency_graph():
    graph, eager = {}, {}
    for path in (ROOT / 'app').rglob('*.py'):
        name = '.'.join(path.relative_to(ROOT).with_suffix('').parts)
        module = name.removesuffix('.__init__')
        tree = ast.parse(path.read_bytes(), filename=str(path))
        package = name.rpartition('.')[0]
        graph[module] = set(imports(ast.walk(tree), package))
        eager[module] = set(imports(tree.body, package))
    return graph, eager


def reciprocal_pairs(graph):
    return {(source, target) for source, targets in graph.items()
            for target in targets if source < target and source in graph.get(target, ())}


# Existing edges are tracked by name. Removing a pair never buys another one.
KNOWN_PAIRS = {
    ('app.api.operations', 'app.api.task.views'),
    ('app.bootstrap.gitlab_tasks', 'app.bootstrap.gitlab_updates'),
    ('app.bootstrap.gitlab_updates', 'app.bootstrap.gitlab_webhook'),
    ('app.bootstrap.nacos_config', 'app.common.nacos'),
    ('app.bootstrap.permissions', 'app.bootstrap.task_access'),
}


class ArchitectureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.graph, cls.eager = dependency_graph()

    def test_detects_local_relative_and_aliased_imports(self):
        tree = ast.parse('def f():\n    from .. import api as views\n    from .core import _configuration_lock')
        names = set(imports(ast.walk(tree), 'app.bootstrap'))
        self.assertIn('app.api', names)
        self.assertIn('app.bootstrap.core._configuration_lock', names)
        self.assertEqual(reciprocal_pairs({'a': {'b', 'c'}, 'b': {'a'}, 'c': set()}), {('a', 'b')})

    def test_no_new_reciprocal_imports_including_local_imports(self):
        self.assertEqual(reciprocal_pairs(self.graph) - KNOWN_PAIRS, set())

    def test_top_level_imports_have_no_cycles(self):
        dependencies = {module: (targets & self.eager.keys()) - {module}
                        for module, targets in self.eager.items()}
        # CycleError reports the full path, including cycles of three or more modules.
        TopologicalSorter(dependencies).prepare()

    def test_background_modules_do_not_depend_on_http_handlers(self):
        for module, targets in self.graph.items():
            if module.startswith(('app.bootstrap', 'app.shared')):
                self.assertFalse({t for t in targets if t == 'app.api' or t.startswith('app.api.')}, module)

    def test_shared_rules_and_lock_have_no_application_or_driver_dependencies(self):
        for module, targets in self.graph.items():
            if module.startswith('app.shared') or module in {
                'app.bootstrap.coordination', 'app.bootstrap.dispatch_capacity', 'app.bootstrap.dispatch_spec',
            }:
                external = {t for t in targets if t.split('.')[0] not in sys.stdlib_module_names
                            and not t.startswith('app.shared.')}
                self.assertEqual(external, set(), module)

    def test_scheduler_is_not_a_dependency_of_state_or_invocation_resolution(self):
        for name in ('admission', 'running_state', 'invocation_resolver'):
            for target in self.graph['app.bootstrap.' + name]:
                self.assertNotIn(target, {'app.bootstrap.core', 'app.bootstrap.execution_requests',
                                          'app.bootstrap.dispatch_control', 'app.extensions'}, name)
        for source, targets in self.graph.items():
            self.assertFalse(targets.intersection({
                'app.bootstrap.core._configuration_lock', 'app.bootstrap.core.serialized_configuration',
                'app.bootstrap.global_vars.runnings', 'app.bootstrap.global_vars.ignores',
            }), source)

    def test_registration_and_recovery_do_not_import_the_scheduler_entry_point(self):
        for name in ('schedule_sync', 'scheduler_registration', 'scheduler_events',
                     'schedule_scope', 'operations', 'downtime', 'execution_recovery'):
            self.assertNotIn('app.bootstrap.core', self.graph['app.bootstrap.' + name], name)
        for name in ('operations', 'execution_recovery'):
            self.assertNotIn('app.bootstrap.schedule_sync', self.graph['app.bootstrap.' + name], name)
        recovery = self.graph['app.bootstrap.execution_recovery']
        self.assertFalse(recovery.intersection({
            'app.extensions', 'app.bootstrap.operations', 'app.bootstrap.execution',
            'app.bootstrap.execution_requests', 'app.bootstrap.task_packages',
        }))

    def test_registry_and_release_coordination_are_independent_of_package_workflows(self):
        blocked = {'app.bootstrap.task_packages', 'app.bootstrap.gitlab_tasks', 'app.bootstrap.core',
                   'app.bootstrap.operations', 'app.extensions'}
        for name in ('version_registry', 'release_coordinator', 'release_builder', 'release_files',
                     'task_loader', 'invocation_resolver', 'execution_requests'):
            targets = self.graph['app.bootstrap.' + name]
            self.assertNotIn('app.bootstrap.task_packages', targets, name)
            if name in ('version_registry', 'release_coordinator', 'release_builder', 'release_files'):
                self.assertFalse(targets & blocked, name)
        registry = self.graph['app.bootstrap.version_registry']
        self.assertFalse(registry & {
            'app.bootstrap.task_loader', 'app.bootstrap.release_coordinator', 'app.bootstrap.release_builder',
            'app.bootstrap.schedule_sync', 'app.bootstrap.admission', 'app.bootstrap.release_controls',
        })
        self.assertNotIn('app.bootstrap.database', self.graph['app.bootstrap.release_coordinator'])
