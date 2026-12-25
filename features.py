"""Generic exports and instructor index; no remote calls or personal data."""
from datetime import datetime
from hashlib import sha256
from io import BytesIO
from collections import defaultdict
from zoneinfo import ZoneInfo
import re


def teacher_key(name):
    return ' '.join(re.findall(r'[^\W\d_]+', name.casefold().replace('ё','е')))


def teacher_index(groups):
    """Merge initials only when there is exactly one matching full name."""
    names = {teacher_key(e.teacher): e.teacher for g in groups.values() for e in (*g.lessons, *g.exams) if teacher_key(e.teacher)}
    full = defaultdict(list)
    for key in names:
        fields = key.split()
        if len(fields) >= 2 and all(len(f)>1 for f in fields[1:]):
            full[(fields[0], *(f[0] for f in fields[1:]))].append(key)
    index = defaultdict(list)
    for g in groups.values():
        for e in (*g.lessons, *g.exams):
            key = teacher_key(e.teacher)
            if not key:
                continue
            fields = key.split()
            candidates = full.get(tuple(fields), [])
            if len(candidates) == 1:
                key = candidates[0]
            index[names[key]].append((g.name, e))
    return {key: sorted(rows, key=lambda x:(x[1].day,x[1].start,x[0])) for key,rows in sorted(index.items())}


def _escape(s):
    return str(s).replace('\\','\\\\').replace(';','\\;').replace(',','\\,').replace('\r','').replace('\n','\\n')


def _fold(line):
    chunks, chunk = [], ''
    for char in line:
        if len((chunk+char).encode()) > 75:
            chunks.append(chunk); chunk = ' '
        chunk += char
    return '\r\n'.join(chunks+[chunk])


def calendar_ics(group, events, timezone, now=None):
    zone = ZoneInfo(timezone)
    from datetime import timezone as tz
    now = now or datetime.now(tz.utc)
    lines = ['BEGIN:VCALENDAR','VERSION:2.0','PRODID:-//id78200//Timetable//EN','CALSCALE:GREGORIAN','METHOD:PUBLISH']
    seen = set()
    for e in events:
        uid = sha256(f'{group.id}|{e.day}|{e.start}|{e.end}|{e.subject}|{e.kind}|{e.room}|{e.teacher}'.encode()).hexdigest()
        if uid in seen:
            continue
        seen.add(uid)
        def instant(t):
            return datetime.fromisoformat(f'{e.day}T{t}').replace(tzinfo=zone).astimezone(tz.utc).strftime('%Y%m%dT%H%M%SZ')
        lines += ['BEGIN:VEVENT',f'UID:{uid}@timetable.example',f'DTSTAMP:{now.astimezone(tz.utc):%Y%m%dT%H%M%SZ}',f'DTSTART:{instant(e.start)}',f'DTEND:{instant(e.end)}',f'SUMMARY:{_escape(e.subject)}',f'LOCATION:{_escape(e.room)}',f'DESCRIPTION:{_escape(" · ".join(filter(None,(group.name,e.kind,e.teacher))))}','END:VEVENT']
    return ('\r\n'.join(map(_fold,lines))+ '\r\nEND:VCALENDAR\r\n').encode()


def timetable_png(group, events):
    from PIL import Image, ImageDraw, ImageFont
    from os import environ
    base = environ.get('TIMETABLE_FONT','DejaVuSans.ttf')
    try:
        title = ImageFont.truetype(base, 30); normal = ImageFont.truetype(base, 20)
    except OSError as exc:
        raise ValueError('Install DejaVu Sans or set TIMETABLE_FONT to a local TrueType font') from exc
    dates = defaultdict(list)
    for event in events:
        dates[event.day].append(event)
    if len(dates)>7:
        raise ValueError('PNG supports up to seven days')
    width = 330; margin = 24
    def wrap(value):
        lines, line = [], ''
        for c in value:
            if normal.getlength(line+c) > width-42:
                lines.append(line); line = ''
            line += c
        return lines+[line] if line else lines
    columns = [[(e.start+'–'+e.end, *wrap(e.subject), *wrap(' · '.join(filter(None,(e.kind,e.room,e.teacher)))) ) for e in rows] for _, rows in sorted(dates.items())]
    height = max(180, 130 + max((sum(32+27*len(e) for e in col) for col in columns),default=0))
    if height > 9000:
        raise ValueError('Too many entries for an image; export text instead')
    img = Image.new('RGB',(margin*2+width*max(1,len(dates)),height),'#f4f6fb'); draw = ImageDraw.Draw(img)
    draw.text((margin,18),group.name[:40],font=title,fill='#172238')
    if not dates: draw.text((margin,75),'Нет занятий',font=normal,fill='#172238')
    for n, ((day,_), col) in enumerate(zip(sorted(dates.items()),columns)):
        x=margin+n*width; y=65
        draw.text((x+10,y),day.strftime('%d.%m.%Y'),font=normal,fill='#194fa7'); y+=32
        for lines in col:
            h=32+27*len(lines)
            draw.rounded_rectangle((x,y,x+width-10,y+h-5),8,fill='white',outline='#cad5e4')
            for i,line in enumerate(lines): draw.text((x+12,y+10+i*27),line,font=normal,fill='#172238' if i else '#194fa7')
            y+=h
    out=BytesIO(); img.save(out,format='PNG'); return out.getvalue()
