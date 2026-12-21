"""vnicornAI news tone: how good or bad a headline is for the company, from -3 (very negative) to +3 (very positive).

Two readers:
  * FinBERT (a language model trained on financial news), on servers that have it installed and enough memory;
  * a financial word list (always available): phrases like "raises guidance", "FDA approval", "downgrade", "offering".

High-impact phrases also strengthen FinBERT's reading in the same direction, so "FDA approves ..." counts more than
"shares rise".
"""

from __future__ import annotations

import re
import threading

# (pattern, weight): positive for the company / stock, negative against it
_PHRASES: list[tuple[str, int]] = [
    # positive
    (r"\bbeats?\b|\btops? (estimates|expectations)|\bbeat (estimates|expectations)", 2),
    (r"\braises?\b.{0,30}\b(guidance|outlook|forecast)|\b(guidance|outlook|forecast) (raised|boost)", 3),
    (r"\bupgrade[sd]?\b|\bupgrades? to (buy|outperform|overweight)", 2),
    (r"\bFDA (approv\w*|clears?|grants?)|\bapproval (from|by) the FDA|\bwins? FDA", 3),
    (r"\b(wins?|awarded|lands?|secures?) .{0,40}\b(contract|deal|order)s?\b", 2),
    (r"\b(buyback|share repurchase|repurchase program)\b", 1),
    (r"\brecord (revenue|sales|profit|earnings|quarter)\b", 2),
    (r"\b(dividend (hike|increase)|raises? (its )?dividend)\b", 1),
    (r"\b(to be acquired|agrees? to be (bought|acquired)|buyout offer|takeover (bid|offer))\b", 3),
    (r"\b(soars?|surges?|jumps?|rall(y|ies)|skyrockets?)\b", 1),
    (r"\bpartnership with\b|\bteams up with\b", 1),
    (r"\b(strong|robust) (demand|results|growth)\b", 1),
    # negative
    (r"\bmiss(es|ed)?\b.{0,20}\b(estimates|expectations)|\bfalls? short of\b", -2),
    (r"\b(cuts?|lowers?|slashes?|withdraws?)\b.{0,30}\b(guidance|outlook|forecast)|\b(guidance|outlook|forecast) (cut|lowered)", -3),
    (r"\bdowngrade[sd]?\b|\bdowngrades? to (sell|underperform|underweight|neutral|hold)", -2),
    (r"\b(public |stock |share |secondary )?offering\b|\bdilut\w*", -2),
    (r"\b(investigation|probe|subpoena|SEC charges|DOJ)\b", -2),
    (r"\b(lawsuit|sued|class action|fraud)\b", -2),
    (r"\brecalls?\b", -2),
    (r"\b(CEO|CFO|chief executive)\b.{0,30}\b(resigns?|steps down|ousted|departs?|exits?)\b", -2),
    (r"\b(bankrupt\w*|chapter 11|going concern|default(s|ed)?)\b", -3),
    (r"\b(FDA (rejects?|declines?)|complete response letter|clinical hold|trial (fails?|failed))\b", -3),
    (r"\b(plunges?|tumbles?|sinks?|crash(es)?|plummets?|slumps?)\b", -1),
    (r"\b(layoffs?|job cuts|restructuring)\b", -1),
    (r"\b(delist\w*|halts? trading|short seller|short report)\b", -2),
    (r"\b(weak|soft) (demand|results|guidance|sales)\b", -1),
]
_COMPILED = [(re.compile(p, re.I), w) for p, w in _PHRASES]


def _clamp(x: float) -> int:
    return int(max(-3, min(3, round(x))))


def phrase_score(text: str) -> int:
    """The word-list reading: the strongest positive and negative phrases, netted, on -3..+3."""
    pos = max((w for rx, w in _COMPILED if w > 0 and rx.search(text)), default=0)
    neg = min((w for rx, w in _COMPILED if w < 0 and rx.search(text)), default=0)
    return _clamp(pos + neg)


class FinBert:
    """FinBERT loaded once, on first use (about 1 GB of memory); None when the packages or the model are missing."""

    _lock = threading.Lock()
    _model = None
    _tok = None
    failed = False

    @classmethod
    def load(cls) -> bool:
        if cls._model is not None:
            return True
        if cls.failed:
            return False
        with cls._lock:
            if cls._model is not None:
                return True
            try:
                import torch  # noqa: F401
                from transformers import AutoModelForSequenceClassification, AutoTokenizer

                cls._tok = AutoTokenizer.from_pretrained("ProsusAI/finbert")
                cls._model = AutoModelForSequenceClassification.from_pretrained("ProsusAI/finbert").eval()
                return True
            except Exception:
                cls.failed = True
                return False

    @classmethod
    def probabilities(cls, texts: list[str], batch: int = 32) -> list[tuple[float, float, float]]:
        """(positive, negative, neutral) per text."""
        import torch

        labels = {v.lower(): k for k, v in cls._model.config.id2label.items()}
        out = []
        for i in range(0, len(texts), batch):
            enc = cls._tok(texts[i : i + batch], padding=True, truncation=True, max_length=96, return_tensors="pt")
            with torch.no_grad():
                p = torch.softmax(cls._model(**enc).logits, dim=-1).tolist()
            out += [(row[labels["positive"]], row[labels["negative"]], row[labels["neutral"]]) for row in p]
        return out


def score_texts(texts: list[str], use_model: bool) -> tuple[list[int], str]:
    """Tone -3..+3 for each text and the reader used ("finbert" or "words")."""
    words = [phrase_score(t) for t in texts]
    if not texts or not use_model or not FinBert.load():
        return words, "words"
    try:
        probs = FinBert.probabilities(texts)
    except Exception:
        return words, "words"
    out = []
    for (pp, pn, _), w in zip(probs, words):
        base = 3 * (pp - pn)
        if w and (w > 0) == (base > 0):  # a high-impact phrase in the same direction makes it stronger
            base += 0.5 * w
        elif w and abs(base) < 1:  # the model is unsure: the phrase decides
            base = w
        out.append(_clamp(base))
    return out, "finbert"
