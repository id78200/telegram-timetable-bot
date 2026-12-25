"""Normalized, dated timetable schema and replaceable source adapter."""
import argparse
import json
import os
import re
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

MAX_BYTES = 2 * 1024 * 1024
ID_RE = re.compile(r"[a-zA-Z0-9_-]{1,24}\Z")
TIME_RE = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d\Z")


def string(value, name, maximum=200, required=False):
    if not isinstance(value, str) or len(value) > maximum or (required and not value.strip()):
        raise ValueError(f"Invalid {name}")
    return value.strip()


def day(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("Invalid ISO date")
    return date.fromisoformat(value)


def hour(value, name):
    if not isinstance(value, str) or not TIME_RE.fullmatch(value):
        raise ValueError(f"Invalid {name}")
    return value


@dataclass(frozen=True)
class Event:
    day: date
    start: str
    end: str
    subject: str
    kind: str = ""
    room: str = ""
    teacher: str = ""
    pair: int = 0


@dataclass(frozen=True)
class Group:
    id: str
    name: str
    faculty: str
    lessons: tuple[Event, ...]
    exams: tuple[Event, ...]
    campus: str = ""


def parse_event(item, exam=False):
    if not isinstance(item, dict):
        raise ValueError("Event must be an object")
    start, end = hour(item.get("start"), "start"), hour(item.get("end"), "end")
    if end <= start:
        raise ValueError("End time must follow start time")
    pair = item.get("pair", 0)
    if type(pair) is not int or not 0 <= pair <= 99:
        raise ValueError("Invalid pair number")
    return Event(day(item.get("date")), start, end,
                 string(item.get("subject"), "subject", required=True),
                 string(item.get("kind", "Экзамен" if exam else ""), "kind", 80),
                 string(item.get("room", ""), "room", 100),
                 string(item.get("teacher", ""), "teacher", 100), pair)


def parse_timetable(raw):
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("groups"), list):
        raise ValueError("Expected schema version=1 and groups array")
    groups = {}
    for item in data["groups"]:
        if not isinstance(item, dict):
            raise ValueError("Group must be an object")
        group_id = item.get("id")
        if not isinstance(group_id, str) or not ID_RE.fullmatch(group_id) or group_id in groups:
            raise ValueError("Invalid or duplicated group ID")
        lessons, exams = item.get("lessons", []), item.get("exams", [])
        if not isinstance(lessons, list) or not isinstance(exams, list):
            raise ValueError("Expected lessons and exams arrays")
        sort_key = lambda event: (event.day, event.start, event.pair)
        groups[group_id] = Group(group_id, string(item.get("name"), "name", 100, True),
                                  string(item.get("faculty", ""), "faculty", 100),
                                  tuple(sorted((parse_event(e) for e in lessons), key=sort_key)),
                                  tuple(sorted((parse_event(e, True) for e in exams), key=sort_key)),
                                  string(item.get("campus", ""), "campus", 100))
    return groups


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("Schedule redirects are not accepted; configure the final HTTPS URL")


class ScheduleSource:
    """Default adapter. Replace load() with a provider adapter returning dict[str, Group]."""
    def __init__(self, path=None, url=None, ttl=300):
        if bool(path) == bool(url):
            raise ValueError("Set exactly one of SCHEDULE_FILE and SCHEDULE_URL")
        if url:
            parsed = urlsplit(url)
            if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.fragment:
                raise ValueError("SCHEDULE_URL must be an HTTPS URL without userinfo or fragment")
        if not 30 <= ttl <= 86400:
            raise ValueError("CACHE_SECONDS must be between 30 and 86400")
        self.path, self.url, self.ttl = path, url, ttl
        self.cached, self.expires = None, 0

    @classmethod
    def from_env(cls):
        url = os.getenv("SCHEDULE_URL")
        path = os.getenv("SCHEDULE_FILE") or (None if url else "example.json")
        return cls(path=path, url=url, ttl=int(os.getenv("CACHE_SECONDS", "300")))

    def load(self):
        now = time.monotonic()
        if self.cached is not None and now < self.expires:
            return self.cached
        if self.path:
            with open(self.path, "rb") as file:
                raw = file.read(MAX_BYTES + 1)
        else:
            request = Request(self.url, headers={"User-Agent": "UniversityScheduleBot/1.0"})
            with build_opener(NoRedirect()).open(request, timeout=10) as response:
                raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("Schedule file too large")
        groups = parse_timetable(raw)
        self.cached, self.expires = groups, time.monotonic() + self.ttl
        return groups


def demo(today):
    """Fictional data, useful for an offline smoke test on any date."""
    events = [{"date": (today + timedelta(days=n)).isoformat(), "pair": 1,
               "start": "09:00", "end": "10:30", "subject": subject,
               "kind": "Лекция", "room": "Аудитория 101", "teacher": "Примеров Иван Иванович"}
              for n, subject in ((0, "Математика"), (1, "Программирование"), (7, "Физика"))]
    exams = [{"date": (today + timedelta(days=14)).isoformat(), "start": "10:00", "end": "11:30",
              "subject": "Математика", "kind": "Экзамен", "room": "Аудитория 102"}]
    return {"version": 1, "groups": [{"id": "it-101", "name": "ИТ-101", "faculty": "Информатика", "campus": "Кампус A",
                                    "lessons": events, "exams": exams},
                                   {"id": "it-102", "name": "ИТ-102", "faculty": "Информатика"},
                                   {"id": "me-101", "name": "МЕ-101", "faculty": "Механика", "campus": "Кампус B"}]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate a fictional schedule fixture")
    parser.add_argument("--demo", action="store_true", required=True)
    parser.add_argument("--today", type=date.fromisoformat)
    parser.add_argument("--output", type=Path, help="Write UTF-8 JSON to a local file instead of stdout")
    args = parser.parse_args()
    today = args.today or datetime.now(ZoneInfo(os.getenv("BOT_TIMEZONE", "Europe/Moscow"))).date()
    payload = json.dumps(demo(today), ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(payload, encoding="utf-8")
    else:
        print(payload, end="")
