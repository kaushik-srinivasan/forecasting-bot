"""Forward scoring: our bot's live standing on each prize leaderboard (weekly metric).

Metaculus hides per-question resolutions from the API, but leaderboards are public, so the
leaderboard score/rank/coverage/prize of EvenlyTwilitAugur-bot IS the forward metric.

  python tools/forward_report.py            # print + append snapshot parquet
Env: METACULUS_TOKEN, KAM_BOT_USERNAME (default EvenlyTwilitAugur-bot),
     KAM_FORWARD_LOG (default local/forward_scores.parquet)
"""
from __future__ import annotations

import os
from datetime import datetime, timezone

import pandas as pd
import requests
from dotenv import load_dotenv

load_dotenv()
BOT = os.getenv("KAM_BOT_USERNAME", "EvenlyTwilitAugur-bot")
PROJECTS = {"fall-futureeval-2026": 33121, "minibench": "minibench", "market-pulse-26q4": 33131}
API = "https://www.metaculus.com/api"


def project_id(slug_or_id):
    if isinstance(slug_or_id, int):
        return slug_or_id
    r = requests.get(f"{API}/projects/tournaments/{slug_or_id}/", headers=HDR, timeout=30)
    return r.json().get("id") if r.ok else None


def main():
    rows = []
    for name, pid in PROJECTS.items():
        pid = project_id(pid)
        if not pid:
            print(f"{name}: project id not found"); continue
        r = requests.get(f"{API}/leaderboards/project/{pid}/", headers=HDR, timeout=60)
        if not r.ok:
            print(f"{name}: leaderboard HTTP {r.status_code}"); continue
        for lb in r.json():
            if not lb.get("is_primary_leaderboard", True):
                continue
            e = lb.get("entries") or []
            prized = [x for x in e if x.get("prize")]
            me = next((x for x in e if (x.get("user") or {}).get("username") == BOT), None)
            row = dict(ts=datetime.now(timezone.utc), project=name, project_id=pid,
                       n_entries=len(e), max_coverage=lb.get("max_coverage"),
                       prize_cutoff_score=prized[-1]["score"] if prized else None,
                       n_prized=len(prized),
                       rank=me and me.get("rank"), score=me and me.get("score"),
                       coverage=me and me.get("coverage"), prize=me and me.get("prize"))
            rows.append(row)
            print(f"{name}: rank {row['rank']} / {len(e)}  score {row['score']}  coverage "
                  f"{row['coverage']}/{row['max_coverage']}  prize {row['prize']}  "
                  f"(prize cutoff score {row['prize_cutoff_score']}, {len(prized)} paid)")
    path = os.getenv("KAM_FORWARD_LOG", os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "local", "forward_scores.parquet"))
    if rows:
        df = pd.DataFrame(rows)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if os.path.exists(path):
            df = pd.concat([pd.read_parquet(path), df], ignore_index=True)
        df.to_parquet(path, index=False)


HDR = {"Authorization": f"Token {os.getenv('METACULUS_TOKEN', '')}"} if os.getenv("METACULUS_TOKEN") else {}

if __name__ == "__main__":
    main()
