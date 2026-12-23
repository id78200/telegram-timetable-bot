"""Offline group commands and scheduler; all Telegram calls are mocked."""
import json
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

import bot
from group_schedule import GroupSchedules, parse_settings
from schedule import demo, parse_timetable

TZ = ZoneInfo('Europe/Moscow')
MONDAY = datetime(2030,1,7,7,55,tzinfo=TZ)
GROUP = -10012345
ADMIN = 42
USER = 43
BOT = 99


class FakeTelegram:
    def __init__(self):
        self.calls = []
        self.admins = [{'status':'administrator','user':{'id':ADMIN}}]
        self.member = {'status':'member'}
        self.fail_send = False

    def __call__(self, token, method, **kwargs):
        self.calls.append((method,kwargs))
        if method=='getChatAdministrators': return self.admins
        if method=='getChatMember': return self.member
        if method=='sendMessage':
            if self.fail_send: raise OSError('uncertain send')
            return {'message_id':55}
        raise AssertionError(method)

    @property
    def sends(self):
        return [data for method,data in self.calls if method=='sendMessage']


class Source:
    def __init__(self):
        self.groups = parse_timetable(json.dumps(demo(MONDAY.date())))
        self.fail = False
    def load(self):
        if self.fail: raise OSError('internal source error')
        return self.groups


class GroupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)/'state.sqlite3'
        self.state = GroupSchedules(self.path)
        self.addCleanup(lambda: self.state.close())
        self.api = FakeTelegram()
        self.source = Source()
        self.sleep = patch('group_schedule.time.sleep')
        self.sleep.start(); self.addCleanup(self.sleep.stop)

    def send(self,text,actor=ADMIN,topic=0,now=MONDAY,extra=None):
        message={'chat':{'id':GROUP,'type':'supergroup'},'from':{'id':actor},'text':text}
        if topic: message.update(is_topic_message=True,message_thread_id=topic)
        if extra: message.update(extra)
        with patch('bot.telegram_call',self.api):
            bot.handle_update('fake',{'message':message},self.source,now.date(),
                              group_schedules=self.state,username='ExampleBot',now=now)

    def run_due(self,now):
        self.state.dispatch(self.api,'fake',BOT,self.source,bot.view,now)

    def test_group_opt_in_admin_and_topic(self):
        self.send('/schedule@ExampleBot it-101 daily today 08:00',actor=USER,topic=7)
        self.assertIsNone(self.state.get(GROUP,7))
        self.assertIn('только администратор',self.api.sends[-1]['text'])
        self.send('/schedule@ExampleBot it-101 daily today 08:00',topic=7)
        self.assertEqual(self.state.get(GROUP,7)['group_id'],'it-101')
        self.assertEqual(self.api.sends[-1]['message_thread_id'],7)
        self.assertIsNone(self.state.get(GROUP,0))
        self.send('/schedule_off@ExampleBot',actor=USER,topic=7)
        self.assertIsNotNone(self.state.get(GROUP,7))
        self.send('/schedule_off@ExampleBot',topic=7)
        self.assertIsNone(self.state.get(GROUP,7))

    def test_plain_unaddressed_and_anonymous_ignored(self):
        self.send('hello friends')
        self.send('/schedule@OtherBot it-101 daily today 08:00')
        self.send('/schedule it-101 daily today 08:00',extra={'sender_chat':{'id':GROUP}})
        self.send('/schedule it-101 daily today 08:00',extra={'from':{'id':BOT,'is_bot':True}})
        self.assertEqual(self.api.calls,[])
        self.assertIsNone(self.state.get(GROUP,0))

    def test_daily_delivery_once_across_restart(self):
        self.run_due(MONDAY.replace(hour=8,minute=0))
        self.assertEqual(self.api.calls,[])
        self.send('/schedule it-101 daily today 08:00',topic=7)
        self.api.calls.clear()
        self.run_due(MONDAY.replace(hour=8,minute=0))
        self.assertEqual(len(self.api.sends),1)
        self.assertIn('Математика',self.api.sends[0]['text'])
        self.assertEqual(self.api.sends[0]['chat_id'],GROUP)
        self.assertEqual(self.api.sends[0]['message_thread_id'],7)
        self.state.close(); self.state=GroupSchedules(self.path)
        self.run_due(MONDAY.replace(hour=8,minute=1))
        self.assertEqual(len(self.api.sends),1)
        self.run_due((MONDAY+timedelta(days=1)).replace(hour=8,minute=0))
        self.assertEqual(len(self.api.sends),2)
        self.assertIn('Программирование',self.api.sends[-1]['text'])

    def test_weekly_next_and_skip_other_day(self):
        self.send('/schedule it-101 weekly next mon 18:00')
        self.api.calls.clear()
        self.run_due(MONDAY.replace(hour=18,minute=0)+timedelta(days=1))
        self.assertEqual(self.api.sends,[])
        self.run_due(MONDAY.replace(hour=18,minute=0))
        self.assertIn('Следующая неделя',self.api.sends[-1]['text'])
        self.assertIn('Физика',self.api.sends[-1]['text'])

    def test_configuration_after_due_never_backfills(self):
        self.send('/schedule it-101 daily today 08:00',now=MONDAY.replace(hour=8,minute=0,second=30))
        self.api.calls.clear()
        self.run_due(MONDAY.replace(hour=8,minute=1))
        self.assertEqual(self.api.sends,[])
        self.run_due(MONDAY.replace(hour=9,minute=0))
        self.assertEqual(self.api.sends,[])

    def test_unknown_outcome_not_retried_and_removed_bot(self):
        self.send('/schedule it-101 daily tomorrow 08:00')
        self.api.calls.clear(); self.api.fail_send=True
        self.run_due(MONDAY.replace(hour=8,minute=0))
        self.api.fail_send=False
        self.run_due(MONDAY.replace(hour=8,minute=1))
        self.assertEqual(len(self.api.sends),1)
        self.api.member={'status':'left'}
        self.run_due(MONDAY.replace(hour=8,minute=0)+timedelta(days=1))
        self.assertIsNone(self.state.get(GROUP,0))
        self.assertEqual(len(self.api.sends),1)

    def test_live_manual_request_and_off(self):
        self.send('/schedule it-101 daily tomorrow 08:00')
        self.api.calls.clear()
        self.send('/tomorrow@ExampleBot',actor=USER)
        self.assertIn('Программирование',self.api.sends[-1]['text'])
        self.send('/schedule_off@ExampleBot')
        self.api.calls.clear()
        self.run_due(MONDAY.replace(hour=8,minute=0))
        self.assertEqual(self.api.calls,[])

    def test_daily_week_and_display_name(self):
        self.send('/schedule ИТ-101 daily next 08:00')
        self.assertEqual(self.state.get(GROUP,0)['group_id'],'it-101')
        self.api.calls.clear()
        self.run_due(MONDAY.replace(hour=8,minute=0))
        self.assertIn('Физика',self.api.sends[-1]['text'])
        self.assertEqual(parse_settings(['it-101','weekly','today','mon','08:00'])[2],'today')

    def test_validation_and_source_error(self):
        for args in (['it-101','daily','today','24:00'], ['it-101','weekly','current','xxx','08:00'],
                     ['it-101','weekly','wrong','mon','08:00'],['space id','daily','today','08:00']):
            with self.assertRaises(ValueError): parse_settings(args)
        self.send('/schedule missing daily today 08:00')
        self.assertIsNone(self.state.get(GROUP,0))
        self.send('/schedule it-101 daily today 08:00')
        self.api.calls.clear(); self.source.fail=True
        self.run_due(MONDAY.replace(hour=8,minute=0))
        self.assertEqual(self.api.sends,[])

    def test_membership_revocation(self):
        self.send('/schedule it-101 daily today 08:00',topic=7)
        self.send('/schedule it-102 daily today 08:05',topic=8)
        self.api.calls.clear()
        update={'my_chat_member':{'chat':{'id':GROUP,'type':'supergroup'},'new_chat_member':{'status':'kicked'}}}
        with patch('bot.telegram_call',self.api):
            bot.handle_update('fake',update,self.source,MONDAY.date(),group_schedules=self.state,
                              username='ExampleBot',now=MONDAY)
        self.assertEqual(self.api.calls,[])
        self.assertIsNone(self.state.get(GROUP,7)); self.assertIsNone(self.state.get(GROUP,8))

if __name__=='__main__': unittest.main()
