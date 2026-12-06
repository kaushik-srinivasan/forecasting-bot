"""Dry-run: forecast one question of each type from bot-testing-area, never publishes.
Usage: python smoke_test.py   (honours KAM_* env overrides)"""
import asyncio, logging, os, sys
from forecasting_tools import MetaculusClient
import kam_bot

logging.basicConfig(level=logging.WARNING)
qs = MetaculusClient().get_all_open_questions_from_tournament("bot-testing-area")
seen, pick = set(), []
for q in qs:
    t = type(q).__name__
    if t not in seen:
        seen.add(t); pick.append(q)
print("types:", [type(q).__name__ for q in pick], "of", len(qs), "open")
bot = kam_bot.build_bot(publish=False)
bot.skip_previously_forecasted_questions = False
reports = asyncio.run(bot.forecast_questions(pick, return_exceptions=True))
ok = 0
for q, r in zip(pick, reports):
    if isinstance(r, BaseException):
        print("FAIL", type(q).__name__, q.page_url, "->", repr(r)[:300])
    else:
        ok += 1
        print("OK  ", type(q).__name__, q.page_url, "->", str(r.prediction)[:160].replace("\n", " "))
print(f"{ok}/{len(pick)} succeeded")

kam_bot.LEDGER.flush("smoke", ok)
sys.exit(0 if ok == len(pick) else 1)
