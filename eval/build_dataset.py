"""Build resolved-question datasets (parquet). Token from .env METACULUS_TOKEN (never printed).
NOTE: with a bot-account token the API hides question.resolution and aggregation history for ALL
resolved questions (see report), so output is empty unless run with a human-account token."""
import re, json, time, sys, pathlib
from datetime import datetime, timezone
import requests, pandas as pd
ROOT = pathlib.Path(__file__).resolve().parent
tok = re.search(r'METACULUS_TOKEN\s*=\s*(\S+)', (ROOT.parent/'.env').read_text()).group(1).strip('"\'')
H = {'Authorization': 'Token ' + tok}
BASE = 'https://www.metaculus.com/api/'
MIN_OPEN = datetime(2026, 6, 1, tzinfo=timezone.utc)
MIN_RES = datetime(2026, 7, 1, tzinfo=timezone.utc)
PRIMARY = ['metaculus-cup-fall-2026', 'metaculus-cup-summer-2026', 'market-pulse-26q3', 'market-pulse-26q4', None]
AIB = ['fall-futureeval-2026', 'summer-futureeval-2026']
_last = [0.0]

def get(path, **params):
    for i in range(6):
        w = 1.0 - (time.time() - _last[0])
        if w > 0: time.sleep(w)
        _last[0] = time.time()
        r = requests.get(BASE + path, headers=H, params=params, timeout=60)
        if r.status_code == 429: time.sleep(5 * 2 ** i); continue
        r.raise_for_status(); return r.json()
    raise RuntimeError('429 persists')

def ts(s): return datetime.fromisoformat(s.replace('Z', '+00:00')) if s else None
RESOLVED_OK = lambda q: q.get('resolution') not in (None, 'annulled', 'ambiguous')

def posts(tour, ftype):
    off = 0
    while True:
        p = dict(limit=100, offset=off, with_cp='true', order_by='-actual_resolve_time', statuses='resolved')
        if tour: p['tournaments'] = tour
        if ftype: p['forecast_type'] = ftype
        d = get('posts/', **p)
        for x in d['results']: yield x
        if not d.get('next') or not d['results']: return
        off += 100

def cp_at(hist, t):
    best = None
    for h in hist or []:
        if ts(h['start_time']) <= t: best = h
    return best

def pval(h):
    if not h: return None, None
    v = (h.get('centers') or h.get('means') or [None])[0]
    return v, h.get('forecaster_count')

def binary_rows(tour_list):
    rows, seen = [], set()
    for tour in tour_list:
        for x in posts(tour, 'binary'):
            q = x.get('question') or {}
            rt = ts(q.get('actual_resolve_time'))
            if tour is None and (rt is None or rt < MIN_RES): break  # ordered by -resolve time
            if not RESOLVED_OK(q) or q['id'] in seen or q['type'] != 'binary': continue
            ot, ct = ts(q['open_time']), ts(q['scheduled_close_time'])
            if ot is None or ot < MIN_OPEN: continue
            seen.add(q['id'])
            full = get(f"posts/{x['id']}/")['question']
            t0 = ot + 0.4 * (ct - ot)
            aggs = full['aggregations'].get('recency_weighted') or {}
            hist = aggs.get('history') or []
            c0, n0 = pval(cp_at(hist, t0))
            cf, _ = pval(cp_at(hist, ct))
            rows.append(dict(post_id=x['id'], question_id=q['id'], tournament=tour or 'general', title=q['title'],
                type='binary', open_time=ot, close_time=ct, resolve_time=rt, t0=t0,
                resolution=1 if q['resolution'] == 'yes' else 0, cp_t0=c0, cp_final=cf, n_forecasters_t0=n0,
                description=full.get('description'), resolution_criteria=full.get('resolution_criteria'),
                fine_print=full.get('fine_print'), url=f"https://www.metaculus.com/questions/{x['id']}/"))
    return rows

def aib_rows():
    rows = []
    for tour in AIB:
        for x in posts(tour, None):
            q = x.get('question') or {}
            if not RESOLVED_OK(q): continue
            ot = ts(q['open_time'])
            if ot is None or ot < MIN_OPEN: continue
            full = get(f"posts/{x['id']}/")['question']
            rows.append(dict(post_id=x['id'], question_id=q['id'], tournament=tour, title=q['title'], type=q['type'],
                open_time=ot, close_time=ts(q['scheduled_close_time']), resolve_time=ts(q['actual_resolve_time']),
                resolution=q['resolution'], cp_t0=None, cp_final=None, n_forecasters_t0=None,
                description=full.get('description'), resolution_criteria=full.get('resolution_criteria'),
                fine_print=full.get('fine_print'), scaling=json.dumps(full.get('scaling')),
                options=json.dumps(full.get('options')), unit=full.get('unit'),
                open_upper_bound=full.get('open_upper_bound'), open_lower_bound=full.get('open_lower_bound'),
                url=f"https://www.metaculus.com/questions/{x['id']}/"))
    return rows

if __name__ == '__main__':
    (ROOT/'data').mkdir(exist_ok=True)
    b = pd.DataFrame(binary_rows(PRIMARY)); b.to_parquet(ROOT/'data'/'resolved.parquet', index=False)
    a = pd.DataFrame(aib_rows()); a.to_parquet(ROOT/'data'/'resolved_aib.parquet', index=False)
    print('binary', len(b), 'aib', len(a))
    if len(b):
        print(b.groupby('tournament').size()); print('cp_t0 frac', b.cp_t0.notna().mean(), 'yes rate', b.resolution.mean())
    if len(a): print(a.groupby(['tournament', 'type']).size())
