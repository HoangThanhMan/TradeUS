---
base_model: mrm8488/distilroberta-finetuned-financial-news-sentiment-analysis
library_name: peft
language: en
tags:
- base_model:adapter:mrm8488/distilroberta-finetuned-financial-news-sentiment-analysis
- lora
- transformers
---

# Model card: crypto news sentiment, LoRA fine-tune

**Status: failed experiment. The fine-tune agrees with the labels less often than the
model it started from**, so the service uses that model by default
(`LOCAL_MODEL_VARIANT=base`).

| | |
|---|---|
| Starting point | `mrm8488/distilroberta-finetuned-financial-news-sentiment-analysis` |
| Adapter | LoRA on `query` and `value`, rank 16, alpha 32, dropout 0.05: 294,912 parameters |
| Heads | A score from -1 to 1 and one of six emotions: 5,383 parameters in `../heads.pt` |
| Trained share | 0.36% of 82.4 million parameters |
| Data | 140 articles for training and 36 for validation, January and February 2026 |
| Labels | **From the service's old keyword rules**, not from a person or a large model |
| Training | 10 epochs on a CPU, batches of 8, learning rate 0.0003; the weights of epoch 2 are kept because the validation loss rises afterwards |

## Results

150 other articles. Their labels are drafts written by a language model and checked by
nobody, so these numbers are agreement, not accuracy.

| | Agreement (95% interval) | Neutral articles recognised | Latency p50 on a CPU |
|---|---|---|---|
| **This fine-tune** | **54.0%** (46–62%) | 18% | 26 ms |
| The model it started from | 59.3% (51–67%) | 44% | 22 ms |
| Gemini 3.1 Flash-Lite | 71.3% (64–78%) | 33% | 1,255 ms |
| Keyword rules | 46.0% (38–54%) | 49% | 0 ms |

Details: [`eval/report.md`](../../../eval/report.md). Training curve:
[`report.md`](../report.md).

## Why it failed

- The Gemini key was suspended when the training set was exported, and the service
  then stored keyword scores without saying so. The model learned to imitate rules
  that are worse than its own starting point. The service has since stopped storing
  such scores.
- 140 articles are too few: the model overfits after two epochs.

## Before training it again

Export articles scored by Gemini (`python -m eval.export_training_data`), collect far
more of them, give neutral articles more weight, and keep the result only if it beats
the starting model on the same 150 articles.

## Use

```bash
SENTIMENT_BACKEND=local LOCAL_MODEL_VARIANT=student
```
