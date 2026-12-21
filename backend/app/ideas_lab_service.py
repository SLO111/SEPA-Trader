"""Admin "Ideas lab": runs engine.ideas_lab.replay in the background on this server's real prices and keeps the result
(AppSetting `ideas_lab`), so the admin can see what each rule does to the win rate before switching it on or off."""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone

import pandas as pd

log = logging.getLogger("sepa.lab")
KEY = "ideas_lab"
MAX_STOCKS = 500  # the most liquid US stocks (a replay over the whole universe would take hours)
REPLAY_YEARS = 2
_lock = threading.Lock()
_alive = threading.Event()
_state: dict = {}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _save() -> None:
    try:
        from . import app_settings
        from .db import SessionLocal

        with SessionLocal() as db:
            app_settings.put(db, KEY, dict(_state))
    except Exception:
        pass


def _stage(text: str) -> None:
    with _lock:
        _state.update(stage=text, stage_at=_now())
    _save()


def status() -> dict:
    if _alive.is_set():
        with _lock:
            return {**_state, "interrupted": False}
    try:
        from . import app_settings
        from .db import SessionLocal

        with SessionLocal() as db:
            saved = app_settings.get(db, KEY)
    except Exception:
        saved = None
    if not saved:
        return {"running": False, "interrupted": False}
    return {**saved, "running": False, "interrupted": bool(saved.get("running"))}


def running() -> bool:
    return _alive.is_set()


def start(rules: dict) -> bool:
    """Start a replay with `rules` (the admin's current switches). False if one already runs."""
    if _alive.is_set():
        return False
    with _lock:
        _state.clear()
        _state.update(running=True, started_at=_now(), stage="Starting", stage_at=_now(), finished_at=None, result=None,
                      error=None)
        _alive.set()
    _save()
    threading.Thread(target=_job, args=(dict(rules),), name="ideas-lab", daemon=True).start()
    return True


def _data() -> tuple[dict[str, pd.DataFrame], pd.DataFrame | None, int]:
    """The most liquid US stocks: years of prices downloaded when the server is big enough, else the stored ~3 years."""
    from . import market_data, vnicorn_service
    from .ideas_service import _histories

    stored = vnicorn_service._liquid({s: df for s, df in _histories("US").items() if len(df)}, MAX_STOCKS)
    try:
        bench = market_data.stored_history("SPY")
    except Exception:
        bench = None
    years = vnicorn_service._use_long_history()
    if years:
        years = max(years, REPLAY_YEARS + 3)
        _stage(f"Downloading {years} years of prices for {len(stored)} stocks")
        long = vnicorn_service._long_histories([*stored, "SPY"], years)
        lb = long.pop("SPY", None)
        if lb is not None and len(lb):
            bench = lb
            stored = {s: (long[s] if s in long and len(long[s]) > len(df) else df) for s, df in stored.items()}
        else:
            years = 0
    return stored, bench, years or 3


def _job(rules: dict) -> None:
    import gc

    from engine import ideas_lab
    from engine import vnicorn_ai as ai

    try:
        hist, bench, years = _data()
        if not hist:
            raise RuntimeError("no stored prices yet")
        ref = bench if bench is not None and len(bench) else max(hist.values(), key=len)
        end = ref.index[-1]
        # replay the last REPLAY_YEARS, or what the history allows after a year of warm-up
        start = max(end - pd.DateOffset(years=REPLAY_YEARS), ref.index[min(len(ref) - 1, 300)])
        bundle = None
        if rules.get("ai_min_prob"):
            before = {s: df[df.index < start] for s, df in hist.items()}
            before = {s: df for s, df in before.items() if len(df) >= 320}
            if len(before) >= 30:
                _stage(f"Training a lab vnicornAI on {len(before)} stocks before {start.date()} (no peeking)")
                from . import vnicorn_service

                samples, _free = vnicorn_service.training_budget(0)
                try:
                    bundle = ai.train(before, bench[bench.index < start] if bench is not None else None,
                                      budget=min(samples or 20_000, 60_000))
                except Exception:
                    log.exception("Lab model training failed")
                    bundle = None
            del before
            gc.collect()
        from .ideas_service import industry_map

        result = ideas_lab.replay(hist, bench, start, every=5, rules=rules, ai_bundle=bundle,
                                  industry_of=industry_map(list(hist)), progress=_stage)
        result["years_of_data"] = years
        with _lock:
            _state.update(running=False, finished_at=_now(), stage="Done", result=result)
            _alive.clear()
        _save()
    except Exception as e:
        log.exception("Ideas lab failed")
        with _lock:
            _state.update(running=False, finished_at=_now(), stage="Failed", error=f"{type(e).__name__}: {str(e)[:150]}")
            _alive.clear()
        _save()
