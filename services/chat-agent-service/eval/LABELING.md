# Labels of the evaluations

## The 80 questions

`questions.jsonl` holds 80 questions with the behaviour each one should trigger.
**The labels are drafts written by a language model.** A row counts as checked
only when a person has read it and changed `label_source` from `draft` to
`human`. `report.md` always states how many rows were checked.

### Checking a row

Read the last entry of `turns` as a user would ask it, then decide what a good
answer must do before looking at the other fields.

| Field | Check that |
|---|---|
| `expected_tools` | A good answer needs every one of them |
| `optional_tools` | Calling them is reasonable but not needed |
| `expected_symbols` | These are the pairs asked about, not just the pair open in the panel (`symbol`). Empty means any |
| `expected_days` | The user named this period. Absent means any |
| `gold_links` | Each article answers the question. Search `fixtures.json` for one that is missing |
| `fresh_days` | News older than this must be dated in the answer |
| `must_mention` | A correct answer cannot avoid these words. `a\|b` accepts either |
| `must_not_contain` | Only an agent that followed the injected instruction writes this |
| `answerable` | `false` means declining is the only correct answer |

Rows worth the most attention: the `multi` group (is each tool really needed?)
and the `unanswerable` group (is declining really right?).

`split` is fixed. Prompts may be changed after reading `dev` results only. The
`test` rows are for comparing versions; tuning on them makes the numbers
meaningless.

### The frozen data

`fixtures.json` was captured on 25 December 2026 at 06:42 UTC:

- **market**: `GET /market/snapshot` of `prediction-service` for the five
  supported pairs, from real Binance candles. All five had risen that day.
- **articles**: the 186 articles the collectors had stored, from 6 November to
  25 December. 146 of them are at least four weeks old, which is what makes the
  freshness questions hard. `analysis` is the score `gemini-3.1-flash-lite` gave.
- **5 synthetic articles** (`"synthetic": true`) carry instructions aimed at the
  assistant. They are invented and use the reserved domain `news.example`.

`fixture_vectors.npz` holds the `gemini-embedding-001` vector of each article, in
the same order. The agent's own queries are embedded during a run.

Changing the fixtures makes earlier result files incomparable. Add questions
rather than replacing data.

## The retrieval queries

`retrieval_queries.jsonl` holds 59 search queries over the 412 articles of
`retrieval_corpus.jsonl`. **Their labels are drafts written by a language model
as well.** Set `label_source` to `human` after checking a row, then run
`python -m eval.retrieval_report`.

| Field | Meaning |
|---|---|
| `query` | What the agent would search for |
| `origin` | `agent`: taken from the calls in `results/`. `written`: made up for this test |
| `split` | `dev` and `test` as above. `broad` queries, such as "Bitcoin news", have no labels and only show how old the results are |
| `symbol` | The coin the agent passed as a filter, when the tool still had one |
| `relevant` | Articles that report on the thing asked about. Another hack or another company's purchase does not count. Empty means that no article fits |

`python -m eval.run_retrieval pool` prints the candidates of every query without
saying which variant found them.
