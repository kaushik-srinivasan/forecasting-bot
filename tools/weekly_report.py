"""Weekly report: spend (from the persisted ledger) + forward leaderboard standing. Prints markdown."""
from __future__ import annotations

import io
import os
import sys
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import forward_report  # noqa: E402

out = [f"## Metaculus bot weekly report {datetime.now(timezone.utc):%Y-%m-%d}", ""]
path = os.getenv("KAM_SPEND_LOG", "logs/spend.parquet")
if os.path.exists(path):
    d = pd.read_parquet(path)
    d["ts"] = pd.to_datetime(d["ts"], utc=True)
    wk = d[d.ts >= datetime.now(timezone.utc) - timedelta(days=7)]
    nq = wk[wk.purpose == "research"].shape[0]  # one research call per forecast question
    research_usd = wk.loc[wk.purpose == "research", "usd"].sum()
    out += [f"- Spend last 7d (all rows): ${wk.usd.sum():.2f} over ~{nq} questions "
            f"(${wk.usd.sum() / max(nq, 1):.2f}/q); research ${research_usd:.2f}; all-time ${d.usd.sum():.2f}",
            "- By day: " + ", ".join(f"{k}: ${v:.2f}" for k, v in wk.groupby(wk.ts.dt.date).usd.sum().items()),
            "- By model: " + ", ".join(f"{k}: ${v:.2f}" for k, v in wk.groupby("model").usd.sum().items())]
else:
    out.append("- Spend ledger not found")
buf = io.StringIO()
with redirect_stdout(buf):
    forward_report.main()
out += ["", "### Leaderboards (forward score)"] + [f"- {l}" for l in buf.getvalue().splitlines()]
print("\n".join(out))
