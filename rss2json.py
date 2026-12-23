import html
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

_HTML_DATE_RE = re.compile(r'data=\d{4}-(\d{2})-(\d{2}) (\d{2}:\d{2}):\d{2}')
_HTML_HOME_RE = re.compile(r'<td class="home">(.*?)</td>', re.S)
_HTML_AWAY_RE = re.compile(r'<td class="away">(.*?)</td>', re.S)
_HTML_TV_RE = re.compile(r'class="tv[^"]*".*?title="([^"]+)"', re.S)
_TAG_RE = re.compile(r'<[^>]+>')
_TRAILING_B_RE = re.compile(r'\s+B$')


def _clean_html_text(raw):
    return html.unescape(_TAG_RE.sub('', raw)).strip()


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


def restore_b_teams(items, html_matches):
    """Restores trailing ' B' designations stripped by zerozero's RSS feed."""
    if not html_matches:
        return items

    by_time = {}
    for dt, home, away, channels in html_matches:
        by_time.setdefault(dt, []).append((home, away, channels))

    for item in items:
        desc = item.get('description', '')
        columns = desc.split(' - ')
        if len(columns) < 3 or ' x ' not in columns[0]:
            continue
        rss_home, rss_away = (t.strip() for t in columns[0].split(' x ', 1))
        dt = columns[1].strip()
        rss_channel = columns[2].strip().replace(' ', '').lower()

        candidates = []
        for home, away, channels in by_time.get(dt, []):
            if _TRAILING_B_RE.sub('', home) == rss_home and _TRAILING_B_RE.sub('', away) == rss_away:
                if home != rss_home or away != rss_away:
                    candidates.append((home, away, channels))

        if not candidates:
            continue

        chosen = candidates[0]
        if len(candidates) > 1:
            for cand in candidates:
                if any(c.replace(' ', '').lower() == rss_channel for c in cand[2]):
                    chosen = cand
                    break

        new_game = f'{chosen[0]} x {chosen[1]}'
        new_desc = ' - '.join([new_game] + columns[1:])
        item['description'] = new_desc
        if item.get('title') == desc or item.get('title', '').startswith(columns[0] + ' - '):
            title_cols = item['title'].split(' - ')
            item['title'] = ' - '.join([new_game] + title_cols[1:])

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

    if os.path.exists('zapping.html'):
        with open('zapping.html', 'r', encoding='utf-8') as f:
            html_matches = parse_matches_from_html(f.read())
        restore_b_teams(items, html_matches)

    with open('zapping.json', 'w', encoding='utf-8') as f:
        json.dump({'generated': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'items': items}, f, ensure_ascii=False, indent=2)


if __name__ == '__main__':
    main()
