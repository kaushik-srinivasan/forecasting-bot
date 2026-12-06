"""KAM forecasting bot - subclass of the official Fall 2026 template, Claude-direct.

Improvements over the template:
  1. ENSEMBLE of current Claude models (Anthropic API direct, no OpenRouter): the "default"
     forecaster rotates across KAM_ENSEMBLE; binary forecasts are pooled in log-odds space and
     optionally extremized (KAM_EXTREMIZE, tuned on the offline backtest in eval/).
  2. RESEARCH = Claude Opus with Anthropic's server-side web search (sourced rundown: status vs
     resolution criteria, base rates, scheduled events, market/expert views) + AskNews if creds.
  3. Binary prompt: explicit resolution check -> status quo -> outside view -> inside view.
  4. Per-run SPEND LEDGER (tokens + web searches -> $), printed and appended to a parquet log.

Config via env (all optional):
  KAM_ENSEMBLE    comma-separated litellm model ids
  KAM_SAMPLES     samples per model per question (default 1)
  KAM_EFFORT      reasoning effort for forecasters (default high)
  KAM_EXTREMIZE   log-odds multiplier for pooled binary forecasts (default 1.0)
  KAM_RESEARCH    comma-separated: claude_web, asknews (default: all available)
  KAM_SPEND_LOG   parquet path for the spend ledger (default logs/spend.parquet)
  KAM_DAILY_CAP_USD  hard cap, default "off"; KAM_ALERT_ABS_USD (150) / KAM_ALERT_MULT (3) spike alert
  KAM_ALERT_FILE  alert file written on a spend spike (default logs/ALERT.txt)
  KAM_RESEARCH_MODEL / KAM_RESEARCH_EFFORT (high) / KAM_RESEARCH_SEARCHES (10)

Run:  python kam_bot.py --mode test_questions --dry-run
"""
from __future__ import annotations

import argparse
import asyncio
import itertools
import logging
import math
import os
from datetime import datetime, timezone
from typing import Literal

import litellm
from dotenv import load_dotenv
from forecasting_tools import (
    AskNewsSearcher,
    BinaryQuestion,
    GeneralLlm,
    MetaculusClient,
    MetaculusQuestion,
    ReasonedPrediction,
    clean_indents,
)
from litellm.integrations.custom_logger import CustomLogger

from main import FallTemplateBot2026

load_dotenv()
logger = logging.getLogger(__name__)

DEFAULT_ENSEMBLE = [  # backtest 2026-12-06: Opus 5.5 beat Sonnet 5.5 (Brier .225 vs .246, n=100)
    "anthropic/claude-opus-5-5",
] * 5
RESEARCH_MODEL = os.getenv("KAM_RESEARCH_MODEL", "claude-opus-5-5")
PARSER_MODEL = os.getenv("KAM_PARSER", "anthropic/claude-haiku-5-5")

# $ per 1M tokens (input, output, cache_read). Web search: $10 / 1000 searches.
PRICES = {
    "claude-opus-5-5": (4.0, 20.0, 0.20),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
    "claude-fable-5-2": (8.0, 40.0, 0.20),
}
WEB_SEARCH_COST = 0.01


# ------------------------------------------------------------------ spend ledger
class SpendLedger(CustomLogger):
    def __init__(self) -> None:
        super().__init__()
        self.rows: list[dict] = []

    def add(self, model: str, in_tok: int, out_tok: int, cache_read: int = 0,
            searches: int = 0, purpose: str = "") -> None:
        key = model.split("/")[-1]
        pi, po, pc = PRICES.get(key, (4.0, 20.0, 0.2))
        usd = (in_tok * pi + out_tok * po + cache_read * pc) / 1e6 + searches * WEB_SEARCH_COST
        self.rows.append(dict(ts=datetime.now(timezone.utc), model=key, purpose=purpose,
                              input_tokens=in_tok, output_tokens=out_tok,
                              cache_read_tokens=cache_read, web_searches=searches, usd=usd))

    async def async_log_success_event(self, kwargs, response_obj, start_time, end_time):
        self._log(kwargs, response_obj)

    def log_success_event(self, kwargs, response_obj, start_time, end_time):
        self._log(kwargs, response_obj)

    def _log(self, kwargs, response_obj):
        try:
            u = getattr(response_obj, "usage", None)
            if u is None:
                return
            model = str(kwargs.get("model", "?"))
            if "claude" not in model:
                logger.error(f"NON-ANTHROPIC MODEL CALLED: {model}")
            cache_read = getattr(u, "cache_read_input_tokens", 0) or 0
            self.add(kwargs.get("model", "?"), (u.prompt_tokens or 0) - cache_read,
                     u.completion_tokens or 0, cache_read, purpose="litellm")
        except Exception as e:  # never break forecasting over accounting
            logger.debug(f"spend log failed: {e}")

    def total(self) -> float:
        return sum(r["usd"] for r in self.rows)

    def flush(self, run_label: str, n_questions: int) -> None:
        tot = self.total()
        by_model: dict[str, float] = {}
        for r in self.rows:
            by_model[r["model"]] = by_model.get(r["model"], 0) + r["usd"]
        logger.info(f"SPEND run={run_label} total=${tot:.3f} questions={n_questions} "
                    f"per_q=${tot / max(n_questions, 1):.3f} by_model="
                    + ", ".join(f"{k}:${v:.3f}" for k, v in sorted(by_model.items())))
        path = os.getenv("KAM_SPEND_LOG", "logs/spend.parquet")
        if not path:
            return
        try:
            import pandas as pd
            # zero-cost heartbeat row when nothing was forecast, so the ledger file always exists
            # (keeps the Actions cache chain alive); appended to the restored ledger below.
            rows = self.rows or [dict(ts=datetime.now(timezone.utc), model="-", purpose="heartbeat",
                                      input_tokens=0, output_tokens=0, cache_read_tokens=0,
                                      web_searches=0, usd=0.0)]
            df = pd.DataFrame(rows).assign(run=run_label)
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
            if os.path.exists(path):
                df = pd.concat([pd.read_parquet(path), df], ignore_index=True)
            df.to_parquet(path, index=False)
        except Exception as e:
            logger.warning(f"could not write spend log: {e}")


LEDGER = SpendLedger()


def _ledger_daily() -> "dict":
    """{date: usd} from the persistent ledger (local parquet, or Actions cache-restored parquet)."""
    path = os.getenv("KAM_SPEND_LOG", "logs/spend.parquet")
    if not path or not os.path.exists(path):
        return {}
    try:
        import pandas as pd
        df = pd.read_parquet(path)
        d = pd.to_datetime(df["ts"], utc=True).dt.date
        return df.groupby(d)["usd"].sum().to_dict()
    except Exception as e:
        logger.warning(f"could not read spend log: {e}")
        return {}


_DAILY = _ledger_daily()
PRIOR_TODAY = float(_DAILY.get(datetime.now(timezone.utc).date(), 0.0))
# Hard cap is OFF by default (Kaushik 2026-12-05: maximise accuracy). Set KAM_DAILY_CAP_USD to re-enable.
_cap_env = (os.getenv("KAM_DAILY_CAP_USD") or "off").strip().lower()
DAILY_CAP = float("inf") if _cap_env in ("", "off", "none", "0") else float(_cap_env)
ALERT_ABS_USD = float(os.getenv("KAM_ALERT_ABS_USD") or "150")
ALERT_MULT = float(os.getenv("KAM_ALERT_MULT") or "3")


class SpendCapReached(RuntimeError):
    pass


def check_cap() -> None:
    spent = PRIOR_TODAY + LEDGER.total()
    if spent >= DAILY_CAP:
        raise SpendCapReached(f"daily spend cap ${DAILY_CAP:.0f} reached (${spent:.2f} today); skipping")


def spend_alert() -> str | None:
    """Alert-only spike guard (never halts): today's UTC spend > ALERT_MULT x trailing-7-day mean
    or > ALERT_ABS_USD. Writes KAM_ALERT_FILE (workflow turns it into a GitHub issue)."""
    from datetime import timedelta
    today = datetime.now(timezone.utc).date()
    spent = PRIOR_TODAY + LEDGER.total()
    prev = [_DAILY.get(today - timedelta(days=k), 0.0) for k in range(1, 8)]
    days_with_data = [v for v in prev if v > 0]
    avg7 = sum(days_with_data) / len(days_with_data) if days_with_data else 0.0
    reasons = []
    if spent > ALERT_ABS_USD:
        reasons.append(f"today ${spent:.2f} > ${ALERT_ABS_USD:.0f}/day")
    if avg7 > 0 and spent > ALERT_MULT * avg7:
        reasons.append(f"today ${spent:.2f} > {ALERT_MULT:g}x trailing-7d avg ${avg7:.2f}")
    if not reasons:
        return None
    msg = (f"SPEND ALERT {today.isoformat()}: " + "; ".join(reasons)
           + f". This run ${LEDGER.total():.2f}. Bot NOT halted (alert-only).")
    logger.warning(msg)
    path = os.getenv("KAM_ALERT_FILE", "logs/ALERT.txt")
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(msg + "\n")
    except Exception as e:
        logger.warning(f"could not write alert file: {e}")
    return msg


def _env_list(name: str, default: list[str]) -> list[str]:
    raw = os.getenv(name, "").strip()
    return [x.strip() for x in raw.split(",") if x.strip()] or default


def _have(*keys: str) -> bool:
    return all(os.getenv(k) and os.getenv(k) != "REPLACE_ME" for k in keys)


def pool_binary(probs: list[float], extremize: float = 1.0) -> float:
    """Mean in log-odds space, times an extremizing factor, clamped to [0.01, 0.99]."""
    ps = [min(max(p, 0.005), 0.995) for p in probs]
    lo = sum(math.log(p / (1 - p)) for p in ps) / len(ps) * extremize
    return min(max(1 / (1 + math.exp(-lo)), 0.01), 0.99)


# ------------------------------------------------------------------ research
RESEARCH_SYSTEM = (
    "You are a meticulous research assistant to a superforecaster. Use web search to gather "
    "the freshest relevant facts. Report facts with dates and source names; do not forecast."
)


def research_prompt(question: MetaculusQuestion) -> str:
    return clean_indents(
        f"""
        Today is {datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")}.
        Research the forecasting question below and write a concise, sourced brief (<= 600 words):
        (1) The latest relevant facts and their dates (search for news from the last few days).
        (2) Current status vs the resolution criteria: if it resolved today, what would it be?
            For numeric questions give the latest value of the quantity and its recent trend /
            volatility.
        (3) Base rates / historical frequencies for similar events.
        (4) Scheduled events before the resolution date that could change the outcome.
        (5) What prediction markets, polls, official forecasts or experts currently say.
        Flag anything uncertain or conflicting.

        Question: {question.question_text}
        Resolution criteria: {question.resolution_criteria}
        Fine print: {question.fine_print}
        Background: {(question.background_info or "")[:3000]}
        """
    )


async def claude_web_research(question: MetaculusQuestion,
                              max_searches: int = int(os.getenv("KAM_RESEARCH_SEARCHES") or "10")) -> str:
    import anthropic

    client = anthropic.AsyncAnthropic()
    msgs = [{"role": "user", "content": research_prompt(question)}]
    text = ""
    for _ in range(3):  # handle pause_turn continuations
        r = await client.messages.create(
            model=RESEARCH_MODEL,
            max_tokens=16000,
            system=RESEARCH_SYSTEM,
            output_config={"effort": os.getenv("KAM_RESEARCH_EFFORT") or "high"},
            tools=[{"type": "web_search_20260318", "name": "web_search", "max_uses": max_searches}],
            messages=msgs,
        )
        u = r.usage
        searches = getattr(getattr(u, "server_tool_use", None), "web_search_requests", 0) or 0
        LEDGER.add(RESEARCH_MODEL, u.input_tokens, u.output_tokens,
                   u.cache_read_input_tokens or 0, searches, purpose="research")
        text += "".join(b.text for b in r.content if b.type == "text")
        if r.stop_reason != "pause_turn":
            break
        msgs.append({"role": "assistant", "content": r.content})
    return text.strip()


# ------------------------------------------------------------------ bot
class KamBot(FallTemplateBot2026):
    _max_concurrent_questions = 3
    _concurrency_limiter = asyncio.Semaphore(_max_concurrent_questions)

    def __init__(self, *args, ensemble: list[str], research: list[str],
                 extremize: float = 1.0, effort: str = "high", **kwargs):
        self._ensemble = [
            GeneralLlm(model=m, timeout=600, allowed_tries=3, reasoning_effort=effort,
                       max_tokens=32000)
            for m in ensemble
        ]
        self._rotation = itertools.cycle(self._ensemble)
        self._research_sources = research
        self._extremize = extremize
        super().__init__(*args, **kwargs)
        self._force_anthropic_llms()

    @classmethod
    def _llm_config_defaults(cls) -> dict:
        # Never fall back to the framework/template defaults (openrouter/openai ids).
        return {
            "default": GeneralLlm(model=DEFAULT_ENSEMBLE[0]),
            "summarizer": PARSER_MODEL,
            "researcher": f"anthropic/{RESEARCH_MODEL}",
            "parser": PARSER_MODEL,
        }

    def _force_anthropic_llms(self) -> None:
        """Replace any non-Anthropic llm the framework merged in (any version) with our models."""
        for purpose, llm in list(self._llms.items()):
            name = llm.model if isinstance(llm, GeneralLlm) else str(llm)
            if llm is None or name.startswith("anthropic/") or name.startswith("asknews"):
                continue
            repl = f"anthropic/{RESEARCH_MODEL}" if purpose in ("researcher", "default") else PARSER_MODEL
            logger.info(f"overriding non-Anthropic llm for '{purpose}': {name} -> {repl}")
            self._llms[purpose] = GeneralLlm(model=repl) if isinstance(llm, GeneralLlm) else repl

    def get_llm(self, purpose: str = "default", guarantee_type=None):
        if purpose == "default":
            llm = next(self._rotation)
            return llm.model if guarantee_type == "string_name" else llm
        return super().get_llm(purpose, guarantee_type)

    async def run_research(self, question: MetaculusQuestion) -> str:
        check_cap()  # raising here skips the question (forecast_on_tournament return_exceptions)
        async with self._concurrency_limiter:
            check_cap()
            jobs, labels = [], []
            if "claude_web" in self._research_sources:
                jobs.append(claude_web_research(question))
                labels.append("WEB RESEARCH (Claude + web search)")
            if "asknews" in self._research_sources:
                jobs.append(AskNewsSearcher().call_preconfigured_version(
                    "asknews/news-summaries", question.question_text))
                labels.append("NEWS (AskNews)")
            if not jobs:
                return ""
            results = await asyncio.gather(*jobs, return_exceptions=True)
            parts = []
            for label, res in zip(labels, results):
                if isinstance(res, Exception):
                    logger.warning(f"research source {label} failed: {res!r}")
                    continue
                parts.append(f"=== {label} ===\n{res}")
            research = "\n\n".join(parts)
            logger.info(f"Research for {question.page_url}:\n{research[:3000]}")
            return research

    async def _aggregate_predictions(self, predictions, question):
        if isinstance(question, BinaryQuestion) and predictions:
            probs = [float(p) for p in predictions]
            pooled = pool_binary(probs, self._extremize)
            logger.info(f"binary pool {question.page_url}: {['%.3f' % p for p in probs]} -> {pooled:.3f}")
            return pooled
        return await super()._aggregate_predictions(predictions, question)

    async def _run_forecast_on_binary(
        self, question: BinaryQuestion, research: str
    ) -> ReasonedPrediction[float]:
        prompt = clean_indents(
            f"""
            You are an expert superforecaster with an excellent calibration record.

            Question:
            {question.question_text}

            Background:
            {question.background_info}

            Resolution criteria (not yet satisfied):
            {question.resolution_criteria}

            {question.fine_print}

            Research:
            {research}

            Today is {datetime.now(timezone.utc).strftime("%Y-%m-%d")}.

            Work through these steps, briefly:
            (1) Resolution check: restate exactly what must happen, by when, for YES. Note any
                technicality in the criteria or fine print that could decide it.
            (2) Time left until the outcome is known, and the status quo outcome if nothing changes.
            (3) Outside view: name one or two reference classes and their base rates.
            (4) Inside view: the specific evidence above that should move you away from the base
                rate, and by how much. Weigh scheduled events and how fast things can change in
                the time remaining.
            (5) A plausible path to YES and a plausible path to NO.
            (6) Final calibration: the world usually changes slowly, so respect the status quo;
                but do not hedge toward 50% without reason. Be confident when the evidence is
                strong (near-certain outcomes deserve 2-5% or 95-98%).
            {self._get_conditional_disclaimer_if_necessary(question)}

            The last thing you write is your final answer as: "Probability: ZZ%", 0-100
            """
        )
        return await self._binary_prompt_to_forecast(question, prompt)


def build_bot(publish: bool) -> KamBot:
    ensemble = _env_list("KAM_ENSEMBLE", DEFAULT_ENSEMBLE)
    samples = int(os.getenv("KAM_SAMPLES") or "1")
    available = []
    if _have("ANTHROPIC_API_KEY"):
        available.append("claude_web")
    if _have("ASKNEWS_API_KEY") or _have("ASKNEWS_CLIENT_ID", "ASKNEWS_SECRET"):
        available.append("asknews")
    research = _env_list("KAM_RESEARCH", available)
    extremize = float(os.getenv("KAM_EXTREMIZE") or "0.9")  # backtest: mild shrink beat x1.0
    effort = os.getenv("KAM_EFFORT") or "high"
    logger.info(f"ensemble={ensemble} samples/model={samples} research={research} "
                f"extremize={extremize} effort={effort}")
    return KamBot(
        ensemble=ensemble,
        research=research,
        extremize=extremize,
        effort=effort,
        research_reports_per_question=1,
        predictions_per_research_report=len(ensemble) * samples,
        use_research_summary_to_forecast=False,
        publish_reports_to_metaculus=publish,
        folder_to_save_reports_to=os.getenv("KAM_REPORTS_DIR") or None,
        skip_previously_forecasted_questions=True,
        extra_metadata_in_explanation=True,
        llms={
            "default": GeneralLlm(model=ensemble[0]),  # placeholder; get_llm rotates
            "summarizer": PARSER_MODEL,
            "researcher": f"anthropic/{RESEARCH_MODEL}",
            "parser": PARSER_MODEL,
        },
    )


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    )
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--mode",
        choices=["tournament", "market_pulse", "metaculus_cup", "test_questions"],
        default="tournament",
    )
    ap.add_argument("--dry-run", action="store_true", help="forecast but do not publish")
    ap.add_argument("--extra", default=os.getenv("KAM_EXTRA_TOURNAMENTS") or "market-pulse-26q4",
                    help="comma-separated extra tournament slugs/ids to also forecast")
    args = ap.parse_args()
    mode = args.mode

    logger.info(f"daily cap {DAILY_CAP}; already spent today ${PRIOR_TODAY:.2f}")
    if PRIOR_TODAY >= DAILY_CAP:
        logger.warning("daily spend cap already reached - exiting without forecasting")
        raise SystemExit(0)
    bot = build_bot(publish=not args.dry_run)
    client = MetaculusClient()

    async def run_all(targets):
        out = []
        for t in targets:
            out += await bot.forecast_on_tournament(t, return_exceptions=True)
        return out

    extra = [x.strip() for x in args.extra.split(",") if x.strip()]
    if mode == "tournament":
        targets = [client.CURRENT_AI_COMPETITION_ID, client.CURRENT_MINIBENCH_ID] + extra
    elif mode == "market_pulse":
        targets = [os.getenv("KAM_MARKET_PULSE", "market-pulse-26q4")]
    elif mode == "metaculus_cup":
        bot.skip_previously_forecasted_questions = False
        targets = [client.CURRENT_METACULUS_CUP_ID]
    else:
        bot.skip_previously_forecasted_questions = False
        targets = ["bot-testing-area"]
    reports = asyncio.run(run_all(targets))
    bot.log_report_summary(reports)
    n_ok = sum(1 for r in reports if not isinstance(r, BaseException))
    LEDGER.flush(f"{mode}-{datetime.now(timezone.utc):%Y%m%dT%H%M}", n_ok)
    spend_alert()
