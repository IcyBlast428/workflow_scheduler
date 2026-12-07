import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from scripts import package_release as package
from scripts import deploy


class ReleasePackageTests(unittest.TestCase):
    def test_git_line_endings_preserve_integrity_but_content_changes_fail(self):
        for original in (b'first\r\nsecond\r\n', b'first\r\nsecond\n'):
            with self.subTest(original=original), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                entry = package.file_record('index.html', original)
                (root/'PACKAGE-MANIFEST.json').write_text(json.dumps({'files': [entry]}))
                for changed in (original, original.replace(b'\r\n', b'\n'),
                                original.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')):
                    (root/'index.html').write_bytes(changed)
                    deploy.verify_package(root)
                (root/'index.html').write_bytes(b'first\nmodified\n')
                with self.assertRaises(ValueError):
                    deploy.verify_package(root)

    def test_binary_and_legacy_records_keep_exact_hash_checks(self):
        for original in (b'\x00first\r\n', b'\xfffirst\r\n'):
            entry = package.file_record('driver.so', original)
            self.assertNotIn('sha256_lf', entry)
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root/'PACKAGE-MANIFEST.json').write_text(json.dumps({'files': [entry]}))
                (root/'driver.so').write_bytes(original.replace(b'\r\n', b'\n'))
                with self.assertRaises(ValueError):
                    deploy.verify_package(root)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            entry = package.file_record('legacy.txt', b'first\r\n')
            del entry['sha256_lf']
            (root/'PACKAGE-MANIFEST.json').write_text(json.dumps({'files': [entry]}))
            (root/'legacy.txt').write_bytes(b'first\n')
            with self.assertRaises(ValueError):
                deploy.verify_package(root)

    def test_local_secrets_and_runtime_files_are_excluded(self):
        for name in ('data/environment.json', '.env.local', 'deploy/root-test/runtime.env',
                     '.github/workflows/ci.yml', '.github/CODEOWNERS',
                     'frontend/node_modules/dep.js', 'app/__pycache__/test.pyc',
                     'frontend/test-results/output.png', 'wfs-scheduler.service', 'deploy/root-test/wfs-scheduler.service', 'deploy/root-test/wfs.service', '../app/run.py', 'app/jobs/private/main.py'):
            self.assertFalse(package.permitted(name), name)
        self.assertTrue(package.permitted('app/dist/static/index-new.js'))
        self.assertTrue(package.permitted('scripts/deploy.py'))

    def test_release_omits_retired_leftovers_but_keeps_current_launchers_sdk_and_odbc(self):
        retained = {
            'START-HERE.md': b'guide', 'deploy.sh': b'#!/bin/bash\n',
            'scripts/deploy.py': b'print(1)', 'schema/gauss.sql': b'-- schema',
            'scripts/frontend_assets.py': b'pass',
            'app/dist/index.html': b'<script src="/static/current.js" type="module"></script>',
            'app/dist/.vite/manifest.json': b'{"index.html": {"file": "static/current.js"}}',
            'app/dist/static/current.js': b'console.log(1)',
            'app/dist/unsupported-browser.html': b'unsupported',
            'scripts/serve.py': b'print(1)', 'wfs.service': b'[Service]',
            'requirements-linux-py312.lock': b'# lock', 'run.py': b'app = object()',
            'backend_dev_runner.py': b'from run import app',
            'scripts/local_postgres.py': b'pass', 'scripts/local_service.sh': b'#!/bin/bash\n',
            'scripts/install_systemd.py': b'pass', 'scripts/setup_root_test.py': b'pass',
            'scripts/build_task_sdk.py': b'pass', 'app/bootstrap/shared_sdk.py': b'pass',
            'app/common/database.py': b'pass', 'requirements-databases.txt': b'# drivers',
            'app/config/driver/dws_odbc/lib/odbc/psqlodbcw.so': b'odbc-driver',
        }
        retired = {name: b'retired leftover' for name in (
            'run.sh', 'run.bat', 'scripts/deploy_release.sh', 'app/config/driver/gsjdbc4.jar', 'deploy/root-test/wfs.service')}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, blob in (retained | retired).items():
                path = root/name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(blob)
            names = '\0'.join(retained | retired).encode()
            with patch.object(package.subprocess, 'check_output', return_value=names):
                payload, sanitized = package.collect(root)
            self.assertEqual(payload, retained)
            self.assertEqual(sanitized, [])

            # A stale launch page must fail even if its old chunk remains in the checkout.
            old = 'app/dist/static/old.js'
            (root/old).write_text('console.log(0)')
            (root/'app/dist/index.html').write_text('<script type="module" src="/static/old.js"></script>')
            with patch.object(package.subprocess, 'check_output', return_value=names + b'\0' + old.encode()):
                with self.assertRaisesRegex(ValueError, 'static/current.js'):
                    package.collect(root)

    def test_legacy_templates_do_not_distribute_old_accounts(self):
        text = package.sanitize('app/config/database/db_nacos_conf.py', b'password=secret')
        self.assertNotIn(b'secret', text)
        text = package.sanitize('app/config/wop/production.py', b"profile = {'name':'someone','email':'person@example.com'}")
        self.assertNotIn(b'someone', text)
        self.assertNotIn(b'person@example.com', text)

    def test_snapshot_is_complete_verified_and_never_overwrites(self):
        payload = {'START-HERE.md':b'guide', 'scripts/deploy.py':b'print(1)', 'deploy.sh':b'#!/bin/bash\n'}
        with tempfile.TemporaryDirectory() as directory, patch.object(package, 'collect', return_value=(payload, [])), \
             patch.object(package.subprocess, 'check_output', side_effect=['a'*40+'\n', b' M modified', 'a'*40+'\n', b' M modified']):
            target = Path(directory)/'release.zip'
            result = package.package(target)
            self.assertTrue(result['working_tree_changes'])
            with zipfile.ZipFile(target) as archive:
                manifest = json.loads(archive.read('workflow_scheduler/PACKAGE-MANIFEST.json'))
                for entry in manifest['files']:
                    self.assertEqual(hashlib.sha256(archive.read('workflow_scheduler/'+entry['path'])).hexdigest(), entry['sha256'])
                self.assertEqual(archive.getinfo('workflow_scheduler/deploy.sh').external_attr >> 16 & 0o777, 0o755)
            self.assertEqual(result['sha256'], target.with_suffix('.zip.sha256').read_text().split()[0])
            with self.assertRaises(FileExistsError): package.package(target)


if __name__ == '__main__':
    unittest.main()
