"""Offline backtest of the forecaster on resolved prediction-market questions (no web research).

Labels + crowd baseline come from eval/data/markets.parquet (build_market_dataset.py).
Each question is posed "as of" t0 with only its text/rules; the model must not use hindsight.
(Questions were created after 2026-07-01 to limit training-data leakage.)

  python eval/backtest.py run   --models claude-opus-5-5:high,claude-sonnet-5-5:high --n 150
  python eval/backtest.py score

Raw forecasts -> eval/data/bt_forecasts.parquet (append/resume). Spend printed per run.
"""
from __future__ import annotations

import argparse
import asyncio
import math
import os
import re
import sys

import numpy as np
import pandas as pd
from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
load_dotenv()

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
MARKETS = os.path.join(DATA, "markets.parquet")
OUT = os.path.join(DATA, "bt_forecasts.parquet")
PRICES = {"claude-opus-5-5": (4.0, 20.0), "claude-sonnet-5-5": (2.0, 10.0),
          "claude-haiku-5-5": (0.10, 0.50), "claude-fable-5-2": (8.0, 40.0)}

PROMPT = """You are an expert superforecaster with an excellent calibration record.

Today is {today}. You have no internet access; reason from what you know up to today and the
question text. Do not assume any knowledge of events after today.

Question:
{title}

Resolution rules / description:
{desc}

The question closes on {close}.

Work through these steps, briefly:
(1) Resolution check: restate exactly what must happen, by when, for YES.
(2) Time left and the status quo outcome if nothing changes.
(3) Outside view: one or two reference classes and their base rates.
(4) Inside view: specific considerations that move you from the base rate, and by how much.
(5) A plausible path to YES and a plausible path to NO.
(6) Final calibration: respect the status quo; do not hedge toward 50% without reason; be
    confident when the evidence is strong.

The last thing you write is your final answer as: "Probability: ZZ%", 0-100"""


def parse_prob(text: str) -> float | None:
    m = re.findall(r"Probability:\s*([0-9]+(?:\.[0-9]+)?)\s*%", text)
    if not m:
        return None
    return min(max(float(m[-1]) / 100, 0.001), 0.999)


async def one(client, sem, row, model, effort):
    import anthropic
    prompt = PROMPT.format(today=pd.Timestamp(row.t0).strftime("%Y-%m-%d"), title=row.title,
                           desc=(row.description or "")[:4000],
                           close=pd.Timestamp(row.close).strftime("%Y-%m-%d"))
    async with sem:
        try:
            async with client.messages.stream(
                    model=model, max_tokens=32000, output_config={"effort": effort},
                    messages=[{"role": "user", "content": prompt}]) as st:
                r = await st.get_final_message()
        except anthropic.APIError as e:
            return dict(qid=row.qid, model=model, effort=effort, p=None, usd=0.0, err=str(e)[:200])
    text = "".join(b.text for b in r.content if b.type == "text")
    pi, po = PRICES.get(model, (4, 20))
    usd = (r.usage.input_tokens * pi + r.usage.output_tokens * po) / 1e6
    return dict(qid=row.qid, model=model, effort=effort, p=parse_prob(text), usd=usd,
                err=None if r.stop_reason != "refusal" else "refusal")


async def run(models: list[tuple[str, str]], n: int, samples: int, conc: int, seed: int):
    import anthropic
    df = pd.read_parquet(MARKETS)
    df["qid"] = df["source"].astype(str) + ":" + df["id"].astype(str)
    df = df.sample(frac=1, random_state=seed)
    frac = n / len(df)
    df = df.groupby("source", group_keys=False).apply(lambda g: g.head(max(1, round(len(g) * frac))))
    done = pd.read_parquet(OUT) if os.path.exists(OUT) else pd.DataFrame(columns=["qid", "model", "effort", "sample"])
    client = anthropic.AsyncAnthropic(max_retries=4)
    sem = asyncio.Semaphore(conc)
    jobs, keys = [], []
    for row in df.itertuples():
        for model, effort in models:
            for s in range(samples):
                hit = done[(done.qid == row.qid) & (done.model == model) & (done.effort == effort) & (done["sample"] == s)]
                if len(hit):
                    continue
                jobs.append(one(client, sem, row, model, effort))
                keys.append(s)
    print(f"{len(jobs)} calls to make")
    res = []
    partial = OUT + ".partial.parquet"
    for i, coro in enumerate(asyncio.as_completed(jobs)):
        res.append(await coro)
        if (i + 1) % 25 == 0:
            pd.DataFrame(res).to_parquet(partial, index=False)
            print(f"  {i + 1}/{len(jobs)}  spend so far ${sum(r['usd'] for r in res):.2f}", flush=True)
    # sample index: number within (qid, model, effort) group
    new = pd.DataFrame(res)
    if len(new):
        new["sample"] = new.groupby(["qid", "model", "effort"]).cumcount()
        if len(done):
            off = done.groupby(["qid", "model", "effort"]).size().rename("off").reset_index()
            new = new.merge(off, on=["qid", "model", "effort"], how="left").fillna({"off": 0})
            new["sample"] = (new["sample"] + new["off"]).astype(int)
            new = new.drop(columns="off")
        out = pd.concat([done, new], ignore_index=True) if len(done) else new
        out.to_parquet(OUT, index=False)
        if os.path.exists(partial):
            os.remove(partial)
    print(f"run spend ${new['usd'].sum() if len(new) else 0:.2f}; failures {new['p'].isna().sum() if len(new) else 0}")


def logit(p):
    p = np.clip(p, 0.005, 0.995)
    return np.log(p / (1 - p))


def scores(p, y):
    p = np.clip(np.asarray(p, float), 0.01, 0.99)
    brier = np.mean((p - y) ** 2)
    logs = np.mean(np.log(np.where(y == 1, p, 1 - p)))
    return brier, logs


def score():
    m = pd.read_parquet(MARKETS)
    m["qid"] = m["source"].astype(str) + ":" + m["id"].astype(str)
    f = pd.read_parquet(OUT).dropna(subset=["p"])
    f["arm"] = f["model"].str.replace("claude-", "") + ":" + f["effort"]
    arms = sorted(f["arm"].unique())
    piv = f.groupby(["qid", "arm"])["p"].apply(lambda s: 1 / (1 + np.exp(-logit(s.values).mean()))).unstack()
    piv = piv.dropna()
    d = m.set_index("qid").loc[piv.index]
    y = d["resolution"].values.astype(int)
    crowd = d["crowd_p_t0"].values
    print(f"n={len(piv)} questions with all arms; base rate YES={y.mean():.3f}; spend total ${f['usd'].sum():.2f}")
    rows = [("crowd(t0)", *scores(crowd, y))]
    for a in arms:
        rows.append((a, *scores(piv[a].values, y)))
    L = logit(piv[arms].values).mean(axis=1)
    for k in [0.8, 1.0, 1.2, 1.4, 1.6, 1.8, 2.0]:
        rows.append((f"pool x{k}", *scores(1 / (1 + np.exp(-k * L)), y)))
    # blend with crowd (diagnostic only - live bot has no crowd for AIB questions)
    rows.append(("pool+crowd 50/50", *scores(1 / (1 + np.exp(-(0.5 * L + 0.5 * logit(crowd)))), y)))
    # crowd blend: tune weight on half A, test on half B (and vice versa)
    rng = np.random.default_rng(0)
    idx = rng.permutation(len(y)); A, B = idx[: len(y) // 2], idx[len(y) // 2:]
    lc = logit(crowd)
    def blend(w, ii): return 1 / (1 + np.exp(-(w * lc[ii] + (1 - w) * L[ii])))
    ws = np.linspace(0, 1, 21)
    for tr, te, nm in [(A, B, "A->B"), (B, A, "B->A")]:
        w = ws[np.argmin([scores(blend(w, tr), y[tr])[0] for w in ws])]
        rows.append((f"blend w_crowd={w:.2f} tuned {nm} [test]", *scores(blend(w, te), y[te])))
        rows.append((f"  crowd on same test half {nm}", *scores(crowd[te], y[te])))
        rows.append((f"  pool on same test half {nm}", *scores(1 / (1 + np.exp(-L[te])), y[te])))
    out = pd.DataFrame(rows, columns=["arm", "brier", "mean_log"]).sort_values("brier")
    print(out.to_string(index=False, float_format=lambda x: f"{x:.4f}"))
    # calibration of the pool
    pp = 1 / (1 + np.exp(-L))
    bins = pd.cut(pp, [0, .1, .25, .4, .6, .75, .9, 1])
    print(pd.DataFrame({"p": pp, "y": y}).groupby(bins, observed=True).agg(n=("y", "size"), mean_p=("p", "mean"), freq=("y", "mean")).to_string(float_format=lambda x: f"{x:.3f}"))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "score"])
    ap.add_argument("--models", default="claude-opus-5-5:high,claude-sonnet-5-5:high")
    ap.add_argument("--n", type=int, default=150)
    ap.add_argument("--samples", type=int, default=1)
    ap.add_argument("--conc", type=int, default=6)
    ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    if a.cmd == "run":
        ms = [tuple(x.split(":")) for x in a.models.split(",")]
        asyncio.run(run(ms, a.n, a.samples, a.conc, a.seed))
    else:
        score()
