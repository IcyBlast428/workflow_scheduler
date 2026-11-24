"""Directory-backed owner choices do not expose or accept mail addresses."""

import os
import unittest
from unittest.mock import patch

from app.bootstrap import owner_directory as directory


class OwnerDirectoryTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {
            'WFS_OWNER_DIRECTORY_DB_ID': 'contact_directory',
            'WFS_CONNECTIONS_KEY': 'owner-directory-test-key',
        })
        env.start()
        self.addCleanup(env.stop)
        database = patch.object(directory, 'NewDB')
        self.new_db = database.start()
        self.addCleanup(database.stop)
        self.db = self.new_db.return_value.__enter__.return_value
        self.db.dialect = 'mysql'
        self.db.query.return_value = [
            ('陈小明', 'ming-one@example.invalid'),
            ('陈小明', 'ming-two@example.invalid'),
            ('陈小明', 'ming-one@EXAMPLE.INVALID'),
            ('林小云', 'yun@example.invalid'),
            ('格式无效', 'target@example.invalid, injected@example.invalid'),
            ('带换行', 'target@example.invalid\nBcc: injected@example.invalid'),
            ('无地址', ''),
        ]

    def test_options_distinguish_duplicate_names_and_skip_bad_addresses(self):
        options = directory.owner_options()
        self.assertTrue(options['configured'])
        self.assertEqual(len(options['items']), 3)
        self.assertEqual(len({item['label'] for item in options['items']}), 3)
        self.assertNotIn('example.invalid', repr(options))
        self.assertNotIn('ming-one', repr(options))
        self.new_db.assert_called_once_with('contact_directory')
        self.db.query.assert_called_once_with(directory._CONTACT_SQL)

        namesakes = [item for item in options['items'] if item['name'] == '陈小明']
        self.assertEqual(directory.resolve_owner_emails([namesakes[0]['id']]), ['ming-one@example.invalid'])
        self.db.query.return_value[0] = ('陈小明', 'changed@example.invalid')
        self.db.query.return_value.pop(2)
        self.assertEqual(directory.resolve_owner_emails([item['id'] for item in namesakes]), ['ming-two@example.invalid'])

    def test_validates_selection_and_uses_directory_names(self):
        contacts = directory.owner_options()['items']
        ids = [item['id'] for item in contacts]
        form = {'owner_ids': [ids[0], ids[1], ids[0]], 'owner': 'arbitrary', 'owner_email_on_failure': True}
        directory.normalize_owner_settings(form, {}, allow_legacy_owner=False)
        self.assertEqual(form['owner_ids'], ids[:2])
        self.assertEqual(form['owner'], '、'.join(item['name'] for item in contacts[:2]))
        self.assertTrue(form['owner_email_on_failure'])
        self.assertFalse(form['owner_email_on_success'])

        for invalid in ({'owner_ids': ['external@example.invalid']}, {'owner_ids': ['a' * 64]},
                        {'owner': 'arbitrary'}, {'owner_email_on_failure': True}):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                directory.normalize_owner_settings(invalid, {}, allow_legacy_owner=False)

    def test_legacy_and_unchanged_selection_survive_unavailable_directory(self):
        choice = directory.owner_options()['items'][0]
        self.new_db.reset_mock()
        self.new_db.side_effect = RuntimeError('offline')
        legacy = {'owner_ids': [], 'owner': '旧负责人'}
        directory.normalize_owner_settings(legacy, {'owner': '旧负责人'}, allow_legacy_owner=False)
        self.assertEqual(legacy['owner'], '旧负责人')
        self.assertFalse(legacy['owner_email_on_failure'])

        previous = {'owner_ids': [choice['id']], 'owner': choice['name']}
        form = {}
        directory.normalize_owner_settings(form, previous, allow_legacy_owner=False)
        self.assertEqual(form['owner_ids'], previous['owner_ids'])
        self.assertEqual(form['owner'], previous['owner'])
        self.new_db.assert_not_called()
        with self.assertRaises(directory.OwnerDirectoryUnavailable):
            directory.normalize_owner_settings({'owner_email_on_success': True}, previous, allow_legacy_owner=False)
        cleared = {'owner_ids': []}
        directory.normalize_owner_settings(cleared, previous, allow_legacy_owner=False)
        self.assertEqual(cleared['owner'], '')

    def test_unconfigured_directory_is_distinct_from_connection_failure(self):
        with patch.dict(os.environ, {'WFS_OWNER_DIRECTORY_DB_ID': ''}):
            self.assertEqual(directory.owner_options(), {'configured': False, 'items': []})
        self.new_db.side_effect = RuntimeError('private database error')
        with self.assertRaises(directory.OwnerDirectoryUnavailable) as error:
            directory.owner_options()
        self.assertNotIn('private database error', str(error.exception))
