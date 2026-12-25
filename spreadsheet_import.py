"""Import dated tabular schedules; never guess merged grids or weekly parity."""
import argparse
import json
from datetime import date, datetime, time
from hashlib import sha256
from pathlib import Path
import re
from zipfile import ZipFile
from schedule import parse_timetable, MAX_BYTES

ALIASES = {'group': ('group','группа'), 'faculty': ('faculty','факультет','институт'), 'campus': ('campus','кампус','филиал'), 'date': ('date','дата'), 'start': ('start','начало'), 'end': ('end','конец','окончание'), 'subject': ('subject','предмет','дисциплина'), 'kind': ('kind','тип','вид'), 'room': ('room','аудитория'), 'teacher': ('teacher','преподаватель'), 'pair': ('pair','пара','номер пары')}
REQUIRED = {'group','date','start','end','subject'}


def rows(path):
    if path.stat().st_size > 10_000_000: raise ValueError('Workbook too large')
    if path.suffix.lower()=='.xlsx':
        import openpyxl
        with ZipFile(path) as archive:
            if sum(i.file_size for i in archive.infolist()) > 60_000_000: raise ValueError('Expanded workbook too large')
        book=openpyxl.load_workbook(path,read_only=True,data_only=True,keep_links=False)
        try:
            for sheet in book:
                yield sheet.iter_rows(values_only=True)
        finally: book.close()
    elif path.suffix.lower()=='.xls':
        import xlrd
        book=xlrd.open_workbook(path,on_demand=True)
        for s in book.sheets():
            def values():
                for n in range(s.nrows):
                    yield tuple(xlrd.xldate_as_datetime(c.value,book.datemode) if c.ctype==xlrd.XL_CELL_DATE else c.value for c in s.row(n))
            yield values()
    else: raise ValueError('Expected .xls or .xlsx')


def date_value(x):
    if isinstance(x,datetime): return x.date().isoformat()
    if isinstance(x,date): return x.isoformat()
    for fmt in ('%Y-%m-%d','%d.%m.%Y'):
        try: return datetime.strptime(str(x).strip(),fmt).date().isoformat()
        except ValueError: pass
    raise ValueError('Missing or invalid date')


def time_value(x):
    if isinstance(x,(datetime,time)): return x.strftime('%H:%M')
    return datetime.strptime(str(x).strip(),'%H:%M').strftime('%H:%M')


def convert(path):
    groups={}; count=0
    for sheet in rows(Path(path)):
        headers=None
        for number,row in enumerate(sheet,1):
            if number>50000 or len(row)>256: raise ValueError('Sheet too large')
            if headers is None:
                lookup={str(v).strip().casefold():i for i,v in enumerate(row)}
                found={key:next((lookup[a] for a in names if a in lookup),None) for key,names in ALIASES.items()}
                if REQUIRED <= {k for k,v in found.items() if v is not None}: headers=found
                elif number>=30: break
                continue
            if not any(v is not None and str(v).strip() for v in row): continue
            def get(k):
                i=headers[k]; return row[i] if i is not None and i < len(row) else None
            def txt(k): return str(get(k) if get(k) is not None else '').strip()
            try:
                group=txt('group'); campus=txt('campus'); faculty=txt('faculty'); subject=txt('subject')
                if not group or not subject: raise ValueError('Empty group or subject')
                key=sha256(f'{campus}|{faculty}|{group}'.encode()).hexdigest()[:20]
                record=groups.setdefault(key,{'id':key,'name':group,'faculty':faculty,'campus':campus,'lessons':[],'exams':[]})
                event={'date':date_value(get('date')),'start':time_value(get('start')),'end':time_value(get('end')),'subject':subject,'kind':txt('kind'),'room':txt('room'),'teacher':txt('teacher')}
                if txt('pair'): event['pair']=int(float(txt('pair')))
                section='exams' if event['kind'].casefold() in ('exam','экзамен','consultation','консультация') else 'lessons'
                record[section].append(event); count+=1
            except (ValueError,TypeError) as exc: raise ValueError(f'Unsupported or invalid row {number}: {exc}') from exc
    if not count: raise ValueError('No dated lessons found; convert merged/weekly grids to dated rows first')
    raw=json.dumps({'version':1,'groups':list(groups.values())},ensure_ascii=False,indent=2).encode()
    if len(raw)>MAX_BYTES: raise ValueError('Result exceeds schedule size limit')
    parse_timetable(raw)
    return raw


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('workbook',type=Path); p.add_argument('output',type=Path); a=p.parse_args()
    raw=convert(a.workbook)
    temp=a.output.with_suffix(a.output.suffix+'.tmp'); temp.write_bytes(raw); temp.replace(a.output)
