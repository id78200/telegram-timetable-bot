import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from schedule import MAX_BYTES, ScheduleSource, demo, parse_timetable


class SourceTest(unittest.TestCase):
    def setUp(self):
        self.raw = demo(date(2030, 1, 7))

    def test_dates_and_schema(self):
        groups = parse_timetable(json.dumps(self.raw))
        self.assertEqual(len(groups), 3)
        self.assertEqual(groups['it-101'].lessons[0].day, date(2030, 1, 7))
        self.assertEqual(groups['it-101'].exams[0].kind, 'Экзамен')

    def test_schema_rejects_bad_inputs(self):
        bad = [None, {}, {'version': 2, 'groups': []}, {'version': 1, 'groups': [{'id':'foo:bar','name':'Example'}]}]
        for raw in bad:
            with self.subTest(raw=raw), self.assertRaises((ValueError, TypeError)):
                parse_timetable(json.dumps(raw))
        self.raw['groups'].append(self.raw['groups'][0])
        with self.assertRaises(ValueError):
            parse_timetable(json.dumps(self.raw))

    def test_bad_date_and_time(self):
        lesson = self.raw['groups'][0]['lessons'][0]
        for field, invalid in [('date','2030-02-31'), ('start','25:00'), ('end','08:00'), ('pair', True)]:
            with self.subTest(field=field):
                old, lesson[field] = lesson[field], invalid
                with self.assertRaises(ValueError):
                    parse_timetable(json.dumps(self.raw))
                lesson[field] = old

    def test_local_cache_and_reload(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'data.json'
            path.write_text(json.dumps(self.raw))
            source = ScheduleSource(path=path, ttl=30)
            with patch('schedule.time.monotonic', return_value=100):
                self.assertEqual(len(source.load()), 3)
                path.write_text(json.dumps({'version':1,'groups':[]}))
                self.assertEqual(len(source.load()), 3)
            with patch('schedule.time.monotonic', return_value=131):
                self.assertEqual(source.load(), {})

    def test_payload_limit(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'big.json'
            path.write_bytes(b' '*(MAX_BYTES+1))
            with self.assertRaises(ValueError):
                ScheduleSource(path=path).load()

    def test_config_unsafe_urls_rejected(self):
        for url in ('http://example.org/data', 'file:///etc/passwd', 'https://a:b@example.org/data', 'https://example.org#fragment'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                ScheduleSource(url=url)
        with self.assertRaises(ValueError):
            ScheduleSource(path='a', url='https://example.org')
        with self.assertRaises(ValueError):
            ScheduleSource(path='a', ttl=1)


if __name__ == '__main__':
    unittest.main()
