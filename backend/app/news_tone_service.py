"""vnicornAI news tone in the app: reads new company headlines as they arrive and answers "what is the latest strong
news for this stock?" for the trade ideas."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from engine import news_tone

from .models import NewsTone

log = logging.getLogger("sepa.newstone")
ET = ZoneInfo("America/New_York")
reader_used: str | None = None  # shown in /api/health


def expected_reader() -> str:
    """The reader the next news pass will use: FinBERT only when this server is big enough and the image has it."""
    import importlib.util

    return "finbert" if use_model() and importlib.util.find_spec("transformers") is not None else "words"


def use_model() -> bool:
    from . import memory
    from .config import settings

    mode = (settings.news_tone or "auto").lower()
    if mode == "words":
        return False
    if mode == "finbert":
        return True
    return memory.limit_mb() >= 3000  # auto: FinBERT needs about 1 GB


def tone_items(db: Session, items: list[dict]) -> int:
    """Score the company headlines among new feed items (dicts from engine.news.to_feed_items); stores each tone and
    colours the item (bull / bear) when the news is strong. Returns how many were scored."""
    global reader_used
    todo = [it for it in items if it.get("kind") == "news" and it.get("symbol")]
    if not todo:
        return 0
    have = set(db.scalars(select(NewsTone.key).where(NewsTone.key.in_([it["key"] for it in todo]))).all())
    todo = [it for it in todo if it["key"] not in have]
    if not todo:
        return 0
    texts = [f"{it['title']}. {(it.get('body') or '')[:300]}" for it in todo]
    scores, reader = news_tone.score_texts(texts, use_model())
    reader_used = reader
    for it, sc in zip(todo, scores):
        if abs(sc) >= 2:
            it["severity"] = "bull" if sc > 0 else "bear"
        db.add(NewsTone(key=it["key"], symbol=it["symbol"].upper(), score=int(sc), title=it["title"][:300], reader=reader))
    db.commit()
    return len(todo)


def _news_day(t: datetime) -> str:
    """The session the news can first move: the same day before the 16:00 New York close, else the next weekday."""
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    local = t.astimezone(ET)
    d = local.date()
    if local.hour >= 16:
        d += timedelta(days=1)
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d.isoformat()


def symbol_tones(db: Session, symbols: list[str] | None = None, days: int = 3) -> dict[str, dict]:
    """Per symbol, the strongest news tone of the last `days` days (newest wins a tie): {score, title, date}."""
    cut = datetime.now(timezone.utc) - timedelta(days=days)
    q = select(NewsTone).where(NewsTone.created_at >= cut)
    if symbols is not None:
        q = q.where(NewsTone.symbol.in_([s.upper() for s in symbols]))
    out: dict[str, dict] = {}
    for r in db.scalars(q.order_by(NewsTone.created_at.desc())).all():
        cur = out.get(r.symbol)
        if cur is None or abs(r.score) > abs(cur["score"]):
            out[r.symbol] = {"score": r.score, "title": r.title, "date": _news_day(r.created_at)}
    return out
