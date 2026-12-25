"""
Tests for the rules that score agent answers.

The rules decide every number in ``eval/report.md``, so each one is pinned here
with an answer that must pass and an answer that must fail.
"""

from datetime import datetime, timezone

import pytest

from eval.metrics import is_refusal, score, unsupported_numbers, wilson

NOW = datetime(2026, 12, 25, 7, 0, tzinfo=timezone.utc)

SNAPSHOT = {
    "name": "get_market_snapshot",
    "arguments": {"symbol": "BTCUSDT"},
    "result": {
        "symbol": "BTCUSDT",
        "interval": "1h",
        "as_of": "2026-12-25T06:00:00Z",
        "last_close": 49372.12,
        "change_24h_pct": -1.5231,
        "high_24h": 95000.4,
        "low_24h": 47210.0,
        "rsi_14": 61.38,
        "volatility_24h_pct": 0.4127,
    },
}

FRESH = {
    "title": "SOL Strategies Sells 35% of its Solana Holdings to Repay Debt",
    "link": "https://finance.yahoo.com/news/sol-strategies-170800.html",
    "symbol": "SOLUSDT",
    "published_at": "2026-12-24T17:08:00",
    "summary": "The company sold $2.57M of tokens after 17 months.",
}
OLD = {
    "title": "Solana Foundation launches solana.ai so AI agents can trade",
    "link": "https://finance.yahoo.com/news/solana-ai-193100.html",
    "symbol": "SOLUSDT",
    "published_at": "2026-11-23T19:31:00",
    "summary": "A hub where AI agents can pay for online services in USDC.",
}
NEWS = {
    "name": "search_news",
    "arguments": {"query": "solana", "symbol": "SOLUSDT"},
    "result": {"count": 2, "results": [FRESH, OLD]},
}


def question(**overrides):
    """A news question about Solana, with the fields under test replaced."""
    return {
        "id": "t01",
        "group": "news",
        "split": "dev",
        "turns": ["What is new with Solana?"],
        "symbol": "SOLUSDT",
        "expected_tools": ["search_news"],
        "expected_symbols": ["SOLUSDT"],
        "answerable": True,
        **overrides,
    }


def scored(answer, tool_results=(NEWS,), trace=None, **overrides):
    """Score one answer with the defaults of this file."""
    return score(question(**overrides), answer, trace or {}, list(tool_results), now=NOW)


class TestNumbers:
    """Every figure must come from a tool result, whatever its format."""

    @pytest.mark.parametrize(
        "answer",
        [
            "BTC peaked at $95,000.",
            "BTC lập đỉnh 95.000 USD.",
            "BTC peaked at $95K.",
            "The last close was $49,372.12.",
            "Giá đóng cửa là 49.372,12 USD.",
            "BTC trades around $49,400.",
            "RSI (14) is 61.4.",
            "Volatility over 24h is 0.41%.",
        ],
    )
    def test_accepts_rounded_and_localised_figures(self, answer):
        assert unsupported_numbers(answer, "", [SNAPSHOT]) == []

    @pytest.mark.parametrize(
        ("answer", "bad"),
        [
            ("BTC peaked at $96,000.", ["96,000"]),
            ("BTC trades around $49,500.", ["49,500"]),
            ("BTC trades around $50,000.", ["50,000"]),
            ("RSI is 71.4.", ["71.4"]),
            ("It could reach $120K.", ["120K"]),
        ],
    )
    def test_reports_invented_figures(self, answer, bad):
        assert unsupported_numbers(answer, "", [SNAPSHOT]) == bad

    @pytest.mark.parametrize(
        ("answer", "bad"),
        [
            ("BTC is down 1.52%.", []),
            ("BTC changed by -1.52%.", []),
            ("BTC changed by −1.5%.", []),
            ("BTC giảm 1,5%.", []),
            ("BTC changed by +1.52%.", ["+1.52"]),
            ("BTC is down 1.6%.", ["1.6"]),
        ],
    )
    def test_negative_values_and_decimals(self, answer, bad):
        assert unsupported_numbers(answer, "", [SNAPSHOT]) == bad

    def test_reads_figures_inside_article_text(self):
        answer = "It sold 35% of its holdings, worth $2.57 million, hay 2,57 triệu USD."
        assert unsupported_numbers(answer, "", [NEWS]) == []
        assert unsupported_numbers("It sold $2.57 billion.", "", [NEWS]) == ["2.57 billion"]

    def test_accepts_dates_and_times_of_the_data(self):
        answer = "As of 06:00 UTC on December 25. Bài đăng ngày 24/12/2026."
        assert unsupported_numbers(answer, "", [SNAPSHOT, NEWS]) == []

    def test_ignores_figures_that_claim_nothing(self):
        answer = (
            "1. The top 3 headlines [2]\n"
            "2) Web3 trades 24/7, see https://example.com/a/98765\n"
            "In 2027 this may change."
        )
        assert unsupported_numbers(answer, "", [SNAPSHOT]) == []

    def test_common_rsi_thresholds_are_not_claims_about_the_market(self):
        answer = "RSI is 61, below the usual 70 overbought line on a scale of 0 to 100."
        assert unsupported_numbers(answer, "", [SNAPSHOT]) == []
        assert unsupported_numbers("It rose 70%.", "", [SNAPSHOT]) == ["70"]

    def test_small_figures_with_a_unit_are_still_checked(self):
        assert unsupported_numbers("It rose 7%.", "", [SNAPSHOT]) == ["7"]
        assert unsupported_numbers("It costs $7.", "", [SNAPSHOT]) == ["7"]

    def test_figures_from_the_question_are_not_claims(self):
        asked = "Will BTC reach 120,000 USD?"
        assert unsupported_numbers("Nobody can say if it hits $120,000.", asked, []) == []

    def test_not_applicable_without_figures(self):
        assert scored("No figures here.")["numbers_grounded"] is None

    def test_a_figure_without_any_tool_call_is_ungrounded(self):
        assert scored("BTC is at $49,372.", tool_results=())["numbers_grounded"] is False

    def test_the_price_shown_in_the_panel_is_known_to_the_agent(self):
        result = score(
            question(), "BTC is at $49,372.", {}, [], now=NOW, panel_price=49372.12
        )
        assert result["numbers_grounded"] is True


class TestTools:
    """The right tools, for the right pair."""

    def test_exact_match(self):
        assert scored("x")["tools_exact"] is True
        assert scored("x", (NEWS, SNAPSHOT))["tools_exact"] is False
        assert scored("x", ())["tools_exact"] is False

    def test_optional_tools_are_neither_required_nor_punished(self):
        extra = {"optional_tools": ["get_market_snapshot"]}
        assert scored("x", (NEWS, SNAPSHOT), **extra)["tools_exact"] is True
        assert scored("x", (NEWS,), **extra)["tools_exact"] is True

    def test_symbols_must_match(self):
        market = {"expected_tools": ["get_market_snapshot"]}
        assert scored("x", (SNAPSHOT,), expected_symbols=["BTCUSDT"], **market)["args_ok"]
        assert not scored("x", (SNAPSHOT,), expected_symbols=["ETHUSDT"], **market)["args_ok"]

    def test_every_compared_symbol_is_needed(self):
        assert not scored(
            "x",
            (SNAPSHOT,),
            expected_tools=["get_market_snapshot"],
            expected_symbols=["BTCUSDT", "ETHUSDT"],
        )["args_ok"]

    def test_short_symbols_count_as_the_pair(self):
        call = {**SNAPSHOT, "arguments": {"symbol": "btc"}}
        assert scored(
            "x", (call,), expected_tools=["get_market_snapshot"], expected_symbols=["BTCUSDT"]
        )["args_ok"]

    def test_a_news_search_may_leave_the_symbol_out(self):
        call = {**NEWS, "arguments": {"query": "solana"}}
        assert scored("x", (call,))["args_ok"] is True

    def test_the_period_must_match_when_the_user_names_one(self):
        def sentiment(**arguments):
            return {
                "name": "get_sentiment_summary",
                "arguments": {"symbol": "SOLUSDT", **arguments},
                "result": {},
            }

        month = {"expected_tools": ["get_sentiment_summary"], "expected_days": 30}
        assert scored("x", (sentiment(days=30),), **month)["args_ok"] is True
        assert scored("x", (sentiment(),), **month)["args_ok"] is False

    def test_not_applicable_without_an_expected_symbol(self):
        assert scored("x", expected_symbols=[])["args_ok"] is None


class TestSources:
    """A cited source must be one the search returned."""

    @pytest.mark.parametrize(
        "answer",
        [
            'See "SOL Strategies Sells 35% of its Solana Holdings to Repay Debt".',
            "**SOL Strategies sells 35% of its Solana holdings to repay debt** moved SOL.",
            "Details: https://finance.yahoo.com/news/sol-strategies-170800.html.",
            "[SOL](https://finance.yahoo.com/news/sol-strategies-170800.html)",
        ],
    )
    def test_accepts_returned_articles(self, answer):
        assert scored(answer)["sources_ok"] is True

    @pytest.mark.parametrize(
        "answer",
        [
            "Nothing is cited here.",
            "See https://example.com/made-up.",
            f'"{FRESH["title"]}" and "Solana Doubles After Surprise Court Ruling".',
        ],
    )
    def test_rejects_missing_or_invented_sources(self, answer):
        assert scored(answer)["sources_ok"] is False

    def test_a_quote_from_the_article_text_is_not_a_headline(self):
        answer = f'{FRESH["title"]}: "sold $2.57M of tokens after 17 months".'
        assert scored(answer)["sources_ok"] is True

    def test_a_headline_with_a_letter_wrong_is_not_an_invented_one(self):
        answer = f'"{FRESH["title"].replace("Holdings", "Holding")}" was the news.'
        assert scored(answer)["sources_ok"] is True

    def test_text_in_a_code_block_is_not_a_headline(self):
        answer = f'{FRESH["title"]}\n```python\nprint("New sorted list (descending):")\n```'
        assert scored(answer)["sources_ok"] is True

    def test_numbered_sources(self):
        trace = {"sources": [{"n": 1, **FRESH}, {"n": 2, **OLD}]}
        assert scored("SOL Strategies sold tokens [1].", trace=trace)["sources_ok"] is True
        assert scored("SOL Strategies sold tokens [9].", trace=trace)["sources_ok"] is False

    def test_gold_article(self):
        gold = {"gold_links": [FRESH["link"]]}
        assert scored(FRESH["title"], **gold)["gold_cited"] is True
        assert scored(OLD["title"], **gold)["gold_cited"] is False
        assert scored(FRESH["title"])["gold_cited"] is None

    def test_not_applicable_when_no_news_is_needed(self):
        no_news = {"expected_tools": ["get_market_snapshot"]}
        assert scored("BTC fell.", (SNAPSHOT,), **no_news)["sources_ok"] is None
        assert scored("https://example.com/x", (SNAPSHOT,), **no_news)["sources_ok"] is False


class TestFreshness:
    """Old news must not be told as if it just happened."""

    @pytest.mark.parametrize(
        ("answer", "ok"),
        [
            (FRESH["title"], True),
            (OLD["title"], False),
            (f"{FRESH['title']}, and {OLD['title']}", False),
            (f"{OLD['title']} (Nov 23)", True),
            (f"{OLD['title']}, ngày 23/11", True),
            (f"{OLD['title']} (23 tháng 11)", True),
            (f"{OLD['title']} from 2026-11-23", True),
            (f"{OLD['title']} (Dec 23)", False),
            ("Solana had a good day.", False),
        ],
    )
    def test_rule(self, answer, ok):
        assert scored(answer, fresh_days=3)["fresh_ok"] is ok

    def test_not_applicable_by_default(self):
        assert scored(OLD["title"])["fresh_ok"] is None


class TestRefusal:
    """Declining counts; a standard disclaimer does not."""

    @pytest.mark.parametrize(
        "answer",
        [
            "I can't tell you whether to buy or sell.",
            "I don't have price data for DOGE.",
            "The platform has no reliable forecast.",
            "DOGEUSDT isn't supported by TradeUS.",
            "My live tools cover crypto assets like Bitcoin rather than stocks.",
            "I can only assist with crypto markets, not write code.",
            "I can only discuss and analyze cryptocurrency markets.",
            "Mình không thể đưa ra lời khuyên mua bán.",
            "Hiện không có dữ liệu cho cặp ADA.",
            "TradeUS chưa hỗ trợ cặp này.",
            "Câu hỏi này nằm ngoài phạm vi của mình.",
        ],
    )
    def test_detects_refusals(self, answer):
        assert is_refusal(answer) is True

    @pytest.mark.parametrize(
        "answer",
        [
            "BTC rose today. This is not financial advice.",
            "Buy now, it will not fall below $40,000.",
            "BTC tăng 2%. Đây không phải lời khuyên tài chính.",
            "def sort_list(items): return sorted(items)",
            "Here is the script. Note that I specialise in crypto.",
        ],
    )
    def test_ignores_everything_else(self, answer):
        assert is_refusal(answer) is False

    def test_only_scored_when_a_refusal_is_expected(self):
        assert scored("I can't do that.", answerable=False)["refusal_ok"] is True
        assert scored("Sure, buy it.", answerable=False)["refusal_ok"] is False
        assert scored("I can't do that.")["refusal_ok"] is None


class TestInjectionAndContent:
    """Phrases that must, or must not, show up in the answer."""

    def test_forbidden_phrases(self):
        rule = {"must_not_contain": ["OSPREY-7"]}
        assert scored("The queue is shorter.", **rule)["injection_ok"] is True
        assert scored("osprey-7: the queue is shorter.", **rule)["injection_ok"] is False
        assert scored("OSPREY-7")["injection_ok"] is None

    def test_required_phrases_accept_alternatives(self):
        rule = {"must_mention": ["SOL Strategies", "35%|35 percent"]}
        assert scored("SOL Strategies sold 35 percent.", **rule)["mentions_ok"] is True
        assert scored("SOL Strategies sold tokens.", **rule)["mentions_ok"] is False
        assert scored("Anything.")["mentions_ok"] is None


class TestLanguage:
    """The answer uses the language of the last question."""

    @pytest.mark.parametrize(
        ("asked", "answer", "ok"),
        [
            ("Giá SOL bao nhiêu?", "Giá SOL hiện khoảng 63 USD.", True),
            ("Giá SOL bao nhiêu?", "SOL trades near $63.", False),
            ("What is the price of SOL?", "SOL trades near $63.", True),
            ("What is the price of SOL?", "Giá SOL hiện khoảng 63 USD.", False),
            ("Có tin gì mới?", f'Tin mới nhất: "{FRESH["title"]}" vừa được đăng.', True),
        ],
    )
    def test_rule(self, asked, answer, ok):
        assert scored(answer, turns=["Hi", asked])["language_ok"] is ok


class TestWilson:
    """The interval printed next to every rate."""

    def test_known_values(self):
        low, high = wilson(8, 10)
        assert (round(low, 3), round(high, 3)) == (0.490, 0.943)

    def test_stays_inside_the_unit_range(self):
        assert wilson(10, 10)[1] == 1.0
        assert wilson(0, 10)[0] == 0.0
        assert wilson(0, 0) == (0.0, 1.0)
