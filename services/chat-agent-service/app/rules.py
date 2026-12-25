"""
The answer without a language model.

Tools are picked by keyword and the results are put into fixed sentences. It
serves when Gemini fails or ``AGENT_BACKEND=rules``, and the text says so.
"""

from __future__ import annotations

import asyncio
import unicodedata
from typing import Any

from app.sources import Sources
from app.tools import run_tool
from app.traces import AgentTrace

MARKET_WORDS = (
    # price and direction
    "predict", "forecast", "price", "target", "direction", "signal", "outlook",
    "trend", "move", "going", "volatil", "rsi",
    # trade decisions -- "is now a good time to look at it?" is a market
    # question even though it names none of the words above
    "buy", "sell", "hold", "entry", "invest", "worth", "should i",
    "good time", "right now", "opportunity", "position",
    # Vietnamese
    "giá", "mua", "bán", "tăng", "giảm", "xu hướng", "biến động", "dự đoán", "đầu tư",
)
SENTIMENT_WORDS = (
    "sentiment", "mood", "feel", "bullish", "bearish", "fear", "greed",
    "optimis", "pessimis", "confidence", "hype", "panic",
    "tâm lý", "cảm xúc", "lạc quan", "bi quan", "sợ hãi", "tham lam",
)


def plan_tools(message: str, symbol: str) -> list[dict[str, Any]]:
    """
    Decide which tools a question needs, by keyword.

    ``search_news`` always runs. It is the grounding tool: its whole purpose is
    to anchor answers in real articles instead of recollection, and there is no
    market question where real headlines are unhelpful. The other two are gated
    on the question actually being about the market or mood.
    """
    lowered = unicodedata.normalize("NFC", message).lower()
    planned: list[dict[str, Any]] = []

    if any(word in lowered for word in MARKET_WORDS):
        planned.append({"name": "get_market_snapshot", "args": {"symbol": symbol}})
    if any(word in lowered for word in SENTIMENT_WORDS):
        planned.append({"name": "get_sentiment_summary", "args": {"symbol": symbol}})

    coin = symbol.removesuffix("USDT")
    planned.append({"name": "search_news", "args": {"query": f"{coin} {message}"}})
    return planned


def _error_message(result: dict[str, Any]) -> str:
    """
    Pull a human-readable reason out of a failed tool result.

    Downstream services nest their own JSON inside the error, and dumping that
    raw into a chat reply is unreadable.
    """
    error = result.get("error")
    if isinstance(error, dict):
        return str(error.get("message") or error.get("error") or error)
    return str(error)


def render_rule_based_answer(
    symbol: str, results: dict[str, dict[str, Any]]
) -> str:
    """Compose an answer from tool output, with no model involved."""
    paragraphs: list[str] = []

    snapshot = results.get("get_market_snapshot")
    if snapshot and "error" not in snapshot:
        change = snapshot["change_24h_pct"]
        arrow = "📈" if change > 0 else "📉"
        paragraphs.append(
            f"{arrow} {symbol} closed at ${snapshot['last_close']:,.2f} "
            f"({change:+.2f}% over 24 hours, range "
            f"${snapshot['low_24h']:,.2f} to ${snapshot['high_24h']:,.2f}). "
            f"RSI(14) is {snapshot['rsi_14']:.1f}. "
            f"Hourly candles up to {snapshot['as_of']}."
        )
    elif snapshot:
        paragraphs.append(
            f"⚠️ No market data available for {symbol} right now — "
            f"{_error_message(snapshot)}."
        )

    sentiment = results.get("get_sentiment_summary")
    if sentiment and "error" not in sentiment:
        if sentiment.get("sample_count"):
            paragraphs.append(
                f"News sentiment over the last {sentiment.get('period_days')} days is "
                f"{sentiment.get('sentiment_bucket')} "
                f"({sentiment.get('average_sentiment'):.3f} across "
                f"{sentiment.get('sample_count')} articles)."
            )
        else:
            paragraphs.append(
                f"No sentiment data has been collected for {symbol} recently."
            )
    elif sentiment:
        paragraphs.append(
            f"⚠️ Sentiment unavailable — {_error_message(sentiment)}."
        )

    news = results.get("search_news")
    if news and news.get("articles"):
        headlines = "\n".join(
            f"• {item['title']} ({item['published_at'][:10]}) [{item['n']}]"
            for item in news["articles"][:3]
        )
        paragraphs.append(f"💡 Related news:\n{headlines}")
    elif news and news.get("error"):
        paragraphs.append(f"⚠️ News search unavailable — {_error_message(news)}.")

    paragraphs.append(
        "Put together without an LLM, because no language model is available "
        "right now. The figures are real, the wording is a template. "
        "Not financial advice."
    )

    return "\n\n".join(paragraphs)


async def answer_by_rules(
    message: str, symbol: str, trace: AgentTrace, sources: Sources
) -> str:
    """Pick the tools, run them and render what they returned."""
    planned = plan_tools(message, symbol)
    results = await asyncio.gather(
        *(run_tool(call["name"], call["args"], trace) for call in planned)
    )
    trace.rounds += 1
    by_tool = {call["name"]: result for call, result in zip(planned, results, strict=True)}
    by_tool["search_news"] = sources.number(by_tool["search_news"])
    return render_rule_based_answer(symbol, by_tool)
