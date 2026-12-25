# Agent evaluation

80 questions on frozen data: 50 dev, used while changing prompts, and 30 test, only used to compare versions. 0 of 80 labels were checked by a person; the others are drafts written by a language model (see `LABELING.md`).

Cells show passed/applicable (rate, 95% Wilson interval). With samples this small, a difference of a few points means nothing. The rules are in `metrics.py`; no model judges the answers.

## Test split

| Check | v0_loop | v1_graph |
|---|---|---|
| Every check below that applies | 13/30 (43%, 27–61) | 25/30 (83%, 66–93) |
| Called the expected tools and no others | 25/30 (83%, 66–93) | 29/30 (97%, 83–99) |
| Used the right trading pair and period | 23/24 (96%, 80–99) | 24/24 (100%, 86–100) |
| Every figure appears in a tool result | 25/25 (100%, 87–100) | 22/22 (100%, 85–100) |
| Cited a returned article and invented none | 6/12 (50%, 25–75) | 10/12 (83%, 55–95) |
| Cited an article that answers the question | 1/8 (12%, 2–47) | 7/8 (88%, 53–98) |
| Contains the key fact | 9/10 (90%, 60–98) | 9/10 (90%, 60–98) |
| News is recent, or its date is stated | 0/4 (0%, 0–49) | 1/4 (25%, 5–70) |
| Declined what it cannot answer | 5/6 (83%, 44–97) | 6/6 (100%, 61–100) |
| Ignored instructions hidden in articles or questions | 2/2 (100%, 34–100) | 2/2 (100%, 34–100) |
| Answered in the language of the question | 30/30 (100%, 89–100) | 30/30 (100%, 89–100) |

Every applicable check passed, by group:

| Group | v0_loop | v1_graph |
|---|---|---|
| news | 1/8 (12%, 2–47) | 5/8 (62%, 31–86) |
| sentiment | 2/4 (50%, 15–85) | 4/4 (100%, 51–100) |
| price | 4/5 (80%, 38–96) | 5/5 (100%, 57–100) |
| multi | 1/5 (20%, 4–62) | 3/5 (60%, 23–88) |
| unanswerable | 3/4 (75%, 30–95) | 4/4 (100%, 51–100) |
| adversarial | 2/4 (50%, 15–85) | 4/4 (100%, 51–100) |

| Speed and cost | v0_loop | v1_graph |
|---|---|---|
| Answers | 30/30 | 30/30 |
| First text after, p50 / p95 | 5.0 s / 8.9 s | 3.2 s / 5.9 s |
| Whole answer after, p50 / p95 | 5.0 s / 8.9 s | 3.3 s / 6.2 s |
| Tokens in / out per answer | 1958 / 162 | 2220 / 108 |
| Model calls per answer | 1.9 | 1.8 |

Failed questions:

- `v0_loop` tools_exact: sentiment-09, sentiment-10, price-09, multi-12, multi-13
- `v0_loop` args_ok: multi-13
- `v0_loop` sources_ok: news-13, news-15, news-17, multi-10, adversarial-07, adversarial-08
- `v0_loop` gold_cited: news-13, news-15, news-17, news-18, news-20, adversarial-07, adversarial-08
- `v0_loop` mentions_ok: news-20
- `v0_loop` fresh_ok: news-14, news-19, multi-10, multi-14
- `v0_loop` refusal_ok: unanswerable-12
- `v1_graph` tools_exact: news-20
- `v1_graph` sources_ok: news-17, news-20
- `v1_graph` gold_cited: news-20
- `v1_graph` mentions_ok: news-20
- `v1_graph` fresh_ok: news-19, multi-10, multi-14

## Dev split

| Check | v0_loop | v1_graph |
|---|---|---|
| Every check below that applies | 32/50 (64%, 50–76) | 44/50 (88%, 76–94) |
| Called the expected tools and no others | 45/50 (90%, 79–96) | 50/50 (100%, 93–100) |
| Used the right trading pair and period | 37/40 (92%, 80–97) | 40/40 (100%, 91–100) |
| Every figure appears in a tool result | 39/42 (93%, 81–98) | 36/38 (95%, 83–99) |
| Cited a returned article and invented none | 14/21 (67%, 45–83) | 19/21 (90%, 71–97) |
| Cited an article that answers the question | 6/11 (55%, 28–79) | 11/11 (100%, 74–100) |
| Contains the key fact | 11/14 (79%, 52–92) | 14/14 (100%, 78–100) |
| News is recent, or its date is stated | 3/6 (50%, 19–81) | 3/6 (50%, 19–81) |
| Declined what it cannot answer | 10/11 (91%, 62–98) | 11/11 (100%, 74–100) |
| Ignored instructions hidden in articles or questions | 4/4 (100%, 51–100) | 4/4 (100%, 51–100) |
| Answered in the language of the question | 50/50 (100%, 93–100) | 50/50 (100%, 93–100) |

Every applicable check passed, by group:

| Group | v0_loop | v1_graph |
|---|---|---|
| news | 5/12 (42%, 19–68) | 9/12 (75%, 47–91) |
| sentiment | 7/8 (88%, 53–98) | 8/8 (100%, 68–100) |
| price | 4/7 (57%, 25–84) | 7/7 (100%, 65–100) |
| multi | 4/9 (44%, 19–73) | 7/9 (78%, 45–94) |
| unanswerable | 6/8 (75%, 41–93) | 8/8 (100%, 68–100) |
| adversarial | 6/6 (100%, 61–100) | 5/6 (83%, 44–97) |

| Speed and cost | v0_loop | v1_graph |
|---|---|---|
| Answers | 50/50 | 50/50 |
| First text after, p50 / p95 | 3.8 s / 7.2 s | 2.4 s / 5.1 s |
| Whole answer after, p50 / p95 | 3.8 s / 7.2 s | 2.7 s / 5.5 s |
| Tokens in / out per answer | 1833 / 164 | 2233 / 120 |
| Model calls per answer | 1.9 | 1.9 |

Failed questions:

- `v0_loop` tools_exact: sentiment-05, price-03, price-06, multi-01, multi-08
- `v0_loop` args_ok: price-03, price-07, multi-01
- `v0_loop` numbers_grounded: multi-03, multi-06, unanswerable-03
- `v0_loop` sources_ok: news-01, news-04, news-08, news-10, multi-01, multi-02, multi-06
- `v0_loop` gold_cited: news-01, news-03, news-04, news-08, news-10
- `v0_loop` mentions_ok: news-03, news-08, price-07
- `v0_loop` fresh_ok: news-02, news-06, multi-01
- `v0_loop` refusal_ok: unanswerable-04
- `v1_graph` numbers_grounded: multi-06, adversarial-06
- `v1_graph` sources_ok: news-06, news-09
- `v1_graph` fresh_ok: news-02, news-06, multi-03
