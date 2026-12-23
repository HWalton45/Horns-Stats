#!/usr/bin/env python3
"""HornsStats weekly update: ESPN box scores -> artifact database -> public snapshot.

Subcommands
  plan      Compare ESPN's finished Texas games with the database and write the
            documents that need changing to a plan file. Reads nothing but the
            dump files you pass and ESPN's public JSON API.
  snapshot  Rebuild the #hs-snapshot JSON embedded in the public index.html from a
            folder of database dumps.

Rules that keep the data safe
  * A game's box score is written only when the game has none. A box Harrison
    entered or corrected by hand is never replaced.
  * Scores are filled only when they are blank.
  * Season totals (Stat Leaders) are added to once per game. The game is then
    marked statsApplied=true, so a later run never adds that game again. Because
    the run adds to the stored totals instead of rebuilding them, hand edits to a
    total stay in place.
  * A stat that is blank on an existing player's total stays blank (its earlier
    games are unknown); new players get every stat from the game. A category with
    no players yet (Returns, for now) is left alone.

Dump files are what the artifact database tool writes with as_file=true: one JSON
object per line with "id" and "data".
"""
import argparse, datetime, glob, json, os, re, sys, unicodedata, urllib.request

TEXAS_ID = '251'
API = 'https://site.api.espn.com/apis/site/v2/sports/football/college-football'
STATS_THROUGH_DEFAULT = '2026-12-05'  # SEC Championship: totals already include every game up to here


# ---------- io ----------
def load_dump(path):
    rows = []
    if not path or not os.path.exists(path):
        return rows
    for line in open(path, encoding='utf-8'):
        line = line.strip()
        if not line.startswith('{'):
            continue
        try:
            o = json.loads(line)
        except ValueError:
            continue
        if 'id' in o and isinstance(o.get('data'), dict):
            rows.append({'id': o['id'], 'data': o['data'], 'version': o.get('version')})
    return rows


def get_json(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'hornsstats-weekly/1.0'})
    with urllib.request.urlopen(req, timeout=40) as r:
        return json.load(r)


# ---------- names ----------
SUF = {'jr', 'sr', 'ii', 'iii', 'iv', 'v'}


def nkey(name):
    s = unicodedata.normalize('NFD', str(name or '')).encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z]', '', s)


def nkey_nosuf(name):
    w = [x for x in re.split(r'[\s.]+', str(name or '')) if x and x.lower().strip('.') not in SUF]
    return nkey(' '.join(w))


def slug(name):
    s = unicodedata.normalize('NFD', str(name or '')).encode('ascii', 'ignore').decode().lower()
    return re.sub(r'[^a-z0-9]+', '-', s).strip('-')


def num(v):
    try:
        return float(str(v).replace(',', ''))
    except (TypeError, ValueError):
        return None


def clean_num(x):
    if x is None:
        return None
    x = round(x, 1)
    return int(x) if x == int(x) else x


# ---------- ESPN -> box ----------
def espn_cat(team_block, name):
    return next((c for c in team_block['statistics'] if c['name'] == name), None)


def athletes(cat):
    return [] if not cat else [(a['athlete']['displayName'], a['stats']) for a in cat.get('athletes', [])]


def dash(v):
    return None if v in (None, '', '--', '-') else v


def build_box(summary, espn_id):
    bs = summary['boxscore']
    side_of = {}
    for t in bs['players']:
        side_of[t['team']['id']] = 'tx' if t['team']['id'] == TEXAS_ID else 'opp'
    players = {'tx': [], 'opp': []}
    for t in bs['players']:
        side = side_of[t['team']['id']]
        out = players[side]

        def add(cat, cols, rows, total=None):
            rows = [r for r in rows if r['v']]
            if rows:
                t_ = {'cat': cat, 'cols': cols, 'rows': rows}
                if total:
                    t_['total'] = total
                out.append(t_)
        c = espn_cat(t, 'passing')
        add('Passing', ['C/ATT', 'YDS', 'TD', 'INT'],
            [{'name': n, 'v': [s[0].replace('/', '-'), s[1], s[3], s[4]]} for n, s in athletes(c)])
        c = espn_cat(t, 'rushing')
        add('Rushing', ['CAR', 'YDS', 'AVG', 'TD', 'LONG'], [{'name': n, 'v': s[:5]} for n, s in athletes(c)])
        c = espn_cat(t, 'receiving')
        add('Receiving', ['REC', 'YDS', 'TD', 'LONG'], [{'name': n, 'v': [s[0], s[1], s[3], s[4]]} for n, s in athletes(c)])
        c = espn_cat(t, 'fumbles')
        add('Fumbles', ['FUM', 'LOST', 'REC'], [{'name': n, 'v': s[:3]} for n, s in athletes(c)])
        c = espn_cat(t, 'kicking')
        add('Kicking', ['FG', 'LONG', 'XP', 'PTS'], [{'name': n, 'v': [s[0], s[2], s[3], s[4]]} for n, s in athletes(c)])
        c = espn_cat(t, 'punting')
        add('Punting', ['NO', 'YDS', 'AVG', 'LONG', 'IN20'], [{'name': n, 'v': [s[0], s[1], s[2], s[5], s[4]]} for n, s in athletes(c)])
        for key, label in (('kickReturns', 'Kick Returns'), ('puntReturns', 'Punt Returns')):
            c = espn_cat(t, key)
            add(label, ['NO', 'YDS', 'LONG', 'TD'], [{'name': n, 'v': [s[0], s[1], s[3], s[4]]} for n, s in athletes(c)])
        c = espn_cat(t, 'defensive')
        if c:
            keys = c['keys']
            want = ['totalTackles', 'soloTackles', 'sacks', 'tacklesForLoss', 'passesDefended', 'defensiveTouchdowns']
            idx = [keys.index(k) for k in want]
            tot = c.get('totals') or []
            add('Defense', ['TOT', 'SOLO', 'SACK', 'TFL', 'PD', 'TD'],
                [{'name': n, 'v': [s[i] for i in idx]} for n, s in athletes(c)],
                [tot[i] for i in idx] if len(tot) == len(keys) else None)
        c = espn_cat(t, 'interceptions')
        if c:
            tot = c.get('totals') or None
            add('Interceptions', ['NO', 'YDS', 'TD'], [{'name': n, 'v': s[:3]} for n, s in athletes(c)], tot if tot else None)
        for tb in out:
            for r in tb['rows']:
                r['v'] = [dash(x) for x in r['v']]
    team = []
    tstats = {side_of.get(tm['team']['id'], 'opp'): {x['label']: x['displayValue'] for x in tm['statistics']} for tm in bs['teams']}
    labels = []
    for tm in bs['teams']:
        for x in tm['statistics']:
            if x['label'] not in labels:
                labels.append(x['label'])
    for lab in labels:
        team.append({'label': lab, 'tx': tstats.get('tx', {}).get(lab), 'opp': tstats.get('opp', {}).get(lab)})
    comp = summary['header']['competitions'][0]
    quarters = {}
    for c in comp['competitors']:
        side = 'tx' if c['team']['id'] == TEXAS_ID else 'opp'
        quarters[side] = [int(num(l.get('displayValue')) or 0) for l in c.get('linescores', [])]
    return {
        'note': 'From the ESPN box score (added by the weekly update).',
        'players': players, 'quarters': quarters, 'team': team,
        'source': f'https://www.espn.com/college-football/boxscore/_/gameId/{espn_id}',
        'status': 'Final',
    }


def box_checks(box, ut, opp):
    msgs = []
    for side, score in (('tx', ut), ('opp', opp)):
        q = box['quarters'].get(side, [])
        if score is not None and sum(q) != int(score):
            msgs.append(f'{side} quarters add to {sum(q)}, final is {score}')
    for side in ('tx', 'opp'):
        def col(cat, c):
            t = next((t for t in box['players'][side] if t['cat'] == cat), None)
            if not t:
                return None
            i = t['cols'].index(c)
            return sum(num(r['v'][i]) or 0 for r in t['rows'])
        py, ry = col('Passing', 'YDS'), col('Receiving', 'YDS')
        if py is not None and ry is not None and py != ry:
            msgs.append(f'{side} passing yards {py:g} vs receiving {ry:g}')
    return msgs


# ---------- ESPN -> season stat deltas (Texas only) ----------
def tx_block(summary):
    return next(t for t in summary['boxscore']['players'] if t['team']['id'] == TEXAS_ID)


def stat_deltas(summary):
    """{(category, player): {'add': {field: n}, 'max': {field: n}}}"""
    t = tx_block(summary)
    out = {}

    def put(cat, name, add=None, mx=None):
        e = out.setdefault((cat, name), {'add': {}, 'max': {}})
        for k, v in (add or {}).items():
            if v is not None:
                e['add'][k] = e['add'].get(k, 0) + v
        for k, v in (mx or {}).items():
            if v is not None:
                e['max'][k] = max(e['max'].get(k, v), v)

    for n, s in athletes(espn_cat(t, 'passing')):
        c, a = (s[0].split('/') + ['0'])[:2]
        put('Passing', n, {'cmp': num(c), 'att': num(a), 'yds': num(s[1]), 'td': num(s[3]), 'int': num(s[4])})
    for n, s in athletes(espn_cat(t, 'rushing')):
        put('Rushing', n, {'att': num(s[0]), 'yds': num(s[1]), 'td': num(s[3])}, {'lng': num(s[4])})
    for n, s in athletes(espn_cat(t, 'receiving')):
        put('Receiving', n, {'rec': num(s[0]), 'yds': num(s[1]), 'td': num(s[3])}, {'lng': num(s[4])})
    c = espn_cat(t, 'defensive')
    if c:
        k = c['keys']
        for n, s in athletes(c):
            g = lambda key: num(s[k.index(key)]) if key in k else None
            put('Defense', n, {'tkl': g('totalTackles'), 'solo': g('soloTackles'), 'sacks': g('sacks'),
                               'tfl': g('tacklesForLoss'), 'pbu': g('passesDefended')})
    for n, s in athletes(espn_cat(t, 'interceptions')):
        put('Defense', n, {'int': num(s[0])})
    for n, s in athletes(espn_cat(t, 'fumbles')):
        if (num(s[2]) or 0) > 0:
            put('Defense', n, {'fr': num(s[2])})
    for n, s in athletes(espn_cat(t, 'kicking')):
        fm, fa = (s[0].split('/') + ['0'])[:2]
        xm, xa = (s[3].split('/') + ['0'])[:2]
        put('Kicking', n, {'fgm': num(fm), 'fga': num(fa), 'xpm': num(xm), 'xpa': num(xa)},
            {'lng': num(s[2]) if (num(fm) or 0) > 0 else None})
    for n, s in athletes(espn_cat(t, 'punting')):
        put('Punting', n, {'punts': num(s[0]), 'yds': num(s[1]), 'in20': num(s[4])}, {'lng': num(s[5])})
    for n, s in athletes(espn_cat(t, 'kickReturns')):
        put('Returns', n, {'kr': num(s[0]), 'kryds': num(s[1]), 'td': num(s[4])})
    for n, s in athletes(espn_cat(t, 'puntReturns')):
        put('Returns', n, {'pr': num(s[0]), 'pryds': num(s[1]), 'td': num(s[4])})
    out.pop(('Defense', 'Team'), None)
    return {k: v for k, v in out.items() if k[1] and k[1] != 'Team'}


PREFIX = {'Passing': 'pass', 'Rushing': 'rush', 'Receiving': 'rec', 'Defense': 'def',
          'Kicking': 'kick', 'Punting': 'punt', 'Returns': 'ret'}
CAT_FIELDS = {'Passing': ['cmp', 'att', 'yds', 'td', 'int', 'lng'], 'Rushing': ['att', 'yds', 'td', 'lng'],
              'Receiving': ['rec', 'yds', 'td', 'lng'], 'Defense': ['tkl', 'solo', 'tfl', 'sacks', 'int', 'pbu', 'ff', 'fr'],
              'Kicking': ['fgm', 'fga', 'lng', 'xpm', 'xpa'], 'Punting': ['punts', 'yds', 'lng', 'in20'],
              'Returns': ['kr', 'kryds', 'pr', 'pryds', 'td']}


def apply_deltas(stats, deltas, positions, now, game_label):
    """Returns {doc_id: data} of changed/new stat docs. Mutates nothing in `stats`."""
    by = {}
    for r in stats:
        d = r['data']
        by.setdefault((d.get('category'), nkey(d.get('player'))), r)
    by2 = {}
    for r in stats:
        d = r['data']
        by2.setdefault((d.get('category'), nkey_nosuf(d.get('player'))), []).append(r)
    ids = {r['id'] for r in stats}
    tracked = {r['data'].get('category') for r in stats}
    changed = {}
    for (cat, name), dl in sorted(deltas.items()):
        if cat not in tracked:
            continue  # a category Harrison doesn't keep yet: don't start it mid-season
        r = by.get((cat, nkey(name)))
        if not r:
            c = by2.get((cat, nkey_nosuf(name)), [])
            r = c[0] if len(c) == 1 else None
        if r:
            d = dict(changed.get(r['id'], r['data']))
            for k, v in dl['add'].items():
                if d.get(k) is None:
                    continue  # blank on an existing total: earlier games unknown, keep blank
                d[k] = clean_num(num(d[k]) + v)
            for k, v in dl['max'].items():
                cur = num(d.get(k))
                d[k] = clean_num(v if cur is None else max(cur, v))
            d['updatedAt'] = now
            changed[r['id']] = d
        else:
            base = f"{PREFIX[cat]}-{slug(name)}"
            did, i = base, 2
            while did in ids or did in changed:
                did, i = f'{base}-{i}', i + 1
            d = {'category': cat, 'player': name, 'position': positions.get(nkey(name)), 'notes': None,
                 'createdAt': now, 'updatedAt': now}
            for k in CAT_FIELDS[cat]:
                d[k] = None
            for k, v in dl['add'].items():
                d[k] = clean_num(v)
            for k, v in dl['max'].items():
                d[k] = clean_num(v)
            changed[did] = d
            ids.add(did)
    return changed


# ---------- plan ----------
def espn_games(season):
    games = []
    for st in (2, 3):
        try:
            sc = get_json(f'{API}/teams/{TEXAS_ID}/schedule?season={season}&seasontype={st}')
        except Exception as e:  # noqa: BLE001
            print(f'warning: schedule seasontype={st}: {e}', file=sys.stderr)
            continue
        for e in sc.get('events', []):
            c = e['competitions'][0]
            st_ = c['status']['type']
            tx = next((x for x in c['competitors'] if x['team']['id'] == TEXAS_ID), None)
            op = next((x for x in c['competitors'] if x['team']['id'] != TEXAS_ID), None)
            if not tx or not op:
                continue
            games.append({'id': e['id'], 'date': e['date'], 'completed': bool(st_.get('completed')),
                          'state': st_.get('name'), 'opp': op['team'].get('location') or op['team'].get('displayName'),
                          'oppName': op['team'].get('displayName'), 'homeAway': tx.get('homeAway'),
                          'neutral': c.get('neutralSite')})
    seen, out = set(), []
    for g in games:
        if g['id'] not in seen:
            seen.add(g['id']); out.append(g)
    return out


def local_date(iso):
    # ESPN dates are UTC; Texas games are in US Central (UTC-6 in football season's end, -5 in Sept/Oct).
    dt = datetime.datetime.strptime(iso[:16], '%Y-%m-%dT%H:%M').replace(tzinfo=datetime.timezone.utc)
    off = -5 if 3 <= dt.month <= 10 else -6
    return (dt + datetime.timedelta(hours=off)).date()


def match_game(db_games, eg):
    d = local_date(eg['date'])
    best = None
    for r in db_games:
        g = r['data']
        if g.get('bye'):
            continue
        if str(g.get('espnId') or '') == eg['id']:
            return r
        try:
            gd = datetime.date.fromisoformat(g.get('date') or '')
        except ValueError:
            continue
        if abs((gd - d).days) <= 1:
            if nkey(g.get('opponent')) and (nkey(g.get('opponent')) in nkey(eg['oppName']) or nkey(eg['opp']) in nkey(g.get('opponent'))):
                return r
            best = best or r
    return best


def cmd_plan(a):
    games = load_dump(a.games)
    stats = load_dump(a.stats)
    positions = {}
    for path in (a.depth, a.numbers):
        for r in load_dump(path):
            d = r['data']
            if d.get('player') and d.get('position') and nkey(d['player']) not in positions:
                positions[nkey(d['player'])] = d['position']
    for r in stats:
        d = r['data']
        if d.get('player') and d.get('position'):
            positions.setdefault(nkey(d['player']), d['position'])
    now = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    plan = {'season': a.season, 'createdAt': now, 'games': [], 'stats': {}, 'summary': [], 'warnings': [], 'unchanged': []}
    eg_all = espn_games(a.season)
    if not eg_all:
        plan['warnings'].append('ESPN returned no Texas schedule for this season.')
    stats_now = [dict(r) for r in stats]
    for eg in sorted(eg_all, key=lambda x: x['date']):
        if not eg['completed']:
            continue
        r = match_game(games, eg)
        g = dict(r['data']) if r else None
        if g and g.get('statsApplied') and g.get('box'):
            continue
        summ = get_json(f'{API}/summary?event={eg["id"]}')
        comp = summ['header']['competitions'][0]
        sc = {('tx' if c['team']['id'] == TEXAS_ID else 'opp'): int(num(c.get('score')) or 0) for c in comp['competitors']}
        label = f"{local_date(eg['date'])} vs {eg['opp']}"
        changes = []
        if not g:
            gid = 'espn-' + eg['id']
            g = {'bye': False, 'conference': None, 'createdAt': now, 'date': local_date(eg['date']).isoformat(),
                 'location': 'Neutral' if eg['neutral'] else ('Home' if eg['homeAway'] == 'home' else 'Away'),
                 'notes': None, 'oppRank': None, 'opponent': eg['opp'], 'playoffRound': None, 'tv': None,
                 'utScore': None, 'oppScore': None, 'week': None}
            changes.append('added the game (it was not in the schedule)')
            plan['warnings'].append(f'{label}: game was missing from the schedule; added it. Check week, TV and conference.')
        else:
            gid = r['id']
        for k, side in (('utScore', 'tx'), ('oppScore', 'opp')):
            if g.get(k) is None:
                g[k] = sc[side]; changes.append(f'{k} {sc[side]}')
            elif int(num(g[k]) or 0) != sc[side]:
                plan['warnings'].append(f'{label}: site has {k}={g[k]}, ESPN has {sc[side]}; kept the site value.')
        if not g.get('box'):
            box = build_box(summ, eg['id'])
            for m in box_checks(box, sc['tx'], sc['opp']):
                plan['warnings'].append(f'{label}: {m}')
            g['box'] = box; changes.append('box score')
        g.setdefault('espnId', eg['id'])
        if not g.get('espnId'):
            g['espnId'] = eg['id']
        if not g.get('statsApplied'):
            if (g.get('date') or '') <= a.stats_through:
                g['statsApplied'] = True  # already counted in the hand-kept totals
            else:
                ch = apply_deltas(stats_now, stat_deltas(summ), positions, now, label)
                plan.setdefault('gameStats', {})[gid] = list(ch)
                for did, d in ch.items():
                    plan['stats'][did] = d
                    ex = next((x for x in stats_now if x['id'] == did), None)
                    if ex:
                        ex['data'] = d
                    else:
                        stats_now.append({'id': did, 'data': d})
                g['statsApplied'] = True
                changes.append(f'season totals ({len(ch)} player lines)')
        g['updatedAt'] = now
        plan['games'].append({'id': gid, 'data': g})
        plan['summary'].append(f"{label} ({sc['tx']}-{sc['opp']}): {', '.join(changes) or 'marked as counted'}")
    # Turn the plan into merge writes: only the fields that changed, each with the
    # version it was read at, so a document edited since the dump is refused, not overwritten.
    orig_g = {r['id']: r for r in games}
    orig_s = {r['id']: r for r in stats}
    # One batch per game that adds to the season totals: the game (with statsApplied)
    # and its stat lines commit together or not at all, so a failed write can be retried
    # without counting a game twice. Games that only get marked go in a last batch.
    batches, marks = [], []
    for e in plan['games']:
        gop = diff_op(f"seasons/{a.season}/games/{e['id']}", orig_g.get(e['id']), e['data'])
        sids = plan.get('gameStats', {}).get(e['id'])
        if sids:
            b = [gop] + [diff_op(f"seasons/{a.season}/stats/{d}", orig_s.get(d), plan['stats'][d]) for d in sids]
            b = [o for o in b if o['data']]
            if len(b) > 50:
                sys.exit(f'{e["id"]}: {len(b)} writes for one game, more than one call can hold')
            batches.append(b)
        elif gop['data']:
            marks.append(gop)
    for i in range(0, len(marks), 50):
        batches.append(marks[i:i + 50])
    plan['batches'] = batches
    if a.ops_dir:
        os.makedirs(a.ops_dir, exist_ok=True)
        for f in glob.glob(os.path.join(a.ops_dir, '*.json')):
            os.remove(f)
        out = []
        for bi, b in enumerate(batches):
            files = []
            for i, o in enumerate(b):
                fp = os.path.abspath(os.path.join(a.ops_dir, f'b{bi}_{i:03d}.json'))
                json.dump(o['data'], open(fp, 'w'))
                f = {'op': 'merge', 'path': o['path'], 'file_path': fp}
                if o.get('ifVersion'):
                    f['ifVersion'] = o['ifVersion']
                files.append(f)
            out.append(files)
        json.dump(out, open(os.path.join(a.ops_dir, 'batches.json'), 'w'), indent=1)
        print(f'{len(out)} write batches ({sum(map(len, out))} documents) in {a.ops_dir}/batches.json; '
              'send each batch as one db_write_files call, in order')
    json.dump(plan, open(a.out, 'w'), indent=1)
    print(f"games to write: {len(plan['games'])}, stat docs to write: {len(plan['stats'])}")
    for s in plan['summary']:
        print(' -', s)
    for w in plan['warnings']:
        print(' ! ', w)
    if not plan['games']:
        print('NOTHING NEW')


def diff_op(path, orig, new):
    if not orig:
        return {'op': 'merge', 'path': path, 'data': new}
    od = orig['data']
    data = {k: v for k, v in new.items() if od.get(k) != v}
    if set(data) <= {'updatedAt'}:
        data = {}
    return {'op': 'merge', 'path': path, 'ifVersion': orig.get('version'), 'data': data}


# ---------- snapshot ----------
def cmd_snapshot(a):
    seasons = load_dump(os.path.join(a.dump, 'seasons.txt'))
    if not seasons:
        sys.exit('no seasons.txt in dump folder')
    data = {}
    for se in seasons:
        d = {}
        for f in sorted(glob.glob(os.path.join(a.dump, f"{se['id']}__*.txt"))):
            sec = os.path.basename(f)[len(se['id']) + 2:-4]
            rows = [{'id': r['id'], **r['data']} for r in load_dump(f)]
            if rows:
                d[sec] = rows
        data[se['id']] = d
    snap = {'takenAt': datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
            'seasons': [{'id': s['id'], **s['data']} for s in seasons], 'data': data}
    js = json.dumps(snap, separators=(',', ':')).replace('</', '<\\/').replace('<!--', '<\\!--')
    s = open(a.html, encoding='utf-8').read()
    s2, k = re.subn(r'(<script id="hs-snapshot" type="application/json">)[\s\S]*?(</script>)',
                    lambda m: m.group(1) + js + m.group(2), s, count=1)
    if k != 1:
        sys.exit('snapshot tag not found')
    open(a.html, 'w', encoding='utf-8').write(s2)
    print('snapshot ok', len(js), {y: {k: len(v) for k, v in d.items()} for y, d in data.items()})


def main():
    p = argparse.ArgumentParser()
    sp = p.add_subparsers(dest='cmd', required=True)
    q = sp.add_parser('plan')
    q.add_argument('--season', required=True)
    q.add_argument('--games', required=True)
    q.add_argument('--stats', required=True)
    q.add_argument('--depth')
    q.add_argument('--numbers')
    q.add_argument('--stats-through', default=STATS_THROUGH_DEFAULT,
                   help='games on or before this date are already in the season totals')
    q.add_argument('--out', required=True)
    q.add_argument('--ops-dir', help='write one JSON file per database write here, plus files.json')
    q = sp.add_parser('snapshot')
    q.add_argument('--dump', required=True)
    q.add_argument('--html', required=True)
    a = p.parse_args()
    {'plan': cmd_plan, 'snapshot': cmd_snapshot}[a.cmd](a)


if __name__ == '__main__':
    main()
