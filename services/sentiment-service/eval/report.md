# Sentiment backends compared

150 crypto news articles, each scored by every system through the code that scores live news. A score above 0.2 counts as bullish and below -0.2 as bearish.

**0 of 150 labels were checked by a person.** The rest are drafts written by a language model, so for those rows the table shows agreement between models, not accuracy. See `LABELING.md`.

| System | Articles | Agreement with the labels (95% interval) | Macro-F1 | Neutral recall | Latency p50 / p95 | Tokens in / out |
|---|---|---|---|---|---|---|
| keywords | 150 | 46.0% (38%–54%) | 0.46 | 49% | 0 / 0 ms | – |
| local-base | 150 | 59.3% (51%–67%) | 0.59 | 44% | 22 / 38 ms | – |
| local-student | 150 | 54.0% (46%–62%) | 0.52 | 18% | 26 / 37 ms | – |
| gemini-3.1-flash-lite | 150 | 71.3% (64%–78%) | 0.69 | 33% | 1255 / 4217 ms | 382 / 82 |
| gemini-3.5-flash-lite | 150 | 67.3% (59%–74%) | 0.65 | 31% | 1275 / 3670 ms | 382 / 81 |
| gemini-3.1-flash-lite-long-prompt | 150 | 69.3% (62%–76%) | 0.66 | 24% | 2013 / 12192 ms | 1172 / 275 |

Always answering "neutral" would score 36.7%. Latency was measured one article at a time and includes repeated calls while Gemini was overloaded.

## Who is right on the same articles

| First | Second | Both | Only first | Only second | Neither |
|---|---|---|---|---|---|
| gemini-3.1-flash-lite | gemini-3.1-flash-lite-long-prompt | 99 | 8 | 5 | 38 |
| gemini-3.1-flash-lite | gemini-3.5-flash-lite | 96 | 11 | 5 | 38 |
| gemini-3.1-flash-lite | local-base | 70 | 37 | 19 | 24 |
| local-base | local-student | 62 | 27 | 19 | 42 |
| local-base | keywords | 49 | 40 | 20 | 41 |

## Confusion matrices

Rows are labels, columns are predictions.

**keywords**

| | bullish | neutral | bearish |
|---|---|---|---|
| bullish | 24 | 17 | 6 |
| neutral | 15 | 27 | 13 |
| bearish | 13 | 17 | 18 |

**local-base**

| | bullish | neutral | bearish |
|---|---|---|---|
| bullish | 30 | 12 | 5 |
| neutral | 19 | 24 | 12 |
| bearish | 7 | 6 | 35 |

**local-student**

| | bullish | neutral | bearish |
|---|---|---|---|
| bullish | 40 | 5 | 2 |
| neutral | 39 | 10 | 6 |
| bearish | 8 | 9 | 31 |

**gemini-3.1-flash-lite**

| | bullish | neutral | bearish |
|---|---|---|---|
| bullish | 43 | 3 | 1 |
| neutral | 26 | 18 | 11 |
| bearish | 1 | 1 | 46 |

**gemini-3.5-flash-lite**

| | bullish | neutral | bearish |
|---|---|---|---|
| bullish | 46 | 0 | 1 |
| neutral | 29 | 17 | 9 |
| bearish | 1 | 9 | 38 |

**gemini-3.1-flash-lite-long-prompt**

| | bullish | neutral | bearish |
|---|---|---|---|
| bullish | 46 | 1 | 0 |
| neutral | 30 | 13 | 12 |
| bearish | 1 | 2 | 45 |
