"""
Checks on what the model wrote. No model is involved, so a finding can be explained.

An answer for which nothing was looked up is checked before the user sees it, see
``app/graph.py``. Any other answer has been read by the time it is complete, so the
user is only told what is not in the data. Known limits, kept because the strict
reading is easier to defend:

- a figure the agent calculates itself (high minus low) counts as unsupported
- "rose 1.5%" for a value of -1.5 passes unless the answer writes the sign
- whole numbers up to 10 without a unit are treated as counts and skipped
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, NamedTuple

from app.sources import cited_numbers


@dataclass(frozen=True)
class Grounding:
    """What an answer says that the data does not."""

    unsupported_numbers: list[str]
    invalid_citations: list[int]

    @property
    def problems(self) -> list[str]:
        """Every finding, as it is written in the answer."""
        return [*self.unsupported_numbers, *(f"[{n}]" for n in self.invalid_citations)]

    def notice(self) -> str | None:
        """The warning for the user; None when there is nothing to warn about."""
        warnings = []
        if self.unsupported_numbers:
            figures = ", ".join(self.unsupported_numbers)
            warnings.append(f"Not found in the data, please check: {figures}.")
        if self.invalid_citations:
            markers = ", ".join(f"[{number}]" for number in self.invalid_citations)
            warnings.append(f"There is no source {markers}.")
        return " ".join(warnings) or None


def check_answer(
    answer: str, asked: str, tool_results: list[dict[str, Any]], sources: set[int]
) -> Grounding:
    """Compare an answer with the tool results and source numbers the model was given."""
    return Grounding(
        unsupported_numbers=list(
            dict.fromkeys(unsupported_numbers(answer, asked, tool_results))
        ),
        invalid_citations=[n for n in cited_numbers(answer) if n not in sources],
    )


# ---------------------------------------------------------------------------
# Figures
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
# About the search itself: article 5 must not excuse "rose 5%", and the query is the
# model's own text.
_NOT_DATA = {"n", "count", "query", "relevance", "candles", "link", "note"}
_ISO_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2}))?")

# Said without looking anything up: the 24-hour window of every snapshot, the usual
# RSI thresholds and scale, and the usual periods of RSI, MACD and Bollinger Bands.
_COMMON_KNOWLEDGE = {24, 30, 50, 70, 100, 12, 14, 20, 26}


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


def states_figures(answer: str) -> bool:
    """Whether there is anything to compare."""
    return bool(_claims(answer))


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
    if decimals or value == 0 or math.isinf(value):  # more than 308 digits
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
            if key not in _NOT_DATA:
                plain.update(int(digits) for digits in re.findall(r"\d+", str(key)))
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
