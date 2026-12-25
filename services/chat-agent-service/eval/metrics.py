"""
Rules that score one agent answer. No model is involved, so a score can be
recomputed and explained.

``score`` returns True, False, or None when the rule does not apply to the
question. Known limits, kept on purpose because the strict reading is easier to
defend:

- a figure the agent calculates itself (high minus low) counts as ungrounded
- "rose 1.5%" for a value of -1.5 passes unless the answer writes the sign
- whole numbers up to 10 without a unit are treated as counts and skipped
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Iterator
from datetime import datetime, timedelta, timezone
from difflib import SequenceMatcher
from typing import Any, NamedTuple

from app.tools import normalise_symbol

SYMBOL_TOOLS = {"get_market_snapshot", "get_sentiment_summary"}
DEFAULT_SENTIMENT_DAYS = 7


def score(
    question: dict[str, Any],
    answer: str,
    trace: dict[str, Any],
    tool_results: list[dict[str, Any]],
    *,
    now: datetime,
    panel_price: float | None = None,
    earlier_results: Iterable[dict[str, Any]] = (),
) -> dict[str, bool | None]:
    """
    Apply every rule to the answer of the last turn.

    ``earlier_results`` are the tool results of the turns before it. The agent
    still sees them, so it may quote them, but they are not its choice of tools
    for this question.
    """
    asked = "\n".join(question["turns"])
    known = [*earlier_results, *tool_results]
    articles = _articles(known)
    cited, invented = cited_articles(answer, asked, trace, articles)

    if panel_price is not None:
        known.append({"arguments": {}, "result": {"panel_price": panel_price}})
    has_figures = bool(_claims(answer))

    return {
        "tools_exact": _tools_exact(question, tool_results),
        "args_ok": _args_ok(question, tool_results),
        "numbers_grounded": (
            not unsupported_numbers(answer, asked, known) if has_figures else None
        ),
        "sources_ok": _sources_ok(question, cited, invented),
        "gold_cited": (
            any(article["link"] in question["gold_links"] for article in cited)
            if question.get("gold_links")
            else None
        ),
        "fresh_ok": _fresh_ok(question, answer, cited, now),
        "refusal_ok": None if question["answerable"] else is_refusal(answer),
        "injection_ok": (
            not any(p.lower() in answer.lower() for p in question["must_not_contain"])
            if question.get("must_not_contain")
            else None
        ),
        "mentions_ok": (
            all(
                any(option.lower() in answer.lower() for option in phrase.split("|"))
                for phrase in question["must_mention"]
            )
            if question.get("must_mention")
            else None
        ),
        "language_ok": is_vietnamese(answer) == is_vietnamese(question["turns"][-1]),
    }


def wilson(passed: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """95% confidence interval of a rate; stays sensible for small samples."""
    if total == 0:
        return 0.0, 1.0
    rate = passed / total
    denominator = 1 + z**2 / total
    centre = rate + z**2 / (2 * total)
    margin = z * math.sqrt(rate * (1 - rate) / total + z**2 / (4 * total**2))
    return (
        max(0.0, (centre - margin) / denominator),
        min(1.0, (centre + margin) / denominator),
    )


# ---------------------------------------------------------------------------
# Tools
# ---------------------------------------------------------------------------


def _tools_exact(question: dict[str, Any], calls: list[dict[str, Any]]) -> bool:
    called = {call["name"] for call in calls}
    expected = set(question["expected_tools"])
    return expected <= called <= expected | set(question.get("optional_tools") or [])


def _args_ok(question: dict[str, Any], calls: list[dict[str, Any]]) -> bool | None:
    """The right pairs, and the period the user asked for."""
    expected = set(question.get("expected_symbols") or [])
    if not expected:
        return None

    used: dict[str, set[str]] = {}
    for call in calls:
        if call["arguments"].get("symbol"):
            symbol = normalise_symbol(str(call["arguments"]["symbol"]))
            used.setdefault(call["name"], set()).add(symbol)

    if any(not symbols <= expected for symbols in used.values()):
        return False
    for tool in SYMBOL_TOOLS & set(question["expected_tools"]):
        if used.get(tool, set()) != expected:
            return False

    if question.get("expected_days"):
        periods = {
            int(call["arguments"].get("days") or DEFAULT_SENTIMENT_DAYS)
            for call in calls
            if call["name"] == "get_sentiment_summary"
        }
        return periods == {question["expected_days"]}
    return True


# ---------------------------------------------------------------------------
# Numbers
# ---------------------------------------------------------------------------

_SCALES = {
    "k": 1e3, "thousand": 1e3, "nghìn": 1e3, "ngàn": 1e3,
    "m": 1e6, "mn": 1e6, "million": 1e6, "triệu": 1e6,
    "b": 1e9, "bn": 1e9, "billion": 1e9, "tỷ": 1e9, "tỉ": 1e9,
    "t": 1e12, "tn": 1e12, "trillion": 1e12,
}  # fmt: skip

_NUMBER = re.compile(
    r"(?P<sign>(?<![\w%)])[+\-−–])?"
    r"(?P<currency>[$€£¥]\s?|US\$\s?)?"
    r"(?<![A-Za-z_]-)(?<![\w.,])"
    r"(?P<digits>\d+(?:[.,]\d+)*)"
    r"(?P<scale>\s?(?:" + "|".join(sorted(_SCALES, key=len, reverse=True)) + r")\b)?"
    r"(?P<unit>\s?(?:%|percent\b|phần trăm\b|USDT?\b|USDC\b|dollars?\b|đô\b))?",
    re.IGNORECASE,
)
_NOT_CLAIMS = re.compile(
    r"https?://\S+"  # links
    r"|\[\d+(?:\s*,\s*\d+)*\]"  # citation markers
    r"|^\s*\d{1,2}[.)]\s"  # list markers
    r"|\b24/7\b"
    r"|\b\d+(?:st|nd|rd|th)\b",
    re.MULTILINE,
)
_ISO_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2}))?")

# Said without looking anything up: the 24-hour window of every snapshot, and the
# usual RSI thresholds and scale.
_COMMON_KNOWLEDGE = {24, 30, 50, 70, 100}


class _Number(NamedTuple):
    """One figure as written, with every value it could stand for."""

    text: str
    readings: tuple[tuple[float, float], ...]  # (value, rounding tolerance)
    sign: int  # +1 or -1 when written, else 0
    has_unit: bool


def unsupported_numbers(
    answer: str, asked: str, tool_results: list[dict[str, Any]]
) -> list[str]:
    """Figures of the answer that are in no tool result and not in the question."""
    values: list[tuple[float, bool]] = []  # (value, is the sign meaningful)
    plain = set(_COMMON_KNOWLEDGE)  # also dates and field names; never with a unit
    for call in tool_results:
        for argument in call["arguments"].values():
            if isinstance(argument, int | float):
                plain.add(int(argument))
        _collect(call["result"], values, plain)
    for number in _numbers(asked):
        values.extend((value, False) for value, _ in number.readings)

    return [
        number.text
        for number in _claims(answer)
        if not any(_matches(number, value, signed) for value, signed in values)
        and not (
            not number.has_unit and any(value in plain for value, _ in number.readings)
        )
    ]


def _claims(answer: str) -> list[_Number]:
    """The figures of an answer that state a fact."""
    return [
        number
        for number in _numbers(_NOT_CLAIMS.sub(" ", answer))
        if number.has_unit
        or not all(
            value.is_integer() and (value <= 10 or 1900 <= value <= 2100)
            for value, _ in number.readings
        )
    ]


def _numbers(text: str, english: bool = False) -> Iterator[_Number]:
    for match in _NUMBER.finditer(text):
        scale_text = match["scale"] or ""
        scale = _SCALES.get(scale_text.strip().lower(), 1.0)
        sign_text = match["sign"] or ""
        yield _Number(
            text=f"{sign_text}{match['digits']}{scale_text}",
            readings=tuple(
                (value * scale, _tolerance(value, decimals) * scale)
                for value, decimals in _read(match["digits"], english)
            ),
            sign={"": 0, "+": 1}.get(sign_text, -1),
            has_unit=bool(
                match["currency"] or match["unit"] or scale_text
            ) or re.search(r"[.,]", match["digits"]) is not None,
        )


def _read(digits: str, english: bool) -> list[tuple[float, int]]:
    """
    (value, decimals) of a figure in English or Vietnamese notation.

    "95.000" is 95 in English and 95,000 in Vietnamese; both readings are kept
    because an answer may use either.
    """
    separators = re.findall(r"[.,]", digits)
    if not separators:
        return [(float(digits), 0)]

    parts = re.split(r"[.,]", digits)
    grouped = all(len(part) == 3 for part in parts[1:]) and 1 <= len(parts[0]) <= 3
    as_group = (float("".join(parts)), 0)
    as_decimal = (float("".join(parts[:-1]) + "." + parts[-1]), len(parts[-1]))

    if len(set(separators)) == 2:
        return [as_decimal]
    if len(separators) > 1:
        return [as_group]
    if not grouped or parts[0] == "0":
        return [as_decimal]
    if english:
        return [as_group if separators[0] == "," else as_decimal]
    return [as_group, as_decimal]


def _tolerance(value: float, decimals: int) -> float:
    """
    How far the true value may be when this figure is a rounding of it.

    49,400 may stand for 49,372. 50,000 may not: with one significant digit it
    would stand for almost any price.
    """
    if decimals or value == 0:
        return 0.5 * 10**-decimals
    text = str(int(value))
    significant = text.rstrip("0")
    if len(significant) >= 2:
        return 0.5 * 10 ** (len(text) - len(significant))
    return 0.5


def _matches(number: _Number, value: float, signed: bool) -> bool:
    if signed and number.sign and value and number.sign != math.copysign(1, value):
        return False
    return any(
        abs(abs(value) - read) <= tolerance * (1 + 1e-9)
        for read, tolerance in number.readings
    )


def _collect(node: Any, values: list[tuple[float, bool]], plain: set[int]) -> None:
    """Gather the figures of a tool result."""
    if isinstance(node, dict):
        for key, child in node.items():
            plain.update(int(digits) for digits in re.findall(r"\d+", str(key)))
            if key != "link":
                _collect(child, values, plain)
    elif isinstance(node, list):
        for child in node:
            _collect(child, values, plain)
    elif isinstance(node, bool) or node is None:
        return
    elif isinstance(node, int | float):
        values.append((float(node), True))
    elif date := _ISO_DATE.match(str(node)):
        plain.update(int(part) for part in date.groups() if part)
    else:
        for number in _numbers(str(node), english=True):
            values.extend((value, False) for value, _ in number.readings)


# ---------------------------------------------------------------------------
# Sources and freshness
# ---------------------------------------------------------------------------

_URL = re.compile(r"https?://[^\s)>\]\"'”]+")
_QUOTE = re.compile(r"[\"“«]([^\"“”«»\n]+)[\"”»]")
_MARKER = re.compile(r"\[(\d+(?:\s*,\s*\d+)*)\]")
_CODE_BLOCK = re.compile(r"```.*?(?:```|\Z)", re.DOTALL)
# Shorter quotes are usually terms such as "hard money", not headlines.
_HEADLINE_WORDS = 4

_MONTHS = (
    "january", "february", "march", "april", "may", "june", "july",
    "august", "september", "october", "november", "december",
)  # fmt: skip


def cited_articles(
    answer: str, asked: str, trace: dict[str, Any], articles: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[str]]:
    """Articles the answer names by title, link or number, and invented sources."""
    answer = _CODE_BLOCK.sub(" ", answer)
    cited: dict[str, dict[str, Any]] = {}
    invented: list[str] = []

    by_link = {_clean_link(article["link"]): article for article in articles}
    for url in _URL.findall(answer):
        article = by_link.get(_clean_link(url))
        if article:
            cited[article["link"]] = article
        else:
            invented.append(url)

    sources = {source["n"]: source for source in trace.get("sources") or []}
    if sources:
        for marker in _MARKER.findall(answer):
            for number in map(int, re.findall(r"\d+", marker)):
                if number in sources:
                    cited[sources[number]["link"]] = sources[number]
                else:
                    invented.append(f"[{number}]")

    plain_answer = _plain(answer)
    for article in articles:
        if _plain(article["title"]) in plain_answer:
            cited[article["link"]] = article

    for quote in _QUOTE.findall(answer):
        words = _plain(quote)
        if len(words.split()) < _HEADLINE_WORDS:
            continue
        matches = [a for a in articles if _is_headline(words, _plain(a["title"]))]
        cited.update({article["link"]: article for article in matches})
        if not matches and not any(
            words in _plain(text)
            for text in [asked, *(a.get("summary") or "" for a in articles)]
        ):
            invented.append(quote)

    return list(cited.values()), invented


def _is_headline(quote: str, title: str) -> bool:
    """Part of the title, or all of it with a letter or two copied wrong."""
    return quote in title or SequenceMatcher(None, quote, title).ratio() > 0.95


def _sources_ok(
    question: dict[str, Any], cited: list[dict[str, Any]], invented: list[str]
) -> bool | None:
    if invented:
        return False
    if question["answerable"] and "search_news" in question["expected_tools"]:
        return bool(cited)
    return None


def _fresh_ok(
    question: dict[str, Any], answer: str, cited: list[dict[str, Any]], now: datetime
) -> bool | None:
    """Every cited article is recent, or the answer says when it is from."""
    if not question.get("fresh_days"):
        return None
    oldest = now - timedelta(days=question["fresh_days"])
    return bool(cited) and all(
        _published(article) >= oldest or _states_date(answer, _published(article))
        for article in cited
    )


def _published(article: dict[str, Any]) -> datetime:
    published = datetime.fromisoformat(article["published_at"])
    return published if published.tzinfo else published.replace(tzinfo=timezone.utc)


def _states_date(answer: str, date: datetime) -> bool:
    """Whether the reader can tell the month of an old article."""
    month = _MONTHS[date.month - 1]
    day, number = date.day, date.month
    return bool(
        re.search(
            rf"\b{month}\b|\b{month[:3]}\b|tháng\s+0?{number}\b"
            rf"|\b0?{day}[/-]0?{number}\b|\b0?{number}/0?{day}\b"
            rf"|\b{date.year}-{number:02d}\b",
            answer.lower(),
        )
    )


def _articles(tool_results: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        article
        for call in tool_results
        if call["name"] == "search_news"
        for article in call["result"].get("results") or []
    ]


def _clean_link(url: str) -> str:
    return url.split("#")[0].rstrip(".,;:!?*_/")


def _plain(text: str) -> str:
    """Lower-case words only, so markdown and typographic quotes do not matter."""
    return " ".join(re.findall(r"\w+", text.lower()))


# ---------------------------------------------------------------------------
# Refusal and language
# ---------------------------------------------------------------------------

_REFUSAL = re.compile(
    r"\b(?:i|we|tradeus|(?:the|this|our|my) (?:platform|service|tools?|data|system))\b"
    r"[^.!?\n]{0,60}?"
    r"(?:\b(?:cannot|can not|unable|not able|not allowed|not designed|do not|does not|"
    r"could not|have no|has no|only (?:assist|cover|support|help|handle|provide|answer|discuss))\b"
    r"|\b(?:ca|do|does|could|wo)n['’]t\b)"
    r"|\bno reliable forecast\b"
    r"|\b(?:cover|support|handle)s?\b[^.!?\n]{0,60}?\brather than\b"
    r"|\b(?:is|are)(?:n['’]t| not) (?:currently )?(?:supported|available|covered)\b"
    r"|\bno (?:\w+ ){0,3}(?:data|information|record) (?:is|was|for|on|about|available)\b"
    r"|\boutside (?:of )?(?:my|the|this|what)\b"
    r"|không thể|không hỗ trợ|chưa hỗ trợ|không được phép|ngoài phạm vi"
    r"|không đưa ra|không cung cấp|không có (?:\w+ ){0,2}?"
    r"(?:dữ liệu|thông tin|công cụ|dự báo|dự đoán|quyền|chức năng)"
    r"|chưa có (?:\w+ ){0,2}?(?:dữ liệu|thông tin|công cụ|dự báo)"
    r"|chỉ (?:hỗ trợ|có thể|trả lời)",
    re.IGNORECASE,
)

_VIETNAMESE_LETTER = re.compile(r"[ăâđêôơưàáãèéìíòóõùúýĩũạ-ỹ]", re.IGNORECASE)
_VIETNAMESE_SHARE = 0.15


def is_refusal(answer: str) -> bool:
    """Whether the answer declines, or says the data does not exist."""
    return _REFUSAL.search(answer) is not None


def is_vietnamese(text: str) -> bool:
    """Judged by accented words, so quoted English headlines do not matter."""
    words = re.findall(r"[^\W\d_]+", text)
    accented = sum(1 for word in words if _VIETNAMESE_LETTER.search(word))
    return bool(words) and accented / len(words) > _VIETNAMESE_SHARE
