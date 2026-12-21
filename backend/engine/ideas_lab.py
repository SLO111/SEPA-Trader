"""Ideas lab: replays the idea rules on past dates to measure what each improvement does to the win rate.

On each replay date every history is cut at that day, the Move Detector scan and the ideas are rebuilt from that data
only, and each idea is then followed on the bars that came after it (exactly as the live track record follows them).
Variants:
  baseline        the original rules, no trade management
  management      same ideas; half off at the trim, stop to entry after it
  filters         market regime of the index + minimum stop distance (in ATRs)
  mgmt_filters    filters + management
  all_ai          filters + management + vnicornAI minimum probability (a model trained only on data before the replay)
News can't be replayed: there is no free history of headlines, so its effect shows in the live record (NEWS setup)."""

from __future__ import annotations

from typing import Callable

import pandas as pd

from . import ideas as ig
from .scanner import scan_universe

WINDOW = 600  # bars each stock is cut to on a replay date (levels use 500, structure 300)
VARIANTS = {
    "baseline": "Original rules",
    "management": "+ Trade management",
    "filters": "+ Quality filters",
    "mgmt_filters": "Management + filters",
    "all_ai": "All + vnicornAI minimum",
    "best": "Best ideas only (all rules)",
}
LIFETIME = 10  # sessions a new idea stays in Signals on average: a daily batch gets max_ideas / LIFETIME slots


def _cut(df: pd.DataFrame, day: pd.Timestamp) -> pd.DataFrame:
    return df[df.index <= day].iloc[-WINDOW:]


def _stats(results: list[dict]) -> dict:
    closed = [x for x in results if not x["open"] and x["r"] is not None]
    wins = [x for x in closed if x["r"] > 0]
    out = {"ideas": len(results), "entered": sum(1 for x in results if x["r"] is not None), "closed": len(closed),
           "win_rate": round(100 * len(wins) / len(closed), 1) if closed else None,
           "avg_r": round(sum(x["r"] for x in closed) / len(closed), 2) if closed else None,
           "total_r": round(sum(x["r"] for x in closed), 1) if closed else None,
           "breakeven": sum(1 for x in closed if x["status"] == "BREAKEVEN")}
    by: dict[str, dict] = {}
    for tf in sorted({x["tf"] for x in closed}):
        v = [x for x in closed if x["tf"] == tf]
        by[tf] = {"closed": len(v), "win_rate": round(100 * sum(x["r"] > 0 for x in v) / len(v), 1),
                  "avg_r": round(sum(x["r"] for x in v) / len(v), 2)}
    out["by_setup"] = by
    return out


def replay(histories: dict[str, pd.DataFrame], bench: pd.DataFrame | None, start: pd.Timestamp, end: pd.Timestamp | None = None,
           every: int = 5, rules: dict | None = None, ai_bundle: dict | None = None, industry_of: dict[str, str] | None = None,
           progress: Callable[[str], None] | None = None) -> dict:
    """Replay the idea rules from `start` (to `end`, default the last date) every `every` sessions.
    rules: the filter settings to test (RULES_DEFAULT-like); ai_bundle: a vnicornAI model trained before `start`
    (None = the all_ai variant is the same as mgmt_filters). Returns per variant the counts, win rate and R."""
    rules = {**ig.RULES_DEFAULT, **(rules or {})}
    filt = {**ig.RULES_OFF, "market_filter": rules["market_filter"], "min_stop_atr": rules["min_stop_atr"]}
    ref = bench if bench is not None and len(bench) else max(histories.values(), key=len)
    days = [d for d in ref.index if d >= start and (end is None or d <= end)]
    last = ref.index[-1]
    days = [d for d in days[::every] if d < last]
    res: dict[str, list[dict]] = {k: [] for k in VARIANTS}
    ai_seen = ai_dropped = 0
    trusted = (ai_bundle or {}).get("trusted") or {}
    min_prob = float(rules.get("ai_min_prob") or 0)
    per_day = max(1, int(rules.get("max_ideas") or 0) // LIFETIME) if rules.get("max_ideas") else None
    for n, day in enumerate(days, 1):
        if progress:
            progress(f"Replaying {day.date()} ({n}/{len(days)})")
        cut = {s: _cut(df, day) for s, df in histories.items()}
        cut = {s: df for s, df in cut.items() if len(df) >= 260 and df.index[-1] == day}
        if not cut:
            continue
        b = _cut(bench, day) if bench is not None else None
        hist_fn = lambda s: b if s == "__bench__" else cut[s]  # noqa: E731
        try:
            scan = {r["symbol"]: r for r in scan_universe(hist_fn, list(cut), benchmark="__bench__")}
        except Exception:
            continue
        market = ig.market_ok(b)
        base = ig.generate(cut, scan, max_long=None, max_short=None, industry_of=industry_of)
        filtered = ig.generate(cut, scan, max_long=None, max_short=None, industry_of=industry_of, rules=filt, market=market)

        def follow(idea: ig.Idea, manage: bool) -> dict:
            d = idea.to_dict()
            full = histories[idea.symbol]
            st = ig.update_status(d, full, day, manage=manage)
            return {"tf": idea.timeframe, "side": idea.side, "status": st["status"], "open": st["open"], "r": st["r_multiple"],
                    "day": str(day.date())}

        for i in base:
            res["baseline"].append(follow(i, False))
            res["management"].append(follow(i, True))
        passed: list[tuple[ig.Idea, dict, float | None]] = []
        for i in filtered:
            res["filters"].append(follow(i, False))
            mf = follow(i, True)
            res["mgmt_filters"].append(mf)
            p = _ai_prob(ai_bundle, cut[i.symbol], b, i) if ai_bundle and trusted.get(i.side) else None
            keep = p is None or not min_prob or p >= min_prob
            if p is not None and min_prob:
                ai_seen += 1
                ai_dropped += 0 if keep else 1
            if keep:
                res["all_ai"].append(mf)
                passed.append((i, mf, p))
        # the live "best N" limit: the day's top ideas by rules score, with vnicornAI's chance where it is trusted
        rule_pct = _pct([i.score + i.rr * 5 for i, _, _ in passed])
        ai_vals = [p for _, _, p in passed if p is not None]
        q = []
        for (i, mf, p), rp in zip(passed, rule_pct):
            ap = (sum(v <= p for v in ai_vals) / len(ai_vals)) if p is not None else None
            q.append((rp if ap is None else 0.5 * rp + 0.5 * ap, mf))
        q.sort(key=lambda t: -t[0])
        res["best"] += [mf for _, mf in (q[:per_day] if per_day else q)]
    out = {k: {"label": VARIANTS[k], **_stats(v)} for k, v in res.items()}
    base_n = out["baseline"]["ideas"] or 1
    for k in out:
        out[k]["kept_pct"] = round(100 * out[k]["ideas"] / base_n, 1)
    return {"variants": out, "dates": len(days), "start": str(days[0].date()) if days else None,
            "end": str(days[-1].date()) if days else None, "stocks": len(histories), "every": every,
            "ai": {"model": bool(ai_bundle), "trusted": [s for s, v in trusted.items() if v], "rated": ai_seen,
                   "dropped": ai_dropped, "min_prob": min_prob},
            "per_day": per_day, "rules": rules}


def _pct(vals: list[float]) -> list[float]:
    order = sorted(range(len(vals)), key=lambda k: vals[k])
    out = [0.0] * len(vals)
    for rank, k in enumerate(order, 1):
        out[k] = rank / len(vals)
    return out


def _ai_prob(bundle: dict, df: pd.DataFrame, bench: pd.DataFrame | None, idea: ig.Idea) -> float | None:
    """Same rating as the live gate: vnicornAI's best plan for the setup (the idea's own plan among the candidates)."""
    from . import vnicorn_ai as ai

    try:
        f = ai.features(df, bench).iloc[[-1]]
        a = float(f["_atr"].iloc[-1])
        risk = abs(idea.entry - idea.stop)
        extra = [(risk / a, abs(idea.target - idea.entry) / risk)] if a > 0 and risk > 0 else []
        plan = ai.best_plan(bundle, df, bench, idea.side, extra, f)
    except Exception:
        return None
    return plan["prob"] if plan else None
