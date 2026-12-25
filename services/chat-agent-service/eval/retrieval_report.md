# Retrieval evaluation

53 search queries over 412 frozen articles; 20 of the queries were written by the agent itself during its evaluation runs. `python -m eval.retrieval_report` writes this file.

**53 of 53 label sets were drafted by a language model and not checked by a person.** An article is relevant when it reports on the thing the query asks about; another event of the same kind is not. The articles were judged without showing which variant had found them.

- **dense**: Gemini embeddings, as the service searches today
- **bm25**: Keywords (BM25), no embedding call
- **hybrid**: Both, merged by reciprocal rank fusion
- **hybrid+rerank**: Both, then a cross-encoder orders the first 30

## Test queries (21 with an answer)

| Variant | Recall@5 | 95% interval | MRR@10 | Search p50 / p95 |
|---|---|---|---|---|
| dense | 0.97 | 0.92–1.00 | 1.00 | 2 / 5 ms |
| bm25 | 0.81 | 0.66–0.93 | 0.90 | 1 / 2 ms |
| hybrid | 0.97 | 0.93–1.00 | 0.98 | 2 / 2 ms |
| hybrid+rerank | 0.90 | 0.78–0.97 | 0.93 | 193 / 279 ms |

## Dev queries (20 with an answer)

| Variant | Recall@5 | 95% interval | MRR@10 | Search p50 / p95 |
|---|---|---|---|---|
| dense | 0.99 | 0.96–1.00 | 1.00 | 2 / 5 ms |
| bm25 | 0.81 | 0.64–0.95 | 0.83 | 1 / 2 ms |
| hybrid | 0.94 | 0.87–0.99 | 0.93 | 2 / 2 ms |
| hybrid+rerank | 0.93 | 0.85–1.00 | 0.93 | 193 / 279 ms |

Every variant but `bm25` also has to embed the query, which takes 435 / 450 ms (p50 / p95) over the network.

## Choice

The rule was written down before the first run: start with `dense`, and take a more complex variant only if it raises Recall@5 on the test queries by at least 0.05 and adds at most 300 ms to p95. It selects **`dense`**.

## Score limit

The search always returns something, even when no article fits. On the dev queries, a cosine similarity of **0.71** is the highest limit that costs at most two points of Recall@5.

| Queries | Recall@5 | with the limit | Returned nothing when nothing fits |
|---|---|---|---|
| dev | 0.99 | 0.97 | 6 of 6 |
| test | 0.97 | 0.84 | 5 of 6 |

The service does not use it. The test queries lose more recall than the dev queries did, and an article that was cut off is lost, while the model can skip a headline that does not fit.

## Filter by coin

The search tool used to have a filter by coin, and the agent set it in 75 of 82 searches. On 14 of those queries, `dense` finds 0.99 of the relevant articles without the filter and 0.63 with it, because an article is filed under the feed it came from and not under the coin it is about. The tool no longer has the filter.

## Latest news

For the latest news, relevant articles have to come in order of their date. Sorting a fixed number of the best matches loses the relevant ones when the query is specific. The service sorts only the articles whose score is within 0.05 of the best one.

| Recall@5 | dev | test |
|---|---|---|
| By similarity | 0.99 | 0.97 |
| The 30 best matches, latest first | 0.23 | 0.31 |
| Within 0.05 of the best, latest first | 0.93 | 0.92 |

Queries like "Bitcoin news" have no fixed set of relevant articles. What counts there is the age of the five articles shown (median, in days):

| Query | By similarity | Latest first |
|---|---|---|
| `Bitcoin news` | 318 | 0 |
| `Ethereum news` | 328 | 30 |
| `XRP news` | 329 | 0 |
| `Solana news` | 327 | 0 |
| `BNB news` | 331 | 7 |
| `crypto market news today` | 327 | 0 |

## Queries where `dense` misses an article

- `Strategy new bitcoin purchase` (test): dense 0.80, bm25 0.40, hybrid 0.80, hybrid+rerank 1.00
- `tokenized funds on Solana` (dev): dense 0.75, bm25 1.00, hybrid 1.00, hybrid+rerank 1.00
- `stolen government crypto used to launch a meme coin` (test): dense 0.67, bm25 0.67, hybrid 0.67, hybrid+rerank 0.67
- `CFTC crypto rules exchanges` (test): dense 0.80, bm25 0.80, hybrid 1.00, hybrid+rerank 1.00

## Limits

- With 21 test queries, one query moves Recall@5 by up to 0.05, so small differences mean nothing.
- Only articles that a variant ranked in its first five were read in full. The others were judged by their headline.
- Most queries were written by someone who had seen the headlines, which makes them easier than real ones.
- The margin of 0.05 for the latest news was chosen while looking at both splits, so the test column of that table does not confirm it independently.
