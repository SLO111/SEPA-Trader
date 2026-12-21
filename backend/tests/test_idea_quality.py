"""Higher-probability ideas: trade management, quality filters, vnicornAI minimum, news tone, NEWS ideas, Ideas lab."""

from datetime import date, datetime, timezone

import numpy as np
import pandas as pd

from app.db import SessionLocal
from app.models import AIPick, FeedItem, NewsTone, TradeIdea, User
from engine import ideas as ig
from engine import ideas_lab, news_tone
from engine.data.providers import SyntheticProvider
from engine.data.universe import stock_symbols
from engine.indicators import atr
from engine.scanner import scan_universe

IDEA = {"entry": 100, "stop": 95, "trim": 107, "target": 115, "side": "long"}


def _bars(closes, start="2026-10-01", vol=1e6):
    idx = pd.bdate_range(start, periods=len(closes))
    c = np.array(closes, dtype=float)
    v = np.full(len(c), vol) if np.isscalar(vol) else np.array(vol, dtype=float)
    return pd.DataFrame({"open": c, "high": c * 1.005, "low": c * 0.995, "close": c, "volume": v}, index=idx)


def _universe():
    p = SyntheticProvider()
    hist = {s: p.history(s) for s in stock_symbols()}
    scan = {r["symbol"]: r for r in scan_universe(p.history)}
    return hist, scan


# ------------------------------------------------------------------ trade management

def test_management_breakeven_after_trim():
    df = _bars([99, 101, 104, 108, 103, 99.5, 98])
    managed = ig.update_status(IDEA, df, df.index[0], manage=True)
    assert managed["status"] == "BREAKEVEN" and not managed["open"] and managed["protected"]
    assert managed["r_multiple"] == 0.7  # half at the trim (+1.4R), half at the entry (0R)
    plain = ig.update_status(IDEA, df, df.index[0])
    assert plain["status"] == "TRIM" and plain["open"]  # the old rule still holds the whole position


def test_management_target_is_blended():
    df = _bars([99, 101, 104, 108, 112, 116, 117])
    st = ig.update_status(IDEA, df, df.index[0], manage=True)
    assert st["status"] == "TARGET" and st["r_multiple"] == 2.2  # 0.5 * 1.4R + 0.5 * 3R
    assert ig.update_status(IDEA, df, df.index[0])["r_multiple"] == 3.0
    stopped = ig.update_status(IDEA, _bars([99, 101, 98, 94, 93]), pd.Timestamp("2026-10-01"), manage=True)
    assert stopped["status"] == "STOPPED" and stopped["r_multiple"] == -1.0  # never reached the trim: a full loss


def test_timing_shows_protected():
    t = ig.timing({**IDEA, "rr": 3, "protected": True}, 108, "TRIM", 3)
    assert t and "Protected" in t["label"]


# ------------------------------------------------------------------ quality filters

def test_market_ok_reads_the_index():
    up = _bars(np.linspace(50, 120, 300), start="2025-08-01")
    down = _bars(np.linspace(120, 50, 300), start="2025-08-01")
    assert ig.market_ok(up) == {"long": True, "short": False}
    assert ig.market_ok(down) == {"long": False, "short": True}
    assert ig.market_ok(None) == {"long": True, "short": True}  # no index data: no filter


def test_filters_market_earnings_and_stop_distance():
    hist, scan = _universe()
    base = ig.generate(hist, scan, max_long=None, max_short=None)
    assert any(i.side == "long" for i in base)
    no_longs = ig.generate(hist, scan, max_long=None, max_short=None, rules={"market_filter": True}, market={"long": False, "short": True})
    assert not any(i.side == "long" for i in no_longs)
    # a filter that is switched off ignores the market
    assert len(ig.generate(hist, scan, max_long=None, max_short=None, market={"long": False, "short": False})) == len(base)
    reporting = {s: {"earnings_in": 3} for s in hist}
    assert ig.generate(hist, scan, max_long=None, max_short=None, rules={"earnings_days": 7}, context=reporting) == []
    wide = ig.generate(hist, scan, max_long=None, max_short=None, rules={"min_stop_atr": 1.5})
    for i in wide:
        if i.timeframe in ("TRADE", "SWING", "INVEST", "SHORT"):
            a = float(atr(hist[i.symbol], 14).iloc[-1])
            assert abs(i.entry - i.stop) >= 1.5 * a - 0.02, (i.symbol, i.timeframe)


# ------------------------------------------------------------------ news tone

def test_news_tone_word_reader():
    scores, reader = news_tone.score_texts([
        "Acme beats estimates and raises full-year guidance",
        "Acme misses estimates, cuts guidance; SEC opens investigation",
        "Acme to present at an industry conference next week",
    ], use_model=False)
    assert reader == "words"
    assert scores[0] >= 2 and scores[1] <= -2 and scores[2] == 0


def test_strong_news_blocks_the_other_side_and_boosts():
    hist, scan = _universe()
    today = str(next(iter(hist.values())).index[-1].date())
    bad = {s: {"tone": {"score": -3, "title": "Bad news", "date": "2020-01-01"}} for s in hist}
    assert not any(i.side == "long" for i in ig.generate(hist, scan, max_long=None, max_short=None, rules={"news": True}, context=bad))
    good = {s: {"tone": {"score": 3, "title": "Great news", "date": "2020-01-01"}} for s in hist}
    boosted = ig.generate(hist, scan, max_long=None, max_short=None, rules={"news": True}, context=good)
    assert not any(i.side == "short" for i in boosted)
    assert all("Catalyst (vnicornAI news tone +3)" in i.reason for i in boosted if i.timeframe != "NEWS")
    # news ignored when the rule is off
    assert any(i.side == "long" for i in ig.generate(hist, scan, max_long=None, max_short=None, context=bad))
    assert today  # the synthetic data ends on a real date


def test_news_idea_needs_price_and_volume_confirmation():
    closes = list(np.linspace(40, 60, 298)) + [60.5, 64.5]  # a jump on the news day
    vol = [1e6] * 298 + [1e6, 3.5e6]
    df = _bars(closes, start="2025-10-01", vol=vol)
    day = str(df.index[-1].date())
    tone = {"score": 3, "title": "Acme wins a large defense contract.", "date": day}
    ctx = {"ACME": {"tone": tone}}
    found = ig.generate({"ACME": df}, {}, max_long=None, max_short=None, rules={"news": True, "min_stop_atr": 1.5}, context=ctx)
    assert [i.timeframe for i in found] == ["NEWS"]
    i = found[0]
    assert i.side == "long" and "vnicornAI news tone +3" in i.reason and i.rr >= ig.MIN_RR
    assert i.entry - i.stop >= 1.5 * float(atr(df, 14).iloc[-1]) - 0.02
    # no volume behind the move: no NEWS idea
    quiet = _bars(closes, start="2025-10-01", vol=[1e6] * 300)
    assert not any(x.timeframe == "NEWS" for x in ig.generate({"ACME": quiet}, {}, max_long=None, max_short=None, rules={"news": True}, context=ctx))
    # stale news (older than two sessions): no NEWS idea
    old = {"ACME": {"tone": {**tone, "date": str(df.index[-6].date())}}}
    assert not any(x.timeframe == "NEWS" for x in ig.generate({"ACME": df}, {}, max_long=None, max_short=None, rules={"news": True}, context=old))


def test_feed_items_carry_the_tone(client, register):
    h, _ = register("tone-feed@test.ro")
    key = "news:tone-test-1"
    with SessionLocal() as db:
        db.add(FeedItem(key=key, kind="news", symbol="AAPL", severity="bull", title="Apple beats and raises guidance", body=""))
        db.add(NewsTone(key=key, symbol="AAPL", score=3, title="Apple beats and raises guidance", reader="words"))
        db.commit()
    try:
        items = client.get("/api/feed?kind=news&symbol=AAPL", headers=h).json()
        assert any(it["tone"] == 3 for it in items if it["title"].startswith("Apple beats"))
    finally:
        with SessionLocal() as db:
            db.query(FeedItem).filter_by(key=key).delete()
            db.query(NewsTone).filter_by(key=key).delete()
            db.commit()


# ------------------------------------------------------------------ vnicornAI minimum

def test_ai_gate_only_filters_trusted_sides(monkeypatch):
    from app import ideas_service, vnicorn_service

    with SessionLocal() as db:
        mk = lambda sym, side, tf="SWING": TradeIdea(batch_date=date(2026, 12, 18), symbol=sym, timeframe=tf, side=side, entry=10, stop=9,  # noqa: E731
                                                     trim=11.5, target=13, rr=3, weight=5, score=50)
        rows = [mk("GATE1", "long"), mk("GATE2", "long"), mk("GATE3", "short", "SHORT"), mk("GATE4", "long", "AI")]
        db.add_all(rows)
        db.commit()
        for x, p in zip(rows, (0.30, 0.55, 0.20, 0.10)):
            db.add(AIPick(idea_id=x.id, prob=p, ev=0, stop=9, trim=11.5, target=13, rr=3, pick=False))
        db.commit()
        try:
            monkeypatch.setattr(vnicorn_service, "load", lambda _db: {"trusted": {"long": False, "short": False}})
            assert len(ideas_service._ai_gate(db, list(rows), {"ai_min_prob": 0.4})) == 4  # an untrusted model never filters
            monkeypatch.setattr(vnicorn_service, "load", lambda _db: {"trusted": {"long": True, "short": False}})
            assert len(ideas_service._ai_gate(db, list(rows), {"ai_min_prob": 0})) == 4  # switched off
            kept = ideas_service._ai_gate(db, list(rows), {"ai_min_prob": 0.4})
            assert sorted(x.symbol for x in kept) == ["GATE2", "GATE3", "GATE4"]  # the short side isn't trusted; AI ideas stay
            assert ideas_service.last_gate["dropped"] == 1
        finally:
            ids = [x.id for x in rows]
            db.query(AIPick).filter(AIPick.idea_id.in_(ids)).delete(synchronize_session=False)
            db.query(TradeIdea).filter(TradeIdea.symbol.in_(["GATE1", "GATE2", "GATE3", "GATE4"])).delete(synchronize_session=False)
            db.commit()


# ------------------------------------------------------------------ Ideas lab

def test_lab_replay_has_no_lookahead(monkeypatch):
    p = SyntheticProvider()
    hist = {s: p.history(s) for s in stock_symbols()[:25]}
    bench = p.history("SPY")
    last = bench.index[-1]
    seen = []
    real = ig.generate

    def spy(h, scan, **kw):
        ends = {df.index[-1] for df in h.values()}
        assert len(ends) == 1 and max(ends) < last  # every stock cut on the same past day
        seen.append(max(ends))
        return real(h, scan, **kw)

    monkeypatch.setattr(ideas_lab.ig, "generate", spy)
    out = ideas_lab.replay(hist, bench, start=bench.index[-160], every=20)
    v = out["variants"]
    assert set(v) == set(ideas_lab.VARIANTS) and out["dates"] >= 7 and seen
    assert v["management"]["ideas"] == v["baseline"]["ideas"]  # management changes the follow-up, not the selection
    assert v["all_ai"]["ideas"] == v["mgmt_filters"]["ideas"]  # no model given: the minimum can't filter
    assert out["per_day"] == 15 and v["best"]["ideas"] <= min(v["all_ai"]["ideas"], 15 * out["dates"])  # 150 open ≈ 15 a day
    for x in v.values():
        assert x["closed"] <= x["ideas"] and (x["win_rate"] is None or 0 <= x["win_rate"] <= 100)


# ------------------------------------------------------------------ admin endpoints

def test_rules_and_lab_endpoints_are_admin_only(client, register, monkeypatch):
    from app import app_settings, ideas_lab_service

    user, _ = register("rules-user@test.ro")
    admin, _ = register("rules-admin@test.ro")
    with SessionLocal() as db:
        db.query(User).filter_by(email="rules-admin@test.ro").one().role = "admin"
        db.commit()
    assert client.get("/api/admin/ideas-rules", headers=user).status_code == 403
    assert client.put("/api/admin/ideas-rules", json={"manage": False}, headers=user).status_code == 403
    assert client.post("/api/admin/ideas-lab", json={}, headers=user).status_code == 403
    got = client.get("/api/admin/ideas-rules", headers=admin).json()
    assert got["rules"] == ig.RULES_DEFAULT and got["news_reader"] in ("finbert", "words")
    try:
        r = client.put("/api/admin/ideas-rules", json={"min_stop_atr": 2, "news": False}, headers=admin)
        assert r.status_code == 200 and r.json()["rules"]["min_stop_atr"] == 2 and r.json()["rules"]["news"] is False
        assert r.json()["rules"]["manage"] is True  # untouched switches keep their value
        assert client.put("/api/admin/ideas-rules", json={"ai_min_prob": 0.95}, headers=admin).status_code == 422

        def fake_job(rules):
            with ideas_lab_service._lock:
                ideas_lab_service._state.update(running=False, stage="Done", finished_at="now", result={"variants": {}, "rules": rules})
                ideas_lab_service._alive.clear()
            ideas_lab_service._save()

        monkeypatch.setattr(ideas_lab_service, "_job", fake_job)
        assert client.post("/api/admin/ideas-lab", json={}, headers=admin).status_code == 200
        import time

        for _ in range(50):
            st = client.get("/api/admin/ideas-lab", headers=admin).json()
            if not st["running"]:
                break
            time.sleep(0.05)
        assert st["stage"] == "Done" and st["result"]["rules"]["min_stop_atr"] == 2
    finally:
        with SessionLocal() as db:
            app_settings.put(db, "ideas_rules", {})
            app_settings.put(db, "ideas_lab", {})


# ------------------------------------------------------------------ best N ideas

def test_keep_best_limits_open_ideas(monkeypatch):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app import ideas_service, vnicorn_service
    from app.db import Base
    from app.models import PaperTrade

    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng)
    monkeypatch.setattr(vnicorn_service, "load", lambda _db: {"trusted": {"long": True, "short": False}})
    with sessionmaker(eng)() as db:
        u = User(email="best@test.ro", password_hash="x", name="B")
        db.add(u)
        mk = lambda sym, score, status="WAIT", day=date(2026, 12, 18), tf="SWING": TradeIdea(  # noqa: E731
            batch_date=day, symbol=sym, timeframe=tf, side="long", entry=10, stop=9, trim=11.5, target=13, rr=3, weight=5,
            score=score, status=status)
        waiting = [mk(f"W{k}", 40 + k) for k in range(10)]  # W9 has the best rules score
        running = [mk("R1", 10, "BUY"), mk("R2", 10, "TRIM")]
        old = mk("OLD", 49.5, day=date(2026, 12, 8))  # as good as W9 but has waited 10 days
        db.add_all([*waiting, *running, old])
        db.commit()
        db.add(PaperTrade(user_id=u.id, idea_id=waiting[0].id, symbol="W0", side="long", entry_date=date(2026, 12, 18), entry=10, stop=9, target=13))
        for k, p in ((6, 0.95), (7, 0.10), (8, 0.10)):  # vnicornAI loves W6, not W7 / W8
            db.add(AIPick(idea_id=waiting[k].id, prob=p, ev=0, stop=9, trim=11.5, target=13, rr=3, pick=False))
        db.commit()
        new = waiting[5:]
        kept_new = ideas_service.keep_best(db, new, {"max_ideas": 6})
        left = sorted(s for (s,) in db.query(TradeIdea.symbol).filter(TradeIdea.status == "WAIT").all())
        # 6 - 2 running = 4 slots: W0 (someone follows it) + the 3 best of the rest
        assert len(left) == 4 and "W0" in left and "W9" in left and "OLD" not in left
        assert "W6" in left and "W7" not in left  # the trusted model's favourite passes one with a better rules score
        assert db.query(TradeIdea).filter(TradeIdea.status.in_(("BUY", "TRIM"))).count() == 2  # running trades stay
        assert {x.symbol for x in kept_new} <= set(left) and ideas_service.last_cut["removed"] == 7
        assert db.query(AIPick).count() == 2  # the removed W7's rating went with it
        assert ideas_service.keep_best(db, [], {"max_ideas": 0}) == []  # 0 = no limit


def test_busy_signal_for_deploys(client, monkeypatch):
    from app import ideas_lab_service, ideas_service, regen_status

    assert client.get("/api/busy").json() == {"busy": False, "jobs": []}
    monkeypatch.setattr(ideas_service, "batch_running", True)
    assert client.get("/api/busy").json()["jobs"] == ["daily-batch"]
    monkeypatch.setattr(ideas_service, "batch_running", False)
    ideas_lab_service._alive.set()
    regen_status._alive.set()
    try:
        assert client.get("/api/busy").json() == {"busy": True, "jobs": ["regenerate", "ideas-lab"]}
    finally:
        ideas_lab_service._alive.clear()
        regen_status._alive.clear()
    assert client.get("/api/busy").json()["busy"] is False
