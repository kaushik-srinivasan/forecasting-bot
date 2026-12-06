"""Resolved binary prediction-market dataset (Polymarket + Manifold) -> eval/data/markets.parquet.
Resumable: every API response is cached under $KAM_RAW_CACHE (default <repo>/local/raw, gitignored). ~2 req/s."""
import os, threading, json, time, hashlib, random, pathlib, re, sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import requests, pandas as pd
ROOT = pathlib.Path(__file__).resolve().parent
RAW = pathlib.Path(os.getenv('KAM_RAW_CACHE') or (pathlib.Path(__file__).resolve().parent.parent / 'local' / 'raw')); RAW.mkdir(parents=True, exist_ok=True)
D = lambda s: datetime.fromisoformat(s).replace(tzinfo=timezone.utc)
CREATED_MIN, RES_MIN, RES_MAX = D('2026-07-01'), D('2026-08-01'), D('2026-12-05')
N_POLY, N_MANI, MAXGRP, SPORT_FRAC = 250, 150, 3, 0.15
_last = [0.0]; _lock = threading.Lock(); random.seed(7)

def get(url, params=None):
    key = hashlib.md5((url + json.dumps(params, sort_keys=True)).encode()).hexdigest()
    f = RAW / (key + '.json')
    if f.exists(): return json.loads(f.read_text(encoding='utf-8'))
    for i in range(6):
        with _lock:
            w = 0.5 - (time.time() - _last[0])
            if w > 0: time.sleep(w)
            _last[0] = time.time()
        try: r = requests.get(url, params=params, timeout=60)
        except requests.RequestException: time.sleep(2 ** i); continue
        if r.status_code == 429 or r.status_code >= 500: time.sleep(2 * 2 ** i); continue
        if 400 <= r.status_code < 500: return None
        r.raise_for_status()
        j = r.json(); f.write_text(json.dumps(j), encoding='utf-8'); return j
    return None

SPORT = re.compile(r'\b(vs\.?|nba|nfl|mlb|nhl|ufc|fifa|world cup|premier league|champions league|la liga|serie a|bundesliga|olympic|tennis|wimbledon|us open|grand slam|f1|formula 1|grand prix|super bowl|playoffs?|match|game \d|win the \d{4} (nba|nfl|mlb|nhl)|ncaa|touchdown|goals?|points|rebounds|set \d|cricket|ipl|golf|masters|boxing)\b', re.I)
CATS = [('crypto', r'bitcoin|btc|ethereum|\beth\b|solana|crypto|token|coinbase|binance|dogecoin|xrp'),
 ('econ', r'fed\b|interest rate|inflation|cpi|gdp|recession|unemployment|jobs report|tariff|stock|s&p|nasdaq|dow|oil|gold|treasury|yield|earnings|fomc|rate cut'),
 ('tech', r'openai|gpt|gemini|claude|anthropic|apple|google|nvidia|microsoft|tesla|spacex|\bai\b|iphone|meta\b|amazon|ipo|launch|release'),
 ('geopolitics', r'ukraine|russia|china|taiwan|israel|iran|gaza|hamas|nato|ceasefire|war\b|putin|zelensky|hormuz|venezuela|north korea|sanction|invade|strike'),
 ('politics', r'election|president|trump|biden|senate|congress|governor|mayor|vote|poll|parliament|prime minister|party|nominee|primary|shutdown|bill|supreme court|democrat|republican')]
def category(title, desc=''):
    t = (title or '').lower()
    if SPORT.search(title or ''): return 'sports'
    for c, p in CATS:
        if re.search(p, t): return c
    return 'other'

def at(hist, t):  # hist: list of (ts_sec, p) ascending; last point <= t
    best = None
    for ts, p in hist:
        if ts <= t: best = (ts, p)
        else: break
    return best

# ---------------- Polymarket ----------------
def poly_candidates():
    out, off = [], 0
    while off < 6000:
        j = get('https://gamma-api.polymarket.com/markets', dict(closed='true', limit=100, offset=off, order='volumeNum', ascending='false',
            start_date_min='2026-07-01T00:00:00Z', end_date_min='2026-08-01T00:00:00Z', end_date_max='2026-12-06T00:00:00Z', volume_num_min=50000))
        if not j: break
        for m in j:
            try:
                outs = json.loads(m['outcomes']); pr = [float(x) for x in json.loads(m['outcomePrices'])]
                toks = json.loads(m['clobTokenIds'])
                if outs != ['Yes', 'No'] or sorted(pr) != [0.0, 1.0]: continue
                cr, cl = datetime.fromisoformat(m['createdAt'].replace('Z', '+00:00')), datetime.fromisoformat(m['closedTime'].replace(' ', 'T').replace('+00', '+00:00'))
                if cr < CREATED_MIN or not (RES_MIN <= cl <= RES_MAX) or (cl - cr).days < 3: continue
                ev = (m.get('events') or [{}])[0]
                out.append(dict(m=m, yes=1 if pr[0] == 1.0 else 0, tok=toks[0], cr=cr, cl=cl, grp=str(ev.get('id') or m['id']), slug=ev.get('slug') or m.get('slug')))
            except Exception: continue
        if len(j) < 100: break
        off += 100
    return out

def poly_row(c):
    m = c['m']; t0 = c['cr'] + 0.4 * (c['cl'] - c['cr']); ts0 = int(t0.timestamp())
    h = get('https://clob.polymarket.com/prices-history', dict(market=c['tok'], startTs=ts0 - 3 * 86400, endTs=ts0 + 3600, fidelity=60))
    hist = [(x['t'], x['p']) for x in (h or {}).get('history', [])]
    a = at(hist, ts0)
    if not a or ts0 - a[0] > 86400: return None
    b = at(hist, ts0 - 86400)
    return dict(source='polymarket', id=m['id'], title=m['question'], description=(m.get('description') or '')[:4000], created=c['cr'], t0=t0, close=c['cl'],
        resolution=c['yes'], crowd_p_t0=a[1], crowd_p_tminus1d=b[1] if b and ts0 - 86400 - b[0] <= 86400 else None,
        volume_or_bettors=float(m['volumeNum']), url=f"https://polymarket.com/event/{c['slug']}")

# ---------------- Manifold ----------------
def mani_candidates():
    out, off = [], 0
    while off < 100000:
        j = get('https://api.manifold.markets/v0/search-markets', dict(filter='resolved', contractType='BINARY', sort='newest', limit=1000, offset=off))
        if not j: break
        for m in j:
            cr = datetime.fromtimestamp(m['createdTime'] / 1000, timezone.utc)
            if cr < CREATED_MIN: continue
            if m.get('resolution') not in ('YES', 'NO') or m.get('uniqueBettorCount', 0) < 15: continue
            rt = datetime.fromtimestamp(m['resolutionTime'] / 1000, timezone.utc)
            cl = min(rt, datetime.fromtimestamp(m['closeTime'] / 1000, timezone.utc)) if m.get('closeTime') else rt
            if not (RES_MIN <= rt <= RES_MAX) or (cl - cr).days < 3: continue
            out.append(dict(m=m, yes=1 if m['resolution'] == 'YES' else 0, cr=cr, cl=cl))
        if len(j) < 1000 or datetime.fromtimestamp(j[-1]['createdTime'] / 1000, timezone.utc) < CREATED_MIN: break
        off += 1000
    return out

def mani_row(c):
    m = c['m']; t0 = c['cr'] + 0.4 * (c['cl'] - c['cr']); ms = int(t0.timestamp() * 1000)
    def p_at(t):
        b = get('https://api.manifold.markets/v0/bets', dict(contractId=m['id'], beforeTime=t, limit=1))
        return b[0]['probAfter'] if b else None
    p0 = p_at(ms)
    if p0 is None: return None
    d = get('https://api.manifold.markets/v0/market/' + m['id']) or {}
    c['grp'] = (d.get('groupSlugs') or [m['creatorId']])[0]
    return dict(source='manifold', id=m['id'], title=m['question'], description=(d.get('textDescription') or '')[:4000], created=c['cr'], t0=t0, close=c['cl'],
        resolution=c['yes'], crowd_p_t0=p0, crowd_p_tminus1d=p_at(ms - 86400000), volume_or_bettors=m['uniqueBettorCount'], url=m['url'])

def select(cands, rowfn, n, groupfn=lambda c: c['grp']):
    random.shuffle(cands); rows, g, sport = [], {}, 0
    with ThreadPoolExecutor(8) as ex: pre = list(ex.map(lambda c: (c, rowfn(c)), cands))  # cached, ~2 req/s overall
    for c, r in pre:
        if len(rows) >= n: break
        if r is None: continue
        k = groupfn(c)
        if g.get(k, 0) >= MAXGRP: continue
        is_sp = category(c['m'].get('question')) == 'sports'
        if is_sp and sport >= SPORT_FRAC * n: continue
        if rowfn is mani_row:
            k = c['grp']
            if g.get(k, 0) >= (10 if len(k) > 20 else MAXGRP): continue  # long key = creatorId fallback (no group)
        r['category'] = category(r['title']); g[k] = g.get(k, 0) + 1; sport += is_sp; rows.append(r)
    return rows

if __name__ == '__main__':
    pc = poly_candidates(); print('poly candidates', len(pc), flush=True)
    pr = select(pc, poly_row, N_POLY)
    mc = mani_candidates(); print('mani candidates', len(mc), flush=True)
    mr = select(mc, mani_row, N_MANI, groupfn=lambda c: c['m']['id'])
    df = pd.DataFrame(pr + mr)
    cols = ['source', 'id', 'title', 'description', 'category', 'created', 't0', 'close', 'resolution', 'crowd_p_t0', 'crowd_p_tminus1d', 'volume_or_bettors', 'url']
    df = df[cols]; df.to_parquet(ROOT / 'data' / 'markets.parquet', index=False)
    print(df.groupby(['source', 'category']).size().unstack(0).fillna(0).astype(int))
    for s, g in df.groupby('source'):
        print(s, len(g), 'yes_rate %.3f' % g.resolution.mean(), 'brier %.4f' % ((g.crowd_p_t0 - g.resolution) ** 2).mean(), 'baseline(0.5) 0.25')
    print('all brier %.4f' % ((df.crowd_p_t0 - df.resolution) ** 2).mean())
