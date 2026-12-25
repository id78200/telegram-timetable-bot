"""Read-only Mini App HTTP server; exposes only explicitly public timetable data."""
import argparse
import json
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
from zoneinfo import ZoneInfo
from schedule import ScheduleSource
from features import calendar_ics, timetable_png, teacher_index
import os


def as_json(event):
    return {'date':event.day.isoformat(), 'start':event.start, 'end':event.end, 'subject':event.subject,'kind':event.kind,'room':event.room,'teacher':event.teacher,'pair':event.pair}


def handler(source, timezone):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            target=urlsplit(self.path); args=parse_qs(target.query)
            if target.path=='/':
                self.output(200,'text/html; charset=utf-8',(Path(__file__).parent/'miniapp.html').read_bytes()); return
            if target.path not in ('/api/timetable','/calendar.ics','/schedule.png'):
                self.output(404,'text/plain',b'Not found'); return
            try:
                groups=source.load()
                if target.path=='/api/timetable':
                    data={'today':datetime.now(ZoneInfo(timezone)).date().isoformat(),'timezone':timezone,'teachers':{name:[dict(as_json(e),group=g,exam=e.kind.casefold() in ('exam','экзамен','consultation','консультация')) for g,e in rows] for name,rows in teacher_index(groups).items()},'groups':[{'id':g.id,'name':g.name,'faculty':g.faculty,'campus':g.campus,'lessons':[as_json(e) for e in g.lessons],'exams':[as_json(e) for e in g.exams]} for g in groups.values()]}
                    self.output(200,'application/json; charset=utf-8',json.dumps(data,ensure_ascii=False).encode()); return
                group=groups.get(args.get('group',[''])[0]); start=args.get('start',[''])[0]; end=args.get('end',[''])[0]
                if group is None: self.output(404,'text/plain',b'Unknown group'); return
                if start or end:
                    from datetime import date
                    start=date.fromisoformat(start); end=date.fromisoformat(end)
                    if end<start: raise ValueError('Invalid range')
                    events=[e for e in (*group.lessons,*group.exams) if start<=e.day<=end]
                else: events=[*group.lessons,*group.exams]
                if target.path=='/calendar.ics': self.output(200,'text/calendar; charset=utf-8',calendar_ics(group,events,timezone),'schedule.ics')
                else: self.output(200,'image/png',timetable_png(group,events),'schedule.png')
            except (OSError,ValueError,TypeError,ImportError): self.output(503,'text/plain',b'Timetable unavailable; check source, date range and optional dependencies.')
        def output(self,status,kind,body,filename=None):
            self.send_response(status); self.send_header('Content-Type',kind); self.send_header('Content-Length',str(len(body))); self.send_header('Cache-Control','no-store'); self.send_header('X-Content-Type-Options','nosniff'); self.send_header('Referrer-Policy','no-referrer'); self.send_header('Content-Security-Policy',"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; img-src 'self'; base-uri 'none'; form-action 'none'")
            if filename: self.send_header('Content-Disposition',f'attachment; filename="{filename}"')
            self.end_headers(); self.wfile.write(body)
        def log_message(self,fmt,*args): pass
    return Handler


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__); cli.add_argument('--host',default='127.0.0.1'); cli.add_argument('--port',type=int,default=8080); a=cli.parse_args()
    timezone=os.getenv('BOT_TIMEZONE','Europe/Moscow'); ZoneInfo(timezone)
    HTTPServer((a.host,a.port),handler(ScheduleSource.from_env(),timezone)).serve_forever()
