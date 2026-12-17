"""Safety checks for the opt-in Docker drill. No Docker daemon required."""
import os
import unittest
from unittest.mock import patch

from scripts import stability_drill as drill


class DrillTests(unittest.TestCase):
    def test_default_and_shared_databases_are_rejected_before_connecting(self):
        with patch.object(drill.psycopg, 'connect') as connect, patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(RuntimeError):
                drill.verify_cluster()
            os.environ.update(WFS_CI_POSTGRES='true', PGDATABASE='wfstest', PGHOST='127.0.0.1',
                              PGPASSWORD='unused', DRILL_CLUSTER='drill_' + 'a' * 24)
            for port in ('15433', '5432'):
                os.environ['PGPORT'] = port
                with self.assertRaises(RuntimeError):
                    drill.verify_cluster()
            connect.assert_not_called()

    def test_outage_requires_matching_database_identity_before_any_changes(self):
        with (patch.object(drill.psycopg, 'connect') as connect,
              patch.object(drill, 'connection_options', return_value={}),
              patch.dict(os.environ, DRILL_CLUSTER='drill_' + 'a' * 24)):
            db = connect.return_value.__enter__.return_value
            db.execute.return_value.fetchone.return_value = ('another_cluster',)
            with self.assertRaises(RuntimeError), drill.disconnected():
                self.fail('Unexpected changes to a different cluster')
            db.execute.assert_called_once_with('SHOW cluster_name')

    def test_warmup_excluded_and_growth_flagged(self):
        base = dict(rss_mib=80, threads=4, descriptors=8, idle=3)
        readings = [dict(base, rss_mib=20)] * 12 + [base] * 24
        self.assertTrue(drill.growth(readings)['within_limits'])
        for key in base:
            changed = readings[:24] + [dict(base, **{key: base[key] + 20})] * 12
            self.assertFalse(drill.growth(changed)['within_limits'], key)
