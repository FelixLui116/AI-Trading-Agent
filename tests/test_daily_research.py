from datetime import datetime, timezone
from pathlib import Path
import json
import tempfile
import unittest

from scanner.daily_research import skip_reason


class DailyResearchSkipTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.dir = Path(self.temp.name)
        (self.dir / 'nasdaq-2027.json').write_text(json.dumps(
            {'year': 2027, 'closed_dates': ['2027-01-01']}), encoding='utf-8')

    def tearDown(self):
        self.temp.cleanup()

    def test_weekend_is_skipped(self):
        # Saturday 2027-01-02 13:30 London = 08:30 New York.
        moment = datetime(2027, 1, 2, 13, 30, tzinfo=timezone.utc)
        self.assertEqual(skip_reason(moment, self.dir), 'WEEKEND 2027-01-02')

    def test_closed_date_is_skipped(self):
        moment = datetime(2027, 1, 1, 13, 30, tzinfo=timezone.utc)
        self.assertEqual(skip_reason(moment, self.dir), 'MARKET_CLOSED 2027-01-01')

    def test_missing_year_is_skipped_not_inferred(self):
        moment = datetime(2028, 1, 4, 13, 30, tzinfo=timezone.utc)
        self.assertEqual(skip_reason(moment, self.dir), 'NO_VERIFIED_CALENDAR 2028')

    def test_open_day_runs(self):
        moment = datetime(2027, 1, 4, 13, 30, tzinfo=timezone.utc)
        self.assertIsNone(skip_reason(moment, self.dir))

    def test_new_york_date_used_not_utc(self):
        # 02:00 UTC Saturday is still Friday evening in New York.
        moment = datetime(2027, 1, 9, 2, 0, tzinfo=timezone.utc)
        self.assertIsNone(skip_reason(moment, self.dir))


if __name__ == '__main__':
    unittest.main()
