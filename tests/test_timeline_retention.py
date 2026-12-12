"""Timeline memory stays bounded without dropping live processes or changing stored history."""
from datetime import datetime, timedelta
import unittest
from unittest.mock import patch

import test_local_integration
from app.bootstrap import system_metrics as metrics


class TaskTimelineTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 12, 18)
        self.clock = self.enterContext(patch.object(metrics, 'business_now', return_value=self.now))
        self.events = metrics._TaskStartEvents()

    def test_completed_limit_never_evicts_live_work_and_late_completion_does_not_displace_newer_work(self):
        early = self.now - timedelta(hours=1)
        self.events.record('long', start_time=early)
        for n in range(3000):
            start = self.now - timedelta(seconds=3000 - n)
            self.events.record(str(n), start_time=start)
            self.events.complete(str(n), start, start + timedelta(milliseconds=500))
        rows = self.events.recent(self.now - timedelta(minutes=30), include_active=True)
        self.assertEqual(len(rows), 1001)
        self.assertEqual([rows[0]['id'], rows[1]['id'], rows[-1]['id']], ['long', '2000', '2999'])
        self.assertEqual(rows[0]['source'], 'running')
        self.events.complete('long', early)
        self.assertEqual(self.events.recent(datetime.min), rows[1:])
        self.assertEqual(len(self.events._active), 0)

    def test_parallel_starts_in_one_second_match_exact_timestamps_even_when_ending_out_of_order(self):
        first = self.now - timedelta(microseconds=900000)
        second = self.now - timedelta(microseconds=100000)
        self.events.record('pid', task_name='one', start_time=first)
        self.events.record('pid', task_name='two', start_time=second)
        self.events.complete('pid', first)
        rows = self.events.recent(datetime.min)
        self.assertEqual([(r['name'], r['source']) for r in rows], [('one', 'memory'), ('two', 'running')])
        self.assertNotIn('start_time_obj', rows[0])
        rows[0]['name'] = 'changed'
        self.events.complete('pid', str(second))
        self.assertEqual([r['name'] for r in self.events.recent(datetime.min)], ['one', 'two'])

    def test_idle_reads_expire_old_completions_but_publish_active_tasks_past_the_window(self):
        for pid in ('long', 'closed', 'same-start'):
            self.events.record(pid)
        self.events.complete('closed', self.now)
        self.events.complete('same-start', self.now)
        self.clock.return_value += timedelta(hours=7)
        self.assertEqual(self.events.recent(self.clock.return_value - timedelta(minutes=2)), [])
        self.assertEqual([r['id'] for r in self.events.recent(self.clock.return_value, include_active=True)], ['long'])
        self.assertEqual(len(self.events._completed), 0)
        self.events.complete('long', self.now)
        self.assertEqual(self.events.recent(datetime.min, include_active=True), [])
