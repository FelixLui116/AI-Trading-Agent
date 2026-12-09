import json
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from scanner.stock_monitor_worker import expected_dates
from trading_team.tradingview import calendar_for, merge_calendars, session_for

ROOT = Path(__file__).resolve().parent.parent
CALENDARS = ROOT / 'data/calendars'
LONDON, NEW_YORK = ZoneInfo('Europe/London'), ZoneInfo('America/New_York')
# NYSE Group announcement 2025-12-23 (see nasdaq-2027.json sources).
CLOSED_2027 = ['2027-01-01', '2027-01-18', '2027-02-15', '2027-03-26', '2027-05-31',
               '2027-06-18', '2027-07-05', '2027-09-06', '2027-11-25', '2027-12-24']


def london_run(day):
    """Daily research run: 13:30 Europe/London, following UK summer time."""
    return datetime.combine(day, datetime.min.time().replace(hour=13, minute=30), LONDON)


def utc(*args):
    return datetime(*args, tzinfo=timezone.utc)


class Calendar2027FileTests(unittest.TestCase):
    def setUp(self):
        self.calendar = json.loads((CALENDARS / 'nasdaq-2027.json').read_text(encoding='utf-8'))
        self.previous = json.loads((CALENDARS / 'nasdaq-2026.json').read_text(encoding='utf-8'))

    def test_same_format_as_2026(self):
        for key in ('schema', 'exchange', 'timezone', 'regular_open', 'regular_close'):
            self.assertEqual(self.calendar[key], self.previous[key])
        self.assertTrue(set(self.previous) <= set(self.calendar))
        self.assertEqual(self.calendar['year'], 2027)

    def test_dates_match_published_schedule(self):
        self.assertEqual(self.calendar['closed_dates'], CLOSED_2027)
        self.assertEqual(self.calendar['early_closes'], {'2027-11-26': '13:00'})
        for key in self.calendar['closed_dates'] + list(self.calendar['early_closes']):
            day = date.fromisoformat(key)
            self.assertEqual(day.year, 2027)
            self.assertLess(day.weekday(), 5, key)
        self.assertFalse(set(self.calendar['closed_dates']) & set(self.calendar['early_closes']))

    def test_source_status_is_explicit(self):
        self.assertTrue(all(s.startswith('https://') for s in self.calendar['sources']))
        self.assertIs(self.calendar['nasdaq_official_verified'], False)
        self.assertIn('Nasdaq had not published', self.calendar['source_status'])

    def test_sessions_holidays_and_early_close(self):
        cal = self.calendar
        self.assertIsNone(session_for(date(2027, 12, 24), cal))  # Christmas observed
        self.assertIsNone(session_for(date(2027, 6, 18), cal))   # Juneteenth observed
        self.assertIsNone(session_for(date(2027, 7, 5), cal))    # Independence Day observed
        self.assertEqual(session_for(date(2027, 12, 31), cal), (utc(2027, 12, 31, 14, 30), utc(2027, 12, 31, 21)))
        self.assertEqual(session_for(date(2027, 11, 26), cal), (utc(2027, 11, 26, 14, 30), utc(2027, 11, 26, 18)))
        with self.assertRaises(ValueError):
            session_for(date(2026, 12, 31), cal)

    def test_us_dst_changes_utc_session_times(self):
        # US summer time 2027: 14 March to 7 November.
        self.assertEqual(session_for(date(2027, 3, 12), self.calendar)[0], utc(2027, 3, 12, 14, 30))
        self.assertEqual(session_for(date(2027, 3, 15), self.calendar)[0], utc(2027, 3, 15, 13, 30))
        self.assertEqual(session_for(date(2027, 11, 5), self.calendar)[0], utc(2027, 11, 5, 13, 30))
        self.assertEqual(session_for(date(2027, 11, 8), self.calendar)[0], utc(2027, 11, 8, 14, 30))


class ScheduleCalendarLoadingTests(unittest.TestCase):
    def test_loader_uses_new_york_year_and_keeps_previous_year(self):
        cal = calendar_for(utc(2027, 1, 4, 13, 30))
        self.assertEqual(cal['years'], [2026, 2027])
        self.assertEqual(cal['year'], 2027)
        self.assertEqual([c['year'] for c in cal['components']], [2026, 2027])
        # 00:30 UTC on 1 Jan is still 31 Dec in New York.
        self.assertEqual(calendar_for(utc(2027, 1, 1, 0, 30))['year'], 2026)

    def test_first_run_of_2027_looks_back_to_december_2026(self):
        now = london_run(date(2027, 1, 4))  # Monday; 08:30 New York, before the open
        daily, hourly = expected_dates(now, calendar_for(now))
        self.assertEqual(daily, '2026-12-31')
        self.assertEqual(hourly, utc(2026, 12, 31, 20, 30))

    def test_london_1330_maps_to_new_york_through_both_dst_shifts(self):
        expected = {date(2027, 3, 12): '08:30',  # both on winter time
                    date(2027, 3, 15): '09:30',  # US moved 14 Mar, UK not yet
                    date(2027, 3, 29): '08:30',  # UK moved 28 Mar
                    date(2027, 11, 1): '09:30',  # UK back 31 Oct, US not yet
                    date(2027, 11, 8): '08:30'}  # US back 7 Nov
        for day, ny in expected.items():
            now = london_run(day)
            self.assertEqual(now.astimezone(NEW_YORK).strftime('%H:%M'), ny, day)
            daily, _ = expected_dates(now, calendar_for(now))
            # The run is never after the open, so the same-day session is not complete.
            self.assertLess(date.fromisoformat(daily), day)

    def test_run_after_holiday_uses_prior_session(self):
        now = london_run(date(2027, 11, 29))  # Monday after Thanksgiving week
        daily, hourly = expected_dates(now, calendar_for(now))
        self.assertEqual(daily, '2027-11-26')
        self.assertEqual(hourly, utc(2027, 11, 26, 17, 30))  # early close at 13:00 ET

    def test_holiday_run_days(self):
        for key in CLOSED_2027:
            day = date.fromisoformat(key)
            self.assertIsNone(session_for(day, calendar_for(london_run(day))), key)

    def test_missing_year_is_not_inferred(self):
        with self.assertRaises(ValueError):
            calendar_for(utc(2029, 6, 1, 12))
        with tempfile.TemporaryDirectory() as directory:
            text = (CALENDARS / 'nasdaq-2027.json').read_text(encoding='utf-8')
            (Path(directory) / 'nasdaq-2027.json').write_text(text, encoding='utf-8')
            cal = calendar_for(utc(2027, 1, 4, 13, 30), directory)
            self.assertEqual(cal['years'], [2027])
            with self.assertRaises(ValueError):
                session_for(date(2026, 12, 31), cal)
            (Path(directory) / 'nasdaq-2028.json').write_text(text, encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'declares year'):
                calendar_for(utc(2028, 3, 1, 12), directory)

    def test_merge_rejects_different_session_definitions(self):
        a = json.loads((CALENDARS / 'nasdaq-2026.json').read_text(encoding='utf-8'))
        b = json.loads((CALENDARS / 'nasdaq-2027.json').read_text(encoding='utf-8'))
        b['timezone'] = 'UTC'
        with self.assertRaises(ValueError):
            merge_calendars([a, b])


if __name__ == '__main__':
    unittest.main()
