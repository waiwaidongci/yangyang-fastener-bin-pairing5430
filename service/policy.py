"""Join display shelf clips to matching rails and find a permitted pickup route."""
from collections import Counter, defaultdict
from heapq import nsmallest
import re


def code(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,30}', value):
        raise ValueError('Expected a catalogue code')
    return value.upper()


def integer(value, minimum, maximum):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f'Expected a whole value between {minimum} and {maximum}')
    return value


def point(value):
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError('Each location needs two street coordinates')
    return [integer(component, -10000, 10000) for component in value]


def tags(value):
    if not isinstance(value, list) or len(value) > 20:
        raise ValueError('Supply up to twenty codes')
    return sorted({code(tag) for tag in value})


def validate(row):
    kind = row.get('kind')
    if kind not in ('clip', 'rail'):
        raise ValueError('Source must describe a clip or rail bin')
    style = row.get('finish')
    if style not in ('white', 'black', 'silver'):
        raise ValueError('Unknown finish')
    total = integer(row.get('units'), 0, 50000)
    reserved = integer(row.get('allocated', 0), 0, total)
    item = {'id': row['id'], 'kind': kind, 'store': code(row.get('store')),
            'location': point(row.get('location')), 'finish': style, 'series': code(row.get('series')),
            'slot': code(row.get('slot')), 'banned': tags(row.get('banned', [])),
            'available': total - reserved, 'each_cents': integer(row.get('each_cents'), 1, 1000000)}
    if kind == 'clip':
        return item | {'rail_series': tags(row.get('rail_series', [])),
                       'panel_mm': integer(row.get('panel_mm'), 3, 60)}
    return item | {'span_mm': integer(row.get('span_mm'), 50, 5000)}


def query(body):
    requested = body.get('finish')
    if requested not in ('white', 'black', 'silver'):
        raise ValueError('Unknown display finish')
    preferred = code(body.get('series'))
    alternates = set(tags(body.get('alternates', []))) - {preferred}
    count = integer(body.get('panels'), 1, 1000)
    return {'finish': requested, 'series': preferred, 'alternates': alternates,
            'panel_mm': integer(body.get('panel_mm'), 3, 60),
            'span_mm': integer(body.get('span_mm'), 50, 5000),
            'district': code(body.get('district')), 'origin': point(body.get('origin')),
            'destination': point(body.get('destination')), 'clip': 4 * count, 'rail': 2 * count,
            'max_blocks': integer(body.get('max_blocks'), 1, 100000),
            'limit': integer(body.get('limit', 3), 1, 10)}


def reject(item, request):
    if request['district'] in item['banned']:
        return 'shipping_ban'
    if item['finish'] != request['finish']:
        return 'finish_mismatch'
    if item['available'] < request[item['kind']]:
        return 'bin_shortage'
    if item['kind'] == 'clip' and item['panel_mm'] != request['panel_mm']:
        return 'panel_thickness'
    if item['kind'] == 'rail' and item['span_mm'] != request['span_mm']:
        return 'rail_span'
    if item['series'] != request['series'] and item['series'] not in request['alternates']:
        return 'unapproved_series'
    return None


def route(clip, rail, request):
    options = []
    for first, second in ((clip, rail), (rail, clip)):
        path = [request['origin'], first['location'], second['location'], request['destination']]
        legs = [abs(start[0] - stop[0]) + abs(start[1] - stop[1]) for start, stop in zip(path, path[1:])]
        stops = list(dict.fromkeys((first['store'], second['store'])))
        if len(stops) == 1:
            legs.pop(1)
        options.append((sum(legs), stops, legs))
    return min(options)


def pairs(clips, rails, request, rejected):
    for clip in clips:
        compatible = set(clip['rail_series']) | {clip['series']}
        for series in sorted(compatible):
            for rail in rails.get((clip['slot'], series), []):
                blocks, stops, legs = route(clip, rail, request)
                if blocks > request['max_blocks']:
                    rejected['over_distance'] += 1
                    continue
                if clip['series'] != rail['series']:
                    channel = 'certified_cross_series'
                elif series == request['series']:
                    channel = 'original_pair'
                else:
                    channel = 'substitute_pair'
                cost = clip['each_cents'] * request['clip'] + rail['each_cents'] * request['rail']
                spare_sets = min(clip['available'] // 4, rail['available'] // 2) - request['rail'] // 2
                yield {'clip': clip['id'], 'rail': rail['id'], 'stops': stops, 'blocks': blocks,
                       'leg_blocks': legs, 'remaining_panel_sets': spare_sets,
                       'channel': channel, 'slot': clip['slot'], 'cost_cents': cost}


def rank(item):
    priority = {'original_pair': 0, 'substitute_pair': 1, 'certified_cross_series': 2}
    return (priority[item['channel']], len(item['stops']), item['blocks'],
            item['cost_cents'], item['clip'], item['rail'])


def decide(rows, request):
    locations = defaultdict(set)
    for item in rows:
        locations[item['store']].add(tuple(item['location']))
    rails = defaultdict(list)
    clips = []
    rejected = Counter()
    for item in rows:
        reason = reject(item, request)
        if len(locations[item['store']]) > 1:
            reason = 'conflicting_store_location'
        if reason:
            rejected[reason] += 1
        elif item['kind'] == 'clip':
            clips.append(item)
        else:
            rails[item['slot'], item['series']].append(item)
    candidates = pairs(clips, rails, request, rejected)
    selected = nsmallest(request['limit'], candidates, key=rank)
    used = sorted({item[part] for item in selected for part in ('clip', 'rail')})
    return {'used': used, 'pairings': selected, 'shipment': selected[0]['stops'] if selected else [],
            'required': {'clips': request['clip'], 'rails': request['rail']},
            'exclusions': dict(sorted(rejected.items()))}
