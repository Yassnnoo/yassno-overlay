"""Read the public iRacing Week Planner's published schedule data (no account access)."""
import datetime as dt
import gzip
import json
import re
import urllib.parse
import urllib.request

SOURCE = 'https://iracing-week-planner.tmo.lol/'
OFFICIAL = 'https://members-assets.iracing.com/public/schedulepdf/SeasonSchedule.pdf'
REFRESH_SECONDS = 1800
STALE_SECONDS = 86400
UTC = dt.timezone.utc
CATEGORIES = {5: 'Sports Car', 6: 'Formula Car', 1: 'Oval', 3: 'Dirt Oval', 4: 'Dirt Road'}


def _get(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'YassnoLauncher/4.0 (public schedule reader)'})
    with urllib.request.urlopen(req, timeout=15) as response:
        data = response.read(12_000_000)
        resolved = response.geturl()
    if data.startswith(b'\x1f\x8b'):
        data = gzip.decompress(data)
    return data.decode('utf-8'), resolved


def parse_planner(source):
    # The website publishes a JSON array inside a static JS file. Read only data, never execute JS.
    match = re.search(r"JSON\.parse\('(\[\{\"seriesid\":.*?)'\)", source, re.S)
    if not match:
        raise ValueError('Public planner data format changed')
    result = json.loads(match[1].replace("\\'", "'"))
    if not isinstance(result, list) or not result:
        raise ValueError('Public planner has no series')
    return result


def _datetime(value):
    return dt.datetime.fromisoformat(value.replace('Z', '+00:00')).replace(tzinfo=UTC)


def build_schedule(series, now=None):
    now = now or dt.datetime.now(UTC)
    horizon = now + dt.timedelta(days=2)
    events = []
    for item in series:
        category = CATEGORIES.get(item.get('catid'))
        if category is None or not item.get('isOfficial'):
            continue
        for track in item.get('tracks', []):
            week = _datetime(track['start'])
            if week > horizon or week + dt.timedelta(days=track.get('weekLength') or 7) < now:
                continue
            starts = set()
            for descriptor in track.get('race_time_descriptors', []):
                if descriptor.get('repeating'):
                    date = _datetime(descriptor['start_date'])
                    hh, mm, ss = map(int, descriptor['first_session_time'].split(':'))
                    first = hh * 60 + mm
                    interval = int(descriptor['repeat_minutes'])
                    if interval <= 0:
                        continue
                    for day in descriptor.get('day_offset', []):
                        for minute in range(first, int(descriptor['end_offset_minutes']) + 1, interval):
                            when = date + dt.timedelta(days=day, minutes=minute, seconds=ss)
                            if now < when <= horizon:
                                starts.add(when.timestamp())
                else:
                    for value in descriptor.get('session_times', []):
                        when = _datetime(value)
                        if now < when <= horizon:
                            starts.add(when.timestamp())
            if starts:
                duration = (f"{track['race_time_limit']} мин" if track.get('race_time_limit') else
                            f"{track['race_lap_limit']} кр." if track.get('race_lap_limit') else '—')
                events.append({'name': item['seriesname'], 'track': track['name'], 'category': category,
                               'duration': duration, 'license': item.get('licenceGroupName', '—'),
                               'starts': sorted(starts)})
    if not events:
        raise ValueError('No current published iRacing races')
    return {'fetched': now.timestamp(), 'updated': now.timestamp(), 'events': events}


def fetch_schedule():
    html, url = _get(SOURCE)
    match = re.search(r'<script[^>]+src=["\']([^"\']*main\.js[^"\']*)["\']', html, re.I)
    if not match:
        raise ValueError('Public planner script not found')
    bundle_url = urllib.parse.urljoin(url, match[1])
    if urllib.parse.urlparse(bundle_url).netloc != urllib.parse.urlparse(url).netloc:
        raise ValueError('Unexpected public planner data host')
    body, _ = _get(bundle_url)
    return build_schedule(parse_planner(body))


def upcoming(payload, now, category):
    if not isinstance(payload, dict) or now - payload.get('fetched', 0) > STALE_SECONDS:
        return []
    rows = []
    for event in payload.get('events', []):
        if category != 'Все' and event['category'] != category:
            continue
        future = [start for start in event['starts'] if start > now]
        if future:
            rows.append((min(future), event))
    return sorted(rows, key=lambda row: (row[0], row[1]['name']))
