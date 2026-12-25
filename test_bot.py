import json
import unittest
from datetime import date
from unittest.mock import patch

from bot import TrafficGate, handle_update, search, view
from schedule import demo, parse_timetable


class BotTest(unittest.TestCase):
    def setUp(self):
        self.today = date(2030, 1, 7)
        self.groups = parse_timetable(json.dumps(demo(self.today)))

    def test_exact_translit_and_keyboard_search(self):
        for query in ('ИТ-101', 'ит101', 'it101', 'bn101'):
            text, rows = search(self.groups, query)
            self.assertEqual(text, 'Группа ИТ-101')
            self.assertEqual(rows[0][0]['callback_data'], 'schedule:it-101')

    def test_partial_faculty_and_all(self):
        text, rows = search(self.groups, 'ИТ')
        self.assertIn('Групп: 2', text)
        self.assertEqual({row[0]['callback_data'] for row in rows[:2]}, {'menu:it-101', 'menu:it-102'})
        self.assertIn('Групп: 1', search(self.groups, 'Механика')[0])
        self.assertIn('Групп: 3', view(self.groups, 'all:0', self.today)[0])

    def test_invalid_queries(self):
        self.assertIn('Введите', search(self.groups, 'Я'*50)[0])
        self.assertIn('не найдена', search(self.groups, 'несуществующая')[0])
        self.assertIn('Введите', view(self.groups, 'menu:bad', self.today)[0])

    def test_today_tomorrow_weeks_and_exam(self):
        for action, subject in (('today:it-101','Математика'), ('tomorrow:it-101','Программирование'),
                                ('week:0:it-101','Математика'), ('week:1:it-101','Физика'),
                                ('exams:it-101','Экзамен'), ('date:2030-01-08:it-101','Программирование')):
            self.assertIn(subject, view(self.groups, action, self.today)[0])
        self.assertNotIn('Физика', view(self.groups, 'week:0:it-101', self.today)[0])
        self.assertIn('нет опубликованных', view(self.groups, 'today:it-102', self.today)[0])

    def test_day_navigation_and_callback_length(self):
        text, rows = view(self.groups, 'days:0:it-101', self.today)
        self.assertIn('Выберите день', text)
        self.assertEqual(rows[0][0]['callback_data'], 'date:2030-01-07:it-101')
        for action in ('days:1:it-101','all:0','menu:it-101','week:1:it-101'):
            for row in view(self.groups, action, self.today)[1]:
                for item in row:
                    self.assertLessEqual(len(item['callback_data'].encode()), 64)

    def test_rate_limit(self):
        gate = TrafficGate(limit=2, window=10, capacity=2)
        self.assertTrue(gate.allow(1, 0)); self.assertTrue(gate.allow(1, 1))
        self.assertFalse(gate.allow(1, 2)); self.assertTrue(gate.allow(2, 2))
        self.assertFalse(gate.allow(3, 3)); self.assertTrue(gate.allow(3, 12))

    def test_fake_telegram_and_private_only(self):
        class FakeSource:
            def load(inner_self):
                return self.groups
        message = {'message': {'chat': {'id': 42, 'type': 'private'}, 'text': 'ИТ-101'}}
        with patch('bot.telegram_call') as call:
            handle_update('fake', message, FakeSource(), self.today)
            self.assertEqual(call.call_args.args[1], 'sendMessage')
            self.assertEqual(call.call_args.kwargs['chat_id'], 42)
            self.assertIn('ИТ-101', call.call_args.kwargs['text'])
        message['message']['chat']['type'] = 'group'
        with patch('bot.telegram_call') as call:
            handle_update('fake', message, FakeSource(), self.today)
            call.assert_not_called()

    def test_source_error_no_fabricated_schedule(self):
        class BadSource:
            def load(self):
                raise OSError('internal failure')
        message = {'message': {'chat': {'id': 42, 'type': 'private'}, 'text': 'ИТ-101'}}
        with patch('bot.telegram_call') as call:
            handle_update('fake', message, BadSource(), self.today)
            self.assertIn('Не удалось', call.call_args.kwargs['text'])
            self.assertNotIn('internal failure', call.call_args.kwargs['text'])


if __name__ == '__main__':
    unittest.main()
