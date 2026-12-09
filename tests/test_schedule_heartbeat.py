from datetime import date, datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from scanner import schedule_heartbeat as hb

ROOT = Path(__file__).resolve().parent.parent
CAL = {2026: {'2026-01-01', '2026-11-26', '2026-12-25'}}


def utc(*args):
    return datetime(*args, tzinfo=timezone.utc)


class ScheduleHeartbeatTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.log = self.tmp / 'heartbeats.jsonl'

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def run_at(self, start, status='COMPLETED', finish_after=40):
        event = hb.record('start', now=start, path=self.log, calendars=CAL)
        if status:
            hb.record('finish', now=start + timedelta(minutes=finish_after), status=status, path=self.log, calendars=CAL)
        return event

    def state(self, now):
        return hb.evaluate(now, hb.summarize_runs(hb.read_events(self.log)), CAL)

    def test_slot_follows_london_summer_and_winter_time(self):
        self.assertEqual(hb.slot_time(date(2026, 7, 1)), utc(2026, 7, 1, 12, 30))
        self.assertEqual(hb.slot_time(date(2026, 12, 9)), utc(2026, 12, 9, 13, 30))
        # Clocks change 2026-03-29 and 2026-10-25 in London.
        self.assertEqual(hb.slot_time(date(2026, 3, 30)), utc(2026, 3, 30, 12, 30))
        self.assertEqual(hb.slot_time(date(2026, 10, 26)), utc(2026, 10, 26, 13, 30))

    def test_holidays_and_weekends_are_not_expected(self):
        slot, _ = hb.latest_slot(utc(2026, 12, 25, 16), CAL)
        self.assertEqual(slot, utc(2026, 12, 24, 13, 30))  # early-close day still runs
        slot, _ = hb.latest_slot(utc(2026, 12, 13, 16), CAL)  # Sunday
        self.assertEqual(slot, utc(2026, 12, 11, 13, 30))
        self.assertEqual(hb.next_slot(utc(2026, 12, 24, 14), CAL), utc(2026, 12, 28, 13, 30))

    def test_missing_calendar_year_is_reported_not_inferred(self):
        result = hb.evaluate(utc(2027, 1, 4, 15), [], CAL)
        self.assertEqual(result['state'], 'NO_CALENDAR')
        self.assertTrue(result['alert'])

    def test_no_start_after_grace_is_missed(self):
        self.run_at(utc(2026, 12, 8, 13, 30))
        self.assertEqual(self.state(utc(2026, 12, 9, 13, 45))['state'], 'WAITING_START')
        result = self.state(utc(2026, 12, 9, 14, 31))
        self.assertEqual(result['state'], 'MISSED')
        self.assertTrue(result['alert'])
        self.assertIn('離線', result['message'])

    def test_before_todays_slot_reports_previous_trading_day(self):
        self.run_at(utc(2026, 12, 8, 13, 31))
        result = self.state(utc(2026, 12, 9, 10))
        self.assertEqual(result['state'], 'COMPLETED')
        self.assertFalse(result['alert'])

    def test_never_ran(self):
        result = self.state(utc(2026, 12, 9, 15))
        self.assertEqual(result['state'], 'NEVER_RAN')
        self.assertTrue(result['alert'])

    def test_running_without_heartbeat_becomes_stalled(self):
        self.run_at(utc(2026, 12, 9, 13, 30), status=None)
        hb.record('beat', now=utc(2026, 12, 9, 13, 50), role='小森', status='OK', path=self.log, calendars=CAL)
        self.assertEqual(self.state(utc(2026, 12, 9, 15))['state'], 'RUNNING')
        result = self.state(utc(2026, 12, 9, 17))
        self.assertEqual(result['state'], 'STALLED')
        self.assertTrue(result['alert'])

    def test_failed_and_partial_runs(self):
        self.run_at(utc(2026, 12, 9, 13, 30), status='FAILED')
        self.assertEqual(self.state(utc(2026, 12, 9, 15))['state'], 'FAILED')
        self.assertTrue(self.state(utc(2026, 12, 9, 15))['alert'])
        self.run_at(utc(2026, 12, 10, 13, 30), status='PARTIAL')
        result = self.state(utc(2026, 12, 10, 15))
        self.assertEqual(result['state'], 'PARTIAL')
        self.assertFalse(result['alert'])

    def test_slightly_early_start_counts_for_today(self):
        event = self.run_at(utc(2026, 12, 9, 13, 25))
        self.assertEqual(event['slot'], '2026-12-09T13:30:00Z')

    def test_finish_requires_running_run_and_valid_status(self):
        with self.assertRaises(ValueError):
            hb.record('finish', now=utc(2026, 12, 9, 14), status='COMPLETED', path=self.log, calendars=CAL)
        hb.record('start', now=utc(2026, 12, 9, 13, 30), path=self.log, calendars=CAL)
        with self.assertRaises(ValueError):
            hb.record('finish', now=utc(2026, 12, 9, 14), status='APPROVED', path=self.log, calendars=CAL)

    def test_torn_log_line_keeps_earlier_runs(self):
        self.run_at(utc(2026, 12, 9, 13, 30))
        with self.log.open('a', encoding='utf-8') as handle:
            handle.write('{"schema": "schedule-heart')
        self.assertEqual(self.state(utc(2026, 12, 9, 15))['state'], 'COMPLETED')

    def test_missed_history_lists_trading_days_only(self):
        self.assertEqual(hb.missed_history(utc(2026, 12, 9, 15), [], CAL), [])
        self.run_at(utc(2026, 12, 3, 13, 30))
        self.run_at(utc(2026, 12, 9, 13, 30))
        runs = hb.summarize_runs(hb.read_events(self.log))
        # 12-05/06 weekend skipped; days before the first heartbeat are not counted.
        missed = hb.missed_history(utc(2026, 12, 9, 15), runs, CAL)
        self.assertEqual(missed, ['2026-12-08', '2026-12-07', '2026-12-04'])

    def test_snapshot_publishes_read_only_script(self):
        self.run_at(utc(2026, 12, 9, 13, 30))
        snap = hb.snapshot(utc(2026, 12, 9, 15), hb.read_events(self.log), CAL)
        self.assertFalse(snap['order_authorized'])
        hb.publish(snap, [self.tmp])
        text = (self.tmp / 'schedule-status-data.js').read_text(encoding='utf-8')
        self.assertTrue(text.startswith('window.OFFICE_SCHEDULE = '))
        self.assertIn('2026-12-25', text)

    @unittest.skipUnless(shutil.which('node'), 'node not installed')
    def test_dashboard_evaluation_matches_python(self):
        self.run_at(utc(2026, 12, 7, 13, 30))
        hb.record('start', now=utc(2026, 12, 8, 13, 30), path=self.log, calendars=CAL)
        self.run_at(utc(2026, 7, 1, 12, 31), status='FAILED')
        snap = hb.snapshot(utc(2026, 12, 8, 14), hb.read_events(self.log), CAL)
        runs = hb.summarize_runs(hb.read_events(self.log))
        moments = [utc(2026, 7, 1, 13), utc(2026, 7, 2, 12, 40), utc(2026, 7, 2, 13, 31), utc(2026, 12, 7, 10),
                   utc(2026, 12, 7, 15), utc(2026, 12, 8, 15), utc(2026, 12, 8, 17), utc(2026, 12, 9, 13, 50),
                   utc(2026, 12, 9, 14, 31), utc(2026, 12, 25, 16), utc(2026, 12, 27, 9), utc(2027, 1, 4, 15)]
        script = ROOT / 'sites/pixel-ai-office/dist/schedule-status.js'
        code = ('const m=require(process.argv[1]);const s=JSON.parse(process.argv[2]);'
                'console.log(JSON.stringify(JSON.parse(process.argv[3]).map(t=>[m.evaluateSchedule(s,Date.parse(t)).state,'
                'm.scheduleMissed(s,Date.parse(t))])))')
        out = subprocess.run(['node', '-e', code, str(script), json.dumps(snap), json.dumps([hb.iso(t) for t in moments])],
                             capture_output=True, text=True, check=True).stdout
        expected = [[hb.evaluate(t, runs, CAL)['state'], hb.missed_history(t, runs, CAL)] for t in moments]
        self.assertEqual(json.loads(out), expected)


if __name__ == '__main__':
    unittest.main()
