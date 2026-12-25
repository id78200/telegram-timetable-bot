"""Telegram polling bot, without LLMs or third-party Python packages."""
import argparse
import getpass
import json
import os
import secrets
import time
import unicodedata
from datetime import date, datetime, timedelta
from difflib import get_close_matches
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from schedule import ScheduleSource
from group_schedule import GroupSchedules, GROUP_TYPES, command_for
import sqlite3
from hashlib import sha256
from urllib.parse import urlsplit
from features import teacher_index, teacher_key, calendar_ics, timetable_png

PAGE_SIZE = 12
NETWORK_ERRORS = (OSError, ValueError, KeyError, TypeError)
WEEKDAYS = ("Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье")
_TRANSLIT = dict(zip("абвгдежзийклмнопрстуфхцчшщъыьэюя",
                     ("a","b","v","g","d","e","zh","z","i","i","k","l","m","n",
                      "o","p","r","s","t","u","f","kh","ts","ch","sh","shch","",
                      "y","","e","yu","ya")))
_KEYBOARD = str.maketrans("qwertyuiop[]asdfghjkl;'zxcvbnm,.", "йцукенгшщзхъфывапролджэячсмитьбю")


def telegram_call(token, method, **params):
    request = Request(f"https://api.telegram.org/bot{token}/{method}",
                      data=json.dumps(params).encode("utf-8"),
                      headers={"Content-Type": "application/json"})
    with urlopen(request, timeout=40) as response:
        result = json.load(response)
    if not result.get("ok"):
        raise OSError("Telegram API request failed")
    return result["result"]


def button(label, data):
    if not 1 <= len(data.encode("utf-8")) <= 64:
        raise ValueError("Invalid callback length")
    return {"text": label[:60], "callback_data": data}


def normalize(value):
    return "".join(ch for ch in unicodedata.normalize("NFKC", value).casefold() if ch.isalnum())


def aliases(value):
    key = normalize(value)
    return {key, "".join(_TRANSLIT.get(c, c) for c in key)}


def search_prompt():
    return "Введите название группы, его часть или факультет (например: ИТ-101, ИТ, механика).", [[button("Все группы", "all:0")]]


def menu(group_id):
    rows = [[button("Расписание", f"schedule:{group_id}")],
            [button("Календарь и фото", f"export:{group_id}")],
            [button("Преподаватели", "teachers:"), button("Другая группа", "search:")],
            [button("О проекте", "about:")]]
    url = os.getenv("MINI_APP_URL", "")
    parsed = urlsplit(url)
    if parsed.scheme == "https" and parsed.hostname and not parsed.username and not parsed.password:
        rows.append([{"text":"Мини-приложение", "web_app":{"url":url}}])
    return rows


def schedule_menu(group_id):
    return [[button("Сегодня", f"today:{group_id}"), button("Завтра", f"tomorrow:{group_id}")],
            [button("Выбрать день", f"days:0:{group_id}"), button("На неделю", f"week:0:{group_id}")],
            [button("Экзамены", f"exams:{group_id}")], [button("Назад", f"menu:{group_id}")]]


def teacher_id(name):
    return sha256(teacher_key(name).encode()).hexdigest()[:16]


def teacher_search(groups, query):
    index = teacher_index(groups)
    q = teacher_key(query)
    if not q:
        return "Введите /teacher Фамилия (например, /teacher Иванов).", [[button("Назад", "search:")]]
    matches = [name for name in index if q in teacher_key(name)]
    return ("Выберите преподавателя (максимум 20 результатов)." if matches else "Преподаватель не найден в доступном расписании."), [[button(name,f"teach:0:{teacher_id(name)}")] for name in matches[:20]] + [[button("Другой поиск", "teachers:")]]


def send_file(token, chat_id, filename, content, mime):
    boundary = secrets.token_hex(16)
    body=(f'--{boundary}\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n{chat_id}\r\n--{boundary}\r\nContent-Disposition: form-data; name="document"; filename="{filename}"\r\nContent-Type: {mime}\r\n\r\n').encode()+content+f'\r\n--{boundary}--\r\n'.encode()
    req=Request(f"https://api.telegram.org/bot{token}/sendDocument",data=body,headers={"Content-Type":f"multipart/form-data; boundary={boundary}"})
    with urlopen(req,timeout=40) as response:
        if not json.load(response).get("ok"): raise OSError("Telegram rejected document")


def search(groups, query, page=0, all_groups=False):
    query = query.strip()
    if len(query.encode("utf-8")) > 40 or page < 0:
        return search_prompt()
    wanted = normalize(query)
    if not wanted and not all_groups:
        return search_prompt()
    needles = ({wanted, normalize(query.casefold().translate(_KEYBOARD))} - {""})
    def rank(g):
        names = aliases(g.name) | aliases(g.id)
        if needles & names:
            return 0
        if any(a.startswith(n) for a in names for n in needles):
            return 1
        if any(n in a for a in names for n in needles):
            return 2
        if any(n in a for a in (aliases(g.faculty) | aliases(g.campus)) for n in needles):
            return 3
        return 4
    ranked = sorted(groups.values(), key=lambda g: (rank(g), g.name, g.id))
    matches = ranked if all_groups else [g for g in ranked if rank(g) < 4]
    if not all_groups and page == 0:
        exact = [g for g in matches if rank(g) == 0]
        if len(exact) == 1:
            return f"Группа {exact[0].name}", menu(exact[0].id)
    similar = False
    if not matches and len(wanted) >= 4:
        keys = {normalize(g.name): g for g in ranked}
        matches = [keys[k] for k in get_close_matches(wanted, keys, n=5, cutoff=0.76)]
        similar = bool(matches)
    if not matches:
        return "Группа не найдена. Уточните название.", [[button("Все группы", "all:0")]]
    offset = page * PAGE_SIZE
    if offset >= len(matches):
        return search(groups, query, 0, all_groups)
    rows = [[button(f"{g.name} · {g.faculty}".rstrip(" ·"), f"menu:{g.id}")]
            for g in matches[offset:offset + PAGE_SIZE]]
    arrows = []
    for label, index in (("← Назад", page-1), ("Далее →", page+1)):
        if index >= 0 and index * PAGE_SIZE < len(matches):
            arrows.append(button(label, f"all:{index}" if all_groups else f"page:{index}:{query}"))
    if arrows:
        rows.append(arrows)
    rows.append([button("Новый поиск", "search:")])
    heading = "Похожие группы" if similar else f"Групп: {len(matches)}"
    return f"{heading}. Страница {page+1}/{(len(matches)+PAGE_SIZE-1)//PAGE_SIZE}", rows


def events_text(group, heading, events):
    blocks = [f"{group.name} · {heading}"]
    if not events:
        return blocks[0] + "\nНа этот период нет опубликованных занятий или экзаменов."
    previous = None
    for event in events:
        if event.day != previous:
            blocks.append(f"{event.day:%d.%m.%Y} · {WEEKDAYS[event.day.weekday()]}")
            previous = event.day
        prefix = f"{event.pair}. " if event.pair else ""
        details = " · ".join(filter(None, (event.kind, event.room, event.teacher)))
        blocks.append("\n".join(filter(None, (f"{prefix}{event.start}–{event.end} · {event.subject}", details))))
    return "\n\n".join(blocks)


def view(groups, data, today):
    if not isinstance(data, str) or not 1 <= len(data.encode()) <= 64:
        return search_prompt()
    action, _, args = data.partition(":")
    if action == "search":
        return search(groups, args)
    if action == "about":
        return "Универсальный шаблон расписания. MIT © 2026 id78200\nhttps://github.com/id78200/telegram-timetable-bot", [[button("Назад", "search:")]]
    if action == "teachers":
        return teacher_search(groups,args)
    if action == "teach":
        week, key = args.split(":",1)
        if week not in ("0","1"): return teacher_search(groups, "")
        monday=today-timedelta(days=today.weekday())+timedelta(weeks=int(week))
        for name, entries in teacher_index(groups).items():
            if teacher_id(name)!=key: continue
            lines=[name, f"{monday:%d.%m}–{monday+timedelta(days=6):%d.%m}"]
            lines += [f"{e.day:%d.%m} · {e.start}–{e.end} · {g}\n{e.subject} · {e.room}" for g,e in entries if monday<=e.day<=monday+timedelta(days=6)]
            if len(lines)==2: lines.append("Нет опубликованных занятий.")
            return "\n\n".join(lines), [[button("Следующая неделя" if week=="0" else "Текущая неделя", f"teach:{1-int(week)}:{key}")],[button("Назад","teachers:")]]
        return teacher_search(groups,"")
    if action == "all":
        return search(groups, "", int(args), True)
    if action == "page":
        page, query = args.split(":", 1)
        return search(groups, query, int(page))
    if action in ("week", "days", "date"):
        value, group_id = args.split(":", 1)
    else:
        value, group_id = "", args
    group = groups.get(group_id)
    if not group:
        return search_prompt()
    if action == "menu":
        return f"Группа {group.name}", menu(group_id)
    if action == "schedule":
        return f"{group.name} · Расписание", schedule_menu(group_id)
    if action == "export":
        return f"{group.name} · Выберите формат", [[button("Фото сегодня", f"png:0:{group_id}"),button("Фото недели", f"png:1:{group_id}")],[button("Календарь сегодня", f"ics:0:{group_id}"),button("Календарь недели", f"ics:1:{group_id}")],[button("Назад", f"menu:{group_id}")]]
    if action == "exams":
        return events_text(group, "Экзамены и консультации", [e for e in group.exams if e.day >= today]), menu(group_id)
    if action in ("today", "tomorrow", "date"):
        target = date.fromisoformat(value) if action == "date" else today + timedelta(days=action == "tomorrow")
        if not today - timedelta(days=7) <= target <= today + timedelta(days=14):
            return f"{group.name} · Выберите актуальную дату", menu(group_id)
        return events_text(group, target.strftime("%d.%m.%Y"), [e for e in group.lessons if e.day == target]), menu(group_id)
    if action not in ("week", "days") or value not in ("0", "1"):
        return search_prompt()
    week = int(value)
    monday = today - timedelta(days=today.weekday()) + timedelta(weeks=week)
    days = [monday + timedelta(days=n) for n in range(7)]
    switch = [button("Текущая неделя" if week else "Следующая неделя", f"{action}:{1-week}:{group_id}")]
    heading = "Следующая неделя" if week else "Текущая неделя"
    if action == "days":
        rows = [[button(f"{WEEKDAYS[d.weekday()]} {d:%d.%m}", f"date:{d.isoformat()}:{group_id}")] for d in days]
        return f"{group.name} · {heading}\nВыберите день", rows + [switch, [button("Меню", f"menu:{group_id}")]]
    return events_text(group, heading, [e for e in group.lessons if monday <= e.day <= days[-1]]), [switch] + menu(group_id)


class TrafficGate:
    """Bounded per-chat request limit without writing user messages or identifiers to disk."""
    def __init__(self, limit=8, window=10.0, capacity=4096):
        self.limit, self.window, self.capacity = limit, window, capacity
        self.entries = {}

    def allow(self, chat_id, now=None):
        now = time.monotonic() if now is None else now
        start, seen = self.entries.get(chat_id, (now, 0))
        if now - start >= self.window:
            start, seen = now, 0
        if seen >= self.limit:
            return False
        if chat_id not in self.entries and len(self.entries) >= self.capacity:
            self.entries = {key: value for key, value in self.entries.items() if now - value[0] < self.window}
            if len(self.entries) >= self.capacity:
                return False
        self.entries[chat_id] = (start, seen + 1)
        return True


def handle_update(token, update, source, today, *, group_schedules=None, username="", now=None):
    if group_schedules is not None and (update.get("my_chat_member") or update.get("message",{}).get("chat",{}).get("type") in GROUP_TYPES):
        group_schedules.handle(telegram_call, token, update, username, source, view, now)
        return
    callback = update.get("callback_query")
    message = callback.get("message", {}) if callback else update.get("message", {})
    if message.get("chat", {}).get("type") != "private":
        return
    if callback:
        telegram_call(token, "answerCallbackQuery", callback_query_id=callback["id"])
        data = callback.get("data", "")
    else:
        raw = message.get("text", "")
        if not isinstance(raw, str) or not raw.strip():
            return
        command, _, group = raw.strip().partition(" ")
        command = command.split("@", 1)[0]
        if command in ("/start", "/group"):
            data = "search:" + group.strip()
        elif command == "/teacher" and len(group.encode("utf-8")) <= 40:
            data = "teachers:" + group.strip()
        elif not command.startswith("/") and len(raw.encode("utf-8")) <= 40:
            data = "search:" + raw.strip()
        else:
            return
    chat_id = message["chat"]["id"]
    try:
        groups = source.load()
        if callback and data.startswith(("png:","ics:")):
            action, week, group_id = data.split(":",2)
            group = groups[group_id]
            if week not in ("0","1"): raise ValueError("Invalid period")
            start=today if week=="0" else today-timedelta(days=today.weekday())
            end=start+timedelta(days=6 if week=="1" else 0)
            events=[e for e in (*group.lessons,*group.exams) if start<=e.day<=end]
            try:
                if action=="png": send_file(token,chat_id,"schedule.png",timetable_png(group,events),"image/png")
                else: send_file(token,chat_id,"schedule.ics",calendar_ics(group,events,os.getenv("BOT_TIMEZONE","Europe/Moscow")),"text/calendar")
                return
            except ImportError:
                text,rows="Установите зависимости для фото (requirements.txt).",menu(group_id)
            except (ValueError,OSError):
                text,rows="Не удалось отправить файл. Выберите текстовое расписание.",menu(group_id)
        else:
            text, rows = view(groups, data, today)
            if data.startswith("search:") and "не найдена" in text and teacher_key(data[7:]):
                candidate, alternatives = teacher_search(groups,data[7:])
                if "Выберите" in candidate: text, rows = candidate, alternatives
    except NETWORK_ERRORS:
        text = "Не удалось получить расписание. Попробуйте позже."
        retry = data if 1 <= len(data.encode("utf-8")) <= 64 else "search:"
        rows = [[button("Повторить", retry)]]
    if callback and data.startswith(("all:", "page:", "search:")) and len(text) <= 4000:
        telegram_call(token, "editMessageText", chat_id=chat_id, message_id=message["message_id"],
                      text=text, reply_markup={"inline_keyboard": rows})
        return
    while len(text) > 4000:
        end = text.rfind("\n", 0, 4000)
        if end <= 0:
            end = 4000
        telegram_call(token, "sendMessage", chat_id=chat_id, text=text[:end])
        text = text[end:].lstrip("\n")
    telegram_call(token, "sendMessage", chat_id=chat_id, text=text, reply_markup={"inline_keyboard": rows})


def main():
    parser = argparse.ArgumentParser(description="Universal Telegram timetable bot")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--private-test", action="store_true", help="Only your Telegram chat can use the bot")
    mode.add_argument("--public", action="store_true", help="Anyone may use the bot in DM; groups may opt in")
    args = parser.parse_args()
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token and args.private_test:
        token = getpass.getpass("Токен от BotFather (скрытый ввод): ").strip()
    if not token or not token.partition(":")[0].isdigit() or ":" not in token:
        raise SystemExit("Укажите токен через переменную окружения или скрытый ввод.")
    expected = os.getenv("EXPECTED_BOT_USERNAME", "").lstrip("@")
    if args.public and not expected:
        raise SystemExit("Для публичного запуска задайте EXPECTED_BOT_USERNAME.")
    try:
        source = ScheduleSource.from_env()
        timezone = ZoneInfo(os.getenv("BOT_TIMEZONE", "Europe/Moscow"))
    except (ValueError, KeyError):
        raise SystemExit("Проверьте конфигурацию источника, кэша и часового пояса.") from None
    try:
        identity = telegram_call(token, "getMe")
        if not identity.get("is_bot") or (expected and identity.get("username", "").casefold() != expected.casefold()):
            raise SystemExit("Токен не принадлежит ожидаемому боту.")
        if telegram_call(token, "getWebhookInfo").get("url"):
            raise SystemExit("У бота настроен webhook. Используйте отдельного бота для теста.")
    except NETWORK_ERRORS:
        raise SystemExit("Не удалось подтвердить бота и отсутствие webhook.") from None
    owner = os.getenv("OWNER_CHAT_ID")
    if owner and (not owner.isdigit() or int(owner) <= 0):
        raise SystemExit("Некорректный OWNER_CHAT_ID.")
    private_chat = int(owner) if owner else None
    code = secrets.token_hex(16)
    username = identity["username"]
    if args.private_test and not private_chat:
        print(f"Откройте https://t.me/{username}?start={code} и нажмите Старт. Не передавайте ссылку другим.", flush=True)
    else:
        print(f"Бот запущен: https://t.me/{username}", flush=True)
    try:
        group_schedules = None if args.private_test else GroupSchedules(os.getenv("GROUP_SCHEDULE_DB", ".private/group-schedules.sqlite3"))
    except (OSError, ValueError, sqlite3.Error):
        raise SystemExit("Недоступно приватное хранилище групповых настроек; проверьте GROUP_SCHEDULE_DB.") from None
    offset, gate = 0, TrafficGate()
    while True:
        try:
            updates = telegram_call(token, "getUpdates", offset=offset, timeout=10 if group_schedules else 25,
                                    allowed_updates=["message", "callback_query", "my_chat_member"] if group_schedules else ["message", "callback_query"])
        except HTTPError as error:
            if error.code in (401, 403, 404, 409):
                raise SystemExit(f"Telegram HTTP {error.code}: проверьте токен и другие запуски.") from None
            time.sleep(3)
            continue
        except NETWORK_ERRORS + (sqlite3.Error,):
            time.sleep(3)
            continue
        for update in updates:
            offset = update["update_id"] + 1
            callback = update.get("callback_query")
            message = callback.get("message", {}) if callback else update.get("message", {})
            chat = message.get("chat", {})
            if group_schedules is not None:
                member = update.get("my_chat_member")
                if member or (not callback and chat.get("type") in GROUP_TYPES):
                    # Process queued opt-outs and removals even after downtime; reject stale activations.
                    group_command = command_for(message, username)
                    if member or message.get("migrate_to_chat_id") or (
                            group_command and (group_command[0] == "/schedule_off" or
                            time.time() - message.get("date", 0) <= 300) and gate.allow(chat.get("id"))):
                        try:
                            handle_update(token, update, source, datetime.now(timezone).date(),
                                          group_schedules=group_schedules, username=username, now=datetime.now(timezone))
                        except NETWORK_ERRORS + (sqlite3.Error,):
                            print("Не удалось обработать настройку группы.", flush=True)
                    continue
            if chat.get("type") != "private":
                continue
            if not callback and time.time() - message.get("date", time.time()) > 300:
                continue
            sender = (callback or message).get("from", {})
            if sender.get("id") != chat.get("id"):
                continue
            if args.private_test:
                if private_chat is None:
                    if callback or message.get("text") != f"/start {code}":
                        continue
                    private_chat = chat["id"]
                    message["text"] = "/start"
                if chat.get("id") != private_chat:
                    continue
            if not gate.allow(chat.get("id")):
                continue
            try:
                handle_update(token, update, source, datetime.now(timezone).date())
            except NETWORK_ERRORS:
                print("Не удалось обработать обновление Telegram.", flush=True)
        # Drain pending Telegram updates before dispatch, so queued opt-outs/revocations win.
        if group_schedules is not None and len(updates) < 100:
            try:
                group_schedules.dispatch(telegram_call, token, identity["id"], source, view, datetime.now(timezone))
            except NETWORK_ERRORS + (sqlite3.Error,):
                print("Не удалось проверить запланированные рассылки.", flush=True)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Бот остановлен.")
