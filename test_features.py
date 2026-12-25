import json
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import patch
from schedule import demo, parse_timetable
from features import teacher_index, calendar_ics, timetable_png
from bot import view, handle_update
from spreadsheet_import import convert
from webapp import handler
from http.server import HTTPServer
from threading import Thread
from urllib.request import urlopen

TODAY=date(2030,1,7)

class FeaturesTest(unittest.TestCase):
    def setUp(self):
        data=demo(TODAY)
        item=dict(data['groups'][0]['lessons'][0],teacher='Примеров И.И.')
        data['groups'][1]['lessons']=[item]
        self.groups=parse_timetable(json.dumps(data))

    def test_teacher_index_and_week(self):
        index=teacher_index(self.groups)
        self.assertEqual(len(index),1)
        self.assertEqual(len(index['Примеров Иван Иванович']),4)
        text,buttons=view(self.groups,'teachers:Примеров',TODAY)
        self.assertIn('Выберите',text)
        result,rows=view(self.groups,buttons[0][0]['callback_data'],TODAY)
        self.assertIn('ИТ-102',result)
        self.assertNotIn('Физика',result)
        self.assertIn('Физика',view(self.groups,rows[0][0]['callback_data'],TODAY)[0])

    def test_calendar_actual_times_and_unicode(self):
        g=self.groups['it-101']; events=g.lessons
        data=calendar_ics(g,events,'Europe/Moscow',datetime(2030,1,1,tzinfo=timezone.utc)).decode()
        self.assertIn('DTSTART:20300107T060000Z',data)
        self.assertIn('DTEND:20300107T073000Z',data)
        self.assertEqual(data.count('BEGIN:VEVENT'),3)
        self.assertTrue(all(len(line.encode())<=75 for line in data.splitlines()))
        self.assertEqual(calendar_ics(g,[events[0],events[0]],'UTC').count(b'BEGIN:VEVENT'),1)

    def test_png_columns(self):
        try: from PIL import Image
        except ImportError: self.skipTest('Optional Pillow not installed')
        from io import BytesIO
        g=self.groups['it-101']; pic=Image.open(BytesIO(timetable_png(g,g.lessons)))
        self.assertEqual(pic.width,24*2+330*3)
        self.assertGreater(pic.width,pic.height)
        self.assertEqual(Image.open(BytesIO(timetable_png(g,[]))).width,378)

    def test_import_ru_en_reordered_headers_and_title(self):
        try: import openpyxl
        except ImportError: self.skipTest('Optional openpyxl not installed')
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'synthetic.xlsx'; book=openpyxl.Workbook(); sheet=book.active
            sheet.append(['Расписание тестовое']); sheet.append(['Дисциплина','Группа','Дата','Окончание','Начало','Кампус'])
            sheet.append(['Алгебра','XX-1',datetime(2030,1,7),'10:30','09:00','Кампус A'])
            second=book.create_sheet('Synthetic'); second.append(['group','date','start','end','subject','kind']); second.append(['XX-2','2030-01-15','09:00','10:30','Physics','Exam']);book.save(path)
            result=parse_timetable(convert(path)); self.assertEqual(len(result),2)
            self.assertEqual(sum(len(g.exams) for g in result.values()),1)
            self.assertEqual(sum(len(g.lessons) for g in result.values()),1)
            sheet.append(['Broken']);book.save(path)
            with self.assertRaises(ValueError): convert(path)

    def test_bot_export_and_error_no_token(self):
        source=type('Source',(),{'load':lambda _:self.groups})()
        update={'callback_query':{'id':'synthetic','data':'ics:0:it-101','message':{'chat':{'id':1,'type':'private'}}}}
        with patch('bot.telegram_call'),patch('bot.send_file') as send:
            handle_update('fake',update,source,TODAY)
            self.assertIn(b'DTSTART:20300107T060000Z',send.call_args.args[3])

    def test_miniapp_routes(self):
        source=type('Source',(),{'load':lambda _:self.groups})()
        server=HTTPServer(('127.0.0.1',0),handler(source,'UTC')); thread=Thread(target=server.serve_forever,daemon=True);thread.start()
        base='http://127.0.0.1:'+str(server.server_port)
        try:
            with urlopen(base+'/') as r: self.assertIn(b'github.com/id78200',r.read())
            with urlopen(base+'/api/timetable') as r: data=json.load(r);self.assertEqual(len(data['groups']),3);self.assertEqual(len(data['teachers']),1)
            with urlopen(base+'/calendar.ics?group=it-101&start=2030-01-07&end=2030-01-07') as r: self.assertEqual(r.read().count(b'BEGIN:VEVENT'),1)
        finally: server.shutdown();thread.join();server.server_close()
