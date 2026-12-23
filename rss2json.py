import html
import json
import os
import re
import sys
import unicodedata
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

_HTML_DATE_RE = re.compile(r'data=\d{4}-(\d{2})-(\d{2}) (\d{2}:\d{2}):\d{2}')
_HTML_HOME_RE = re.compile(r'<td class="home">(.*?)</td>', re.S)
_HTML_AWAY_RE = re.compile(r'<td class="away">(.*?)</td>', re.S)
_HTML_TV_RE = re.compile(r'class="tv[^"]*".*?title="([^"]+)"', re.S)
_ICS_DTSTART_RE = re.compile(r'DTSTART:(\d{8}T\d{6}Z)')
_ICS_SUMMARY_RE = re.compile(r'SUMMARY:([^\r\n]+)')
_TAG_RE = re.compile(r'<[^>]+>')
_TRAILING_B_RE = re.compile(r'\s+B$')
_QUALIFIER_RE = re.compile(r'\([^)]*\)\s*$')
_LISBON_TZ = ZoneInfo('Europe/Lisbon')
_CLUB_STOPWORDS = {'fc', 'sc', 'cd', 'gd', 'ud', 'ad', 'ac', 'sl', 'cp', 'cf', 'scu', 'de', 'da', 'do'}


def _clean_html_text(raw):
    return html.unescape(_TAG_RE.sub('', raw)).strip()


def _normalize_tokens(name):
    plain = unicodedata.normalize('NFD', name).encode('ascii', 'ignore').decode('ascii').lower()
    tokens = [t for t in re.findall(r'[a-z0-9]+', plain) if t not in _CLUB_STOPWORDS]
    return set(tokens) if tokens else set(re.findall(r'[a-z0-9]+', plain))


def _teams_match(rss_team, ics_base):
    if rss_team == ics_base:
        return True
    a = _normalize_tokens(rss_team)
    b = _normalize_tokens(ics_base)
    return bool(a and b and (a <= b or b <= a))


def parse_matches_from_html(html_content):
    """Extracts (date_time, home, away, channels) tuples from zerozero's zapping HTML."""
    matches = []
    for row in html_content.split('<tr')[1:]:
        date_match = _HTML_DATE_RE.search(row)
        home_match = _HTML_HOME_RE.search(row)
        away_match = _HTML_AWAY_RE.search(row)
        if not (date_match and home_match and away_match):
            continue
        month, day, time_str = date_match.groups()
        home = _clean_html_text(home_match.group(1))
        away = _clean_html_text(away_match.group(1))
        channels = [html.unescape(c).strip() for c in _HTML_TV_RE.findall(row)]
        matches.append((f'{day}/{month} {time_str}', home, away, channels))
    return matches


def parse_b_matches_from_ics(ics_content):
    """Extracts (date_time, home, away) in Europe/Lisbon time for matches with a B team."""
    unfolded = ics_content.replace('\r\n ', '').replace('\n ', '')
    matches = []
    for event in unfolded.split('BEGIN:VEVENT')[1:]:
        dt_match = _ICS_DTSTART_RE.search(event)
        summary_match = _ICS_SUMMARY_RE.search(event)
        if not (dt_match and summary_match):
            continue
        summary = summary_match.group(1).strip()
        if ' - ' not in summary:
            continue
        home, away = (t.strip() for t in summary.split(' - ', 1))
        if not (_TRAILING_B_RE.search(home) or _TRAILING_B_RE.search(away)):
            continue
        dt_lisbon = (
            datetime.strptime(dt_match.group(1), '%Y%m%dT%H%M%SZ')
            .replace(tzinfo=timezone.utc)
            .astimezone(_LISBON_TZ)
        )
        matches.append((dt_lisbon.strftime('%d/%m %H:%M'), home, away))
    return matches


def _apply_game_update(item, desc, columns, new_home, new_away):
    new_game = f'{new_home} x {new_away}'
    item['description'] = ' - '.join([new_game] + columns[1:])
    if item.get('title') == desc or item.get('title', '').startswith(columns[0] + ' - '):
        title_cols = item['title'].split(' - ')
        item['title'] = ' - '.join([new_game] + title_cols[1:])


def restore_b_teams(items, html_matches, ics_matches=None):
    """Restores trailing ' B' designations stripped by zerozero's RSS feed."""
    by_time = {}
    for dt, home, away, channels in html_matches or []:
        by_time.setdefault(dt, []).append((home, away, channels))

    ics_by_time = {}
    for dt, home, away in ics_matches or []:
        ics_by_time.setdefault(dt, []).append((home, away))

    for item in items:
        desc = item.get('description', '')
        columns = desc.split(' - ')
        if len(columns) < 3 or ' x ' not in columns[0]:
            continue
        rss_home, rss_away = (t.strip() for t in columns[0].split(' x ', 1))
        if _QUALIFIER_RE.search(rss_home) or _QUALIFIER_RE.search(rss_away):
            continue
        dt = columns[1].strip()
        rss_channel = columns[2].strip().replace(' ', '').lower()

        candidates = []
        for home, away, channels in by_time.get(dt, []):
            if _TRAILING_B_RE.sub('', home) == rss_home and _TRAILING_B_RE.sub('', away) == rss_away:
                if home != rss_home or away != rss_away:
                    candidates.append((home, away, channels))

        if candidates:
            chosen = candidates[0]
            if len(candidates) > 1:
                for cand in candidates:
                    if any(c.replace(' ', '').lower() == rss_channel for c in cand[2]):
                        chosen = cand
                        break
            _apply_game_update(item, desc, columns, chosen[0], chosen[1])
            continue

        for ics_home, ics_away in ics_by_time.get(dt, []):
            ics_home_base = _TRAILING_B_RE.sub('', ics_home)
            ics_away_base = _TRAILING_B_RE.sub('', ics_away)
            if _teams_match(rss_home, ics_home_base) and _teams_match(rss_away, ics_away_base):
                new_home = f'{rss_home} B' if (_TRAILING_B_RE.search(ics_home) and not _TRAILING_B_RE.search(rss_home)) else rss_home
                new_away = f'{rss_away} B' if (_TRAILING_B_RE.search(ics_away) and not _TRAILING_B_RE.search(rss_away)) else rss_away
                if new_home != rss_home or new_away != rss_away:
                    _apply_game_update(item, desc, columns, new_home, new_away)
                break

    return items


def parse_items_from_xml(xml_content):
    """Parses RSS XML content (as a string) into a list of item dicts.

    Returns an empty list if the XML doesn't have the expected RSS
    <channel> structure.
    """
    root = ET.fromstring(xml_content)

    items = []
    # Garante que está no formato RSS padrão
    channel = root.find('channel')
    if channel is not None:
        for item_elem in channel.findall('item'):
            item = {
                'title': item_elem.findtext('title', ''),
                'link': item_elem.findtext('link', ''),
                'description': item_elem.findtext('description', ''),
                'pubDate': item_elem.findtext('pubDate', ''),
                'guid': ''
            }
            guid_elem = item_elem.find('guid')
            if guid_elem is not None:
                item['guid'] = guid_elem.text if guid_elem.text is not None else ''
            items.append(item)
    else:
        print("Não foram encontrados itens no XML.")

    return items


def main():
    with open('zapping.xml', 'r', encoding='utf-8') as f:
        xml_content = f.read()

    items = parse_items_from_xml(xml_content)
    if not items:
        # Keep the previous zapping.json instead of publishing an empty schedule.
        print('Feed vazio: zapping.json não foi alterado.', file=sys.stderr)
        sys.exit(1)

    html_matches = []
    if os.path.exists('zapping.html'):
        with open('zapping.html', 'r', encoding='utf-8') as f:
            html_matches = parse_matches_from_html(f.read())

    ics_matches = []
    if os.path.exists('liga2.ics'):
        with open('liga2.ics', 'r', encoding='utf-8') as f:
            ics_matches = parse_b_matches_from_ics(f.read())

    if html_matches or ics_matches:
        restore_b_teams(items, html_matches, ics_matches)

    with open('zapping.json', 'w', encoding='utf-8') as f:
        json.dump({'generated': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'items': items}, f, ensure_ascii=False, indent=2)


if __name__ == '__main__':
    main()
