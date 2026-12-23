"""Opt-in recurring timetable delivery. SQLite stores only group configuration and delivery dates."""
from pathlib import Path
import os
import shlex
import sqlite3
import stat
import time

from schedule import ID_RE, TIME_RE

WEEKDAY = dict(zip(('mon','tue','wed','thu','fri','sat','sun'), range(7)))
GROUP_TYPES = ('group', 'supergroup')
ERRORS = (OSError, ValueError, KeyError, TypeError, sqlite3.Error)
COMMANDS = frozenset(('/schedule','/schedule_status','/schedule_off','/today','/tomorrow','/week','/nextweek'))
HELP = ('Рассылка расписания в эту группу/тему (только администратор):\n'
        '/schedule it-101 daily today 08:00\n'
        '/schedule it-101 daily tomorrow 20:00\n'
        '/schedule it-101 daily current 08:00\n'
        '/schedule it-101 weekly current mon 08:00\n'
        '/schedule it-101 weekly next sun 18:00\n'
        'Замените it-101 на точное название или ID учебной группы. Для названия с пробелами используйте кавычки. '
        'В обоих режимах доступны today (сегодня), tomorrow (завтра), current (текущая неделя), next (следующая). Дни: mon tue wed thu fri sat sun. Время: часовой пояс бота.\n'
        '/schedule_status — настройки; /schedule_off — отключить.\n'
        '/today, /tomorrow, /week, /nextweek — показать расписание настроенной группы сейчас.\n'
        'Если в чате несколько ботов, добавьте @username своего бота к команде.')


def command_for(message, username):
    """Only a short, explicit command, never ordinary group conversation."""
    raw = message.get('text')
    if not isinstance(raw, str) or len(raw.encode('utf-8')) > 256 or not raw.startswith('/'):
        return None
    first = raw.split(maxsplit=1)[0]
    name, at, target = first.partition('@')
    if name not in COMMANDS or (at and target.casefold() != username.casefold()):
        return None
    sender = message.get('from', {})
    if message.get('sender_chat') or sender.get('is_bot') or type(sender.get('id')) is not int or sender['id'] <= 0:
        return None
    try:
        parts = shlex.split(raw)
    except ValueError:
        return None
    return name, parts[1:]


def destination(message):
    chat = message.get('chat', {})
    chat_id = chat.get('id')
    topic = message.get('message_thread_id', 0) if message.get('is_topic_message') else 0
    if chat.get('type') not in GROUP_TYPES or type(chat_id) is not int or chat_id >= 0:
        raise ValueError('Invalid group destination')
    if type(topic) is not int or topic < 0:
        raise ValueError('Invalid topic')
    return chat_id, topic


def parse_settings(args):
    if len(args) not in (4,5):
        raise ValueError('Invalid syntax')
    group_id, period, mode = args[:3]
    if not ID_RE.fullmatch(group_id):
        raise ValueError('Invalid group ID')
    if period == 'daily' and len(args) == 4 and mode in ('today','tomorrow','current','next'):
        weekday, at = -1, args[3]
    elif period == 'weekly' and len(args) == 5 and mode in ('today','tomorrow','current','next') and args[3] in WEEKDAY:
        weekday, at = WEEKDAY[args[3]], args[4]
    else:
        raise ValueError('Invalid period or mode')
    if not TIME_RE.fullmatch(at):
        raise ValueError('Invalid clock time')
    return group_id, period, mode, weekday, int(at[:2])*60 + int(at[-2:])


def view_key(group_id, mode):
    return {'today': f'today:{group_id}', 'tomorrow': f'tomorrow:{group_id}',
            'current': f'week:0:{group_id}', 'next': f'week:1:{group_id}'}[mode]


def chunks(text):
    # Conservative UTF-16 limit: even non-BMP characters count as two units.
    remaining = text
    for _ in range(7):
        if len(remaining) <= 1900:
            if remaining:
                yield remaining
            return
        end = remaining.rfind('\n',0,1900)
        if end <= 0:
            end = 1900
        yield remaining[:end]
        remaining = remaining[end:].lstrip('\n')
    if remaining:
        yield remaining if len(remaining) <= 1900 else remaining[:1850] + '\n… Расписание сокращено.'


class GroupSchedules:
    def __init__(self, path):
        path = Path(path).expanduser().absolute()
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Do not place schedule IDs in a public directory or follow a state symlink.
        if path.parent.is_symlink() or path.is_symlink():
            raise ValueError('Group database must not be a symlink')
        if os.name == 'posix' and stat.S_IMODE(path.parent.stat().st_mode) & 0o077:
            raise ValueError('Group database directory must be private (0700)')
        if not path.exists():
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
        if not path.is_file() or (os.name == 'posix' and stat.S_IMODE(path.stat().st_mode) & 0o077):
            raise ValueError('Group database must be a private file (0600)')
        self.db = sqlite3.connect(path, timeout=5)
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS subscriptions(
                chat_id INTEGER NOT NULL, topic INTEGER NOT NULL,
                group_id TEXT NOT NULL, period TEXT NOT NULL, mode TEXT NOT NULL,
                weekday INTEGER NOT NULL, minute INTEGER NOT NULL,
                activated INTEGER NOT NULL,
                PRIMARY KEY(chat_id, topic));
            CREATE TABLE IF NOT EXISTS attempts(
                chat_id INTEGER NOT NULL, topic INTEGER NOT NULL, day TEXT NOT NULL,
                PRIMARY KEY(chat_id, topic, day));
        ''')

    def close(self):
        self.db.close()

    def get(self, chat, topic):
        return self.db.execute('SELECT * FROM subscriptions WHERE chat_id=? AND topic=?', (chat,topic)).fetchone()

    def configure(self, chat, topic, settings, now):
        with self.db:
            if self.get(chat,topic) is None:
                if self.db.execute('SELECT count(*) FROM subscriptions').fetchone()[0] >= 1000:
                    raise ValueError('Subscription capacity reached')
                if self.db.execute('SELECT count(*) FROM subscriptions WHERE chat_id=?',(chat,)).fetchone()[0] >= 8:
                    raise ValueError('Topic capacity reached')
            self.db.execute('INSERT OR REPLACE INTO subscriptions VALUES (?,?,?,?,?,?,?,?)',
                            (chat,topic,*settings,int(now.timestamp())))

    def disable(self, chat, topic=None):
        with self.db:
            if topic is None:
                self.db.execute('DELETE FROM subscriptions WHERE chat_id=?',(chat,))
            else:
                self.db.execute('DELETE FROM subscriptions WHERE chat_id=? AND topic=?',(chat,topic))

    def reserve(self, chat, topic, day):
        """Commit first; uncertain network sends must never be repeated after restart."""
        with self.db:
            return self.db.execute('INSERT OR IGNORE INTO attempts VALUES (?,?,?)',(chat,topic,day)).rowcount == 1

    def due(self, now):
        day = now.date().isoformat()
        minute = now.hour*60 + now.minute
        # A small grace window, not a bulk catch-up. Do not send in the configuration minute.
        rows = self.db.execute('''SELECT s.* FROM subscriptions AS s
            WHERE (s.period='daily' OR s.weekday=?) AND s.minute<=? AND s.minute>?
            AND s.activated<? AND NOT EXISTS (SELECT 1 FROM attempts AS a
                WHERE a.chat_id=s.chat_id AND a.topic=s.topic AND a.day=?)
            ORDER BY s.minute,s.chat_id,s.topic LIMIT 20''',
            (now.weekday(),minute,minute-5,int(now.timestamp())-now.second,day)).fetchall()
        return [r for r in rows if r['activated'] < int(now.replace(hour=r['minute']//60,minute=r['minute']%60,
                                                                    second=0,microsecond=0).timestamp())]

    def status(self, chat, topic):
        row = self.get(chat,topic)
        if not row:
            return 'Рассылка не настроена.\n' + HELP
        at = f"{row['minute']//60:02d}:{row['minute']%60:02d}"
        wk = '' if row['period']=='daily' else ' '+tuple(WEEKDAY)[row['weekday']]
        return f"Рассылка включена: {row['group_id']} · {row['period']} {row['mode']}{wk} · {at} (часовой пояс бота).\n/schedule_off — отключить."

    @staticmethod
    def send(call, token, chat, topic, text):
        params = {'chat_id':chat}
        if topic:
            params['message_thread_id'] = topic
        for index, chunk in enumerate(chunks(text)):
            if index: time.sleep(1.0)
            call(token,'sendMessage',text=chunk,**params)

    def handle(self, call, token, update, username, source, render, now):
        membership = update.get('my_chat_member')
        if membership:
            # Revocation must erase subscriptions, even though no message is sent.
            chat = membership.get('chat',{})
            if chat.get('type') in GROUP_TYPES and membership.get('new_chat_member',{}).get('status') in ('left','kicked'):
                cid = chat.get('id')
                if type(cid) is int and cid<0: self.disable(cid)
            return
        message = update.get('message',{})
        if message.get('chat',{}).get('type') not in GROUP_TYPES:
            return
        cid, topic = destination(message)
        if message.get('migrate_to_chat_id'):
            self.disable(cid)
            return # Admin explicitly configures the new chat; no automatic transfer.
        parsed = command_for(message, username)
        if not parsed:
            return
        cmd, args = parsed
        def reply(text):
            self.send(call,token,cid,topic,text)
        if cmd in ('/schedule','/schedule_status') and not args:
            reply(self.status(cid,topic))
            return
        if cmd in ('/today','/tomorrow','/week','/nextweek') and not args:
            row = self.get(cid,topic)
            if not row:
                reply('Рассылка ещё не настроена. Администратор может настроить её командой /schedule.')
                return
            try:
                groups = source.load()
                if row['group_id'] not in groups: raise ValueError('Group no longer available')
                text,_ = render(groups,view_key(row['group_id'],{'/today':'today','/tomorrow':'tomorrow','/week':'current','/nextweek':'next'}[cmd]),now.date())
            except ERRORS:
                reply('Расписание пока недоступно. Попробуйте позже.')
                return
            reply(text)
            return
        if cmd not in ('/schedule','/schedule_off'):
            return
        # getChatAdministrators works without making bot an administrator.
        # Never accept sender_chat or arbitrary request-provided role flags.
        try:
            admins = call(token,'getChatAdministrators',chat_id=cid)
        except ERRORS:
            reply('Не удалось проверить права администратора. Настройки не изменены.')
            return
        actor = message['from']['id']
        if not any(a.get('status') in ('administrator','creator') and a.get('user',{}).get('id')==actor
                   for a in admins):
            reply('Настраивать и отключать рассылку может только администратор чата.')
            return
        if cmd == '/schedule_off' and not args:
            self.disable(cid,topic)
            reply('Рассылка в этой группе/теме отключена.')
            return
        if cmd != '/schedule':
            reply(HELP)
            return
        try:
            if not args: raise ValueError('Missing group')
            groups = source.load()
            group = args[0]
            if group not in groups:
                matches = [g.id for g in groups.values() if group.casefold() in (g.id.casefold(),g.name.casefold())]
                if len(matches) != 1:
                    reply('Группа не найдена или название неоднозначно. Укажите точный ID группы.')
                    return
                group = matches[0]
            settings = parse_settings([group,*args[1:]])
            self.configure(cid,topic,settings,now)
        except ERRORS:
            reply('Настройка не сохранена. Проверьте формат и источник расписания.\n' + HELP)
            return
        reply(self.status(cid,topic))

    def dispatch(self, call, token, bot_id, source, render, now):
        from datetime import timedelta
        day = now.date().isoformat()
        with self.db:
            self.db.execute('DELETE FROM attempts WHERE day<?',((now.date()-timedelta(days=7)).isoformat(),))
        for row in self.due(now):
            cid, topic = row['chat_id'], row['topic']
            # If sending fails or the source is unavailable, skip this occurrence.
            # Reservation precedes any send, including partial multi-message delivery.
            if not self.reserve(cid,topic,day):
                continue
            try:
                member = call(token,'getChatMember',chat_id=cid,user_id=bot_id)
                status = member.get('status')
                if status in ('left','kicked'):
                    self.disable(cid)
                    continue
                if status not in ('member','administrator','creator') and not (status=='restricted' and member.get('is_member') and member.get('can_send_messages')):
                    continue
                groups = source.load()
                if row['group_id'] not in groups:
                    continue
                text,_ = render(groups,view_key(row['group_id'],row['mode']),now.date())
                self.send(call,token,cid,topic,text)
                # Conservative per-chat/global rate, no burst or blind retries.
                time.sleep(1.0)
            except ERRORS:
                print('Не удалось выполнить запланированную рассылку.',flush=True)
