"""Read the public LMU Tools schedule page without using RaceControl's private API."""
import datetime as dt
import re
import urllib.request
from html.parser import HTMLParser

SOURCE = 'https://www.lmu.tools/schedule/'
OFFICIAL = 'https://racecontrol.gg/'
REFRESH_SECONDS = 300
STALE_SECONDS = 1800
UTC = dt.timezone.utc
WEEKDAYS = ('Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun')
MONTHS = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')


class ScheduleParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.online = False
        self.category = ''
        self.card = None
        self.cards = []
        self.capture = None
        self.parts = []
        self.updated = ''

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'section' and attrs.get('id') == 'online-pane':
            self.online = True
        if not self.online:
            return
        if tag == 'div' and 'rounded-xl' in attrs.get('class', '').split():
            self.card = {'category': self.category, 'paragraphs': []}
            self.cards.append(self.card)
        if tag in ('p', 'h3'):
            self.capture = tag
            self.parts = []

    def handle_data(self, data):
        if self.capture:
            self.parts.append(data)

    def handle_endtag(self, tag):
        if tag == self.capture:
            value = ' '.join(''.join(self.parts).split())
            self.capture = None
            if tag == 'h3':
                self.category = value
                self.card = None
            elif value.startswith('Updated '):
                self.updated = value
            elif self.card is not None:
                self.card['paragraphs'].append(value)
        if tag == 'section' and self.online:
            self.online = False
            self.card = None


def parse_schedule(html, now=None):
    now = now or dt.datetime.now(UTC)
    parser = ScheduleParser()
    parser.feed(html)
    match = re.search(r'Updated (\d{1,2}) ([A-Z][a-z]{2}) (\d{2}):(\d{2})', parser.updated)
    if not match or match[2] not in MONTHS:
        raise ValueError('Schedule source has no update time')
    day, month, hour, minute = int(match[1]), MONTHS.index(match[2]) + 1, int(match[3]), int(match[4])
    candidates = [dt.datetime(year, month, day, hour, minute, tzinfo=UTC) for year in (now.year - 1, now.year, now.year + 1)]
    updated = min(candidates, key=lambda value: abs((value - now).total_seconds()))
    age = (now - updated).total_seconds()
    if age > STALE_SECONDS or age < -300:
        raise ValueError('Schedule source is out of date')
    events = []
    for card in parser.cards:
        p = card['paragraphs']
        if len(p) < 3 or 'Race' not in p:
            continue
        race_idx = p.index('Race')
        duration = p[race_idx + 1] if race_idx + 1 < len(p) else ''
        times = re.findall(r'\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun) (\d{2}):(\d{2})\b', ' '.join(p[race_idx + 2:]))
        starts = []
        for weekday, hh, mm in times:
            date = updated.date() + dt.timedelta(days=(WEEKDAYS.index(weekday) - updated.weekday()) % 7)
            start = dt.datetime.combine(date, dt.time(int(hh), int(mm)), UTC)
            # Never turn a past slot on today's schedule into a guessed slot next week.
            if start > now and start <= now + dt.timedelta(days=7):
                starts.append(start.timestamp())
        if starts:
            events.append({'name': p[0], 'track': p[1], 'duration': duration, 'category': card['category'], 'starts': sorted(set(starts))})
    if not events:
        raise ValueError('No published upcoming starts found')
    return {'updated': updated.timestamp(), 'fetched': now.timestamp(), 'events': events}


def fetch_schedule():
    request = urllib.request.Request(SOURCE, headers={'User-Agent': 'YassnoLauncher/4.0 (public schedule reader)'})
    with urllib.request.urlopen(request, timeout=12) as response:
        html = response.read(2_000_000).decode('utf-8', errors='replace')
    return parse_schedule(html)


def upcoming(payload, now):
    if not isinstance(payload, dict) or now - payload.get('updated', 0) > STALE_SECONDS:
        return []
    rows = []
    for event in payload.get('events', []):
        future = [start for start in event['starts'] if start > now]
        if future:
            rows.append((min(future), event))
    return sorted(rows, key=lambda row: row[0])
