# Labels of the sentiment evaluation

`labeled_set.jsonl` holds 150 articles: 50 from January to August 2026 and 100
sampled on 25 December 2026 from the articles the collectors had stored
(`build_labeled_set.py`, spread over trading pairs and keyword priors). None of
them was used to train the local student.

**Every label is still a draft written by a language model** (`label_source:
llm_draft`). The 100 new drafts were written before any model scored those
articles. Until a person has checked them, the report compares models with each
other. `python -m eval.evaluate` refuses draft labels unless it gets
`--allow-draft`, and the report states how many labels were checked.

## Checking a label

1. Read only `title` and `content`. Decide before looking at the label or the note.
2. Ask: *how does this article change the mood about the crypto asset it is
   mainly about?* Not whether the event is good for a company.
3. Correct `label_sentiment_bucket` and `label_emotion` if you disagree, then set
   `label_source` to `human`.

| Bucket | Use it for |
|---|---|
| `bullish` | Price gains, inflows, listings, purchases by large holders, wider access or use of the asset, a clear positive forecast |
| `bearish` | Price falls, outflows, hacks, delays, regulatory threats, a clear negative forecast |
| `neutral` | Explainers, comparisons, recaps, good and bad news in balance, and stories where crypto is only mentioned |

Questions such as "Should you buy XRP?" get the label of the text below the
headline. When the text does not answer, the label is `neutral`.

Check the 50 older drafts first: they often call a product launch `neutral`, which
the table above does not.

After a few days, label 30 of them again without looking and count how often you
agree with yourself. No model can be expected to score above that.
