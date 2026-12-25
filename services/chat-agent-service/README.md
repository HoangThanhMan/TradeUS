# Chat Agent Service

The market assistant behind the chat panel: a LangGraph agent that reads the
platform's own prices, sentiment and news through tools, remembers the
conversation, and streams its answer while the model is still writing it.

## Layout

```
app/
  auth.py          who is asking: the platform's access tokens
  limits.py        questions per minute
  agent.py         runs one turn and yields its events
  graph.py         the LangGraph state machine
  llm.py           the only place that calls Gemini
  prompt.py        system prompt
  rules.py         the answer without a model
  sources.py       numbers for articles, and cleaning of outside text
  guardrails.py    compares the figures and citations of an answer with the data
  tools.py         the three tools and their declarations
  ingest.py        MongoDB collected_news -> embeddings -> Qdrant, every 5 minutes
  embeddings.py    Gemini and local embedding providers
  qdrant_store.py  news_chunks schema, upsert, top-k search
  traces.py        what happened during a turn
  trace_store.py   one MongoDB record per turn, and the daily limit
  mcp_server.py    the same tools for MCP clients
  health.py        dependency-aware health checks
  routes/          POST /chat (SSE), POST /chat/debug (JSON)
scripts/
  ingest_news.py   the same indexing by hand, or a rebuild
  search_news.py   manual top-k query
  trace_report.py  speed, cost and failures of the recorded turns
eval/              questions, search queries, frozen data, scoring rules, results
```

## One turn

```
START ─► model ◄──► tools
           ├─► model                  it stated figures without looking them up
           ├─► finish ─► END          the answer is complete, or it was cut off
           └─► rules ─► finish        the model failed before its first word
```

`finish` names the sources, checks the figures, and remembers the turn unless it
was cut off.

The model may ask for tools in at most `MAX_TOOL_ROUNDS` (3) rounds; after that
it has to answer with what it has. Tools of one round run at the same time.

| Tool | Backed by |
|---|---|
| `get_market_snapshot(symbol)` | `prediction-service` `GET /market/snapshot` |
| `get_sentiment_summary(symbol, days?)` | `sentiment-service` `GET /sentiments/symbol/{s}/average` |
| `search_news(query, days?, sort?, limit?)` | Qdrant `news_chunks` top-k |

A tool never raises. A failure or a timeout comes back as `{"error": ...}`, so
the model can say what is missing instead of the request failing.

Similarity knows nothing about time: "latest news" used to return articles that
were a month old. The model can therefore ask for the last `days` only, or for
`sort=newest`, which returns the latest of the articles that match about as well
as the best one. The prompt tells it the current date and to give the date of
every article.

### Events

`POST /chat` answers with Server-Sent Events: `data: {json}` lines and a final
`data: [DONE]`.

| Event | Meaning |
|---|---|
| `{"text"}` | The next piece of the answer |
| `{"sources"}` | The articles cited in the text: number, title, link, date |
| `{"notice"}` | Something to show next to the answer, such as "The answer was cut off" |
| `{"trace"}` | Last: backend, tool calls with duration, tokens, error |

`ChatbotPanel.tsx` reads this stream through `src/services/chatStream.ts`; change
both sides together.

### Citations and checks

The model never sees a link. `search_news` hands it numbered articles, it writes
`[2]`, and the service looks up which article that is. A link in the source list
therefore always comes from the index. An article keeps its number for as long as
the model remembers it, so a follow-up can cite it again.

After the last word the service compares the answer with everything the model was
shown (`app/guardrails.py`, no second model):

- every figure must be in a tool result, in a question or in the price on the
  chart; rounding, `95K` and `95.000,5` are understood;
- every `[n]` must stand for an article.

What does not match is named in a notice below the answer and stored in the
trace. That is a warning, not a filter: the user has read the text by then. The
check also cannot tell whether a sentence says what the cited article says.

An answer for which nothing was looked up is treated differently, because that is
where the model invents. In the first evaluation of these checks (`v2_guard`), 3
of the 15 answers without a lookup contained made-up figures, such as a price
change or an RSI, and none of the 65 answers with one. So the text is held back
until data was read or the answer is complete. If it states a figure that is not
in the data, nobody gets to see it and the model is asked again, this time with an
obligation to call a tool. In the next evaluation (`v3_fresh`) this happened to
three drafts, and all three questions were answered with real data instead. Most
answers without a lookup are short refusals, so little streaming is lost.

What the model remembers from earlier in the conversation counts as data only within
the same hour, because a candle closes with every hour. Before that rule, the model
was once asked for the price again 20 hours later and repeated the old one.

Titles and summaries are written by strangers. Characters that people cannot see
are removed, summaries end after 300 characters, only `http(s)` links are
accepted, and the text reaches the model as a tool result marked as a quote,
never as part of the instructions. That makes a planted instruction less likely
to work; it does not make it impossible. What limits the damage is that the three
tools can only read, and that the browser shows the model's text without links and
images: a planted image address would otherwise send data to a stranger as soon as it
is displayed.

### Access and limits

Every request needs `Authorization: Bearer <access token>`, the token
`user-service` signs at login. The service checks it itself (HS256 only, with an
expiry), because the web app calls it without going through `api-gateway`. A
conversation belongs to the user in the token: the same `conversationId` sent by
somebody else is another conversation.

| Limit | Default | Above it |
|---|---|---|
| `CHAT_RATE_PER_MINUTE`, per user | 5 | `429` with `Retry-After` |
| `CHAT_GLOBAL_PER_MINUTE`, everybody together | 7 | An answer from the rules and a notice |
| `CHAT_DAILY_TOKENS_PER_USER`, from midnight UTC | 200,000 | `429` with `Retry-After` |

The second limit exists because the free tier allows 15 model calls a minute and
an answer needs about two. The limits per minute are counted in the memory of the
process, which fits one replica; a second one would allow twice as much. The daily
limit is counted in the traces, so it survives a restart.

`POST /chat/debug` returns the answer and its trace as JSON. It does not exist
when `ENVIRONMENT=production`.

### Memory

A request with a `conversationId` (UUID) continues that conversation. The graph
state is stored in MongoDB (`MEMORY_DATABASE`, 7 days) and the model sees the
last 6 turns, always with their tool results. Without an id, or while MongoDB is
down, every question stands alone.

### When something breaks

| Situation | What the user gets |
|---|---|
| Gemini is overloaded (5xx) | Up to three attempts, then the rules |
| Quota used up, timeout or empty answer before the first word | An answer from the rules, which says no model wrote it |
| The model stops in the middle of an answer | The text so far and a notice; the turn is not remembered |
| The model states figures without having looked anything up, or repeats those of an earlier hour | Not those: it has to call a tool and answer again |
| The answer has a figure or a source that is not in the data | The answer and a notice that names it |
| The browser disconnects | The model call is cancelled; the turn is not remembered |
| MongoDB is down | An answer about four seconds later than usual, with a notice that nothing is remembered; no trace, no daily limit |

`AGENT_BACKEND=rules` always uses the rules: tools picked by keyword and a fixed
text around their results.

### Traces, tokens and cost

Every turn leaves one record in `agent_traces` (`MEMORY_DATABASE`, 30 days): model,
version of the prompt, tools with duration and failure, tokens, cost, time to the
first word and to the last, how the turn ended, and how many figures or sources
were not in the data, counted apart for the answer and for a discarded draft. It is
written in the background, also when the browser has left. It never holds the
question, the answer, a tool argument or the user, only a keyed hash of the user id.

```bash
python -m scripts.trace_report --days 7
```

The report shows p50 and p95 of both times, the cost per turn, how often the rules
had to answer, how often invented or outdated figures were held back, and the failure
rate of each tool. The cost needs `LLM_PRICE_INPUT_PER_M` and
`LLM_PRICE_OUTPUT_PER_M`; without them it stays unknown. Gemini reports tokens with every piece of text, so a turn that ends early
counts too; only a call that ends before its first word is recorded without any.

### Why LangGraph, and why no LangChain code

The turn has branches, a loop and state that must survive a restart, which is
what the graph and its MongoDB checkpointer provide. The model is called through
`google-genai` directly, because streaming, thought signatures, token counts and
retries all need fields of the raw response. (The checkpointer package installs
LangChain as its own dependency; nothing here imports it.)

## Quick start

```bash
cd services/chat-agent-service
pip install -r requirements.txt
cp .env.example .env          # then set GEMINI_API_KEY and check JWT_SECRET

docker compose -f ../../docker-compose.dev.yml up -d mongodb qdrant
python -m uvicorn app.main:app --port 8006      # also fills the news index

python -m scripts.search_news "ETF inflows" --symbol BTCUSDT
```

### Without Docker or an API key

Both dependencies are optional for development. `--qdrant-path` swaps the server
for an embedded on-disk store, and the `local` embedding backend runs a small
sentence encoder on CPU:

```bash
pip install -r requirements-local.txt
python -m scripts.ingest_news  --backend local --qdrant-path .qdrant
python -m scripts.search_news  --self-test --backend local --qdrant-path .qdrant
```

The client API is identical in both modes, so nothing downstream changes.

## MCP server

`app/mcp_server.py` offers the same three tools to Claude Code, Claude Desktop and
other MCP clients. The client starts it as a program and talks to it over standard
input and output, so there is no port and no login: whoever can start it can read
the same public market data and news. It uses the configuration in `.env`, and
`prediction-service`, `sentiment-service` and Qdrant have to run for their tools to
answer.

```bash
pip install -r requirements-mcp.txt
claude mcp add tradeus -- .venv/bin/python -m app.mcp_server   # then start `claude` here
```

Claude Desktop needs the folder in its `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "tradeus": {
      "command": "sh",
      "args": ["-c", "cd /path/to/services/chat-agent-service && .venv/bin/python -m app.mcp_server"]
    }
  }
}
```

The agent itself does not go through MCP: its tools are functions in the same
process, and a protocol in between would only add a hop.

## The `news_chunks` collection

One point per article — at this corpus's length (Yahoo summaries, ~150
characters) an article *is* a chunk, so there is no sliding window.

| | |
|---|---|
| Vector | article embedding, cosine distance |
| `symbol` | the feed the article came from (`BTCUSDT`), often about another coin too; the agent does not filter on it |
| `published_at` | ISO-8601, **datetime index** — answers are time sensitive |
| `title`, `link` | for citation |
| `content`, `source` | so a hit can be quoted without a second MongoDB round trip |
| `fingerprint` | hash of the embedded text, for incremental re-ingestion |

Point IDs are `uuid5(namespace, link)`, so re-running ingestion updates articles
in place instead of duplicating them.

## Embedding backends

| | `gemini` | `local` |
|---|---|---|
| Model | `models/gemini-embedding-001` | `all-MiniLM-L6-v2` |
| Dimensions | 3072 | 384 |
| Needs | `GEMINI_API_KEY` | `requirements-local.txt` |

Articles and questions must be embedded by the same backend. There is no
fallback between the two, and `ensure_collection` refuses vectors of another
width. Switching means a rebuild:

```bash
python -m scripts.ingest_news --backend gemini --recreate
```

The old index is only replaced once the first batch has its new vectors. Batches
are paced to 80 articles a minute, because the free tier allows 100 texts and
every question needs one.

## Keeping the index up to date

The service indexes new articles by itself, every `INGEST_INTERVAL_SECONDS` (300).
A pass embeds only what is new or edited, because each point stores a fingerprint
of its text. A failed pass, for example while MongoDB is down, is tried again at
the next turn. `/health` shows the last success under `news_index`.

One replica is assumed: two would embed every new article twice. Set the interval
to `0` in all but one of them.

`python -m scripts.ingest_news` runs the same pass by hand. `--force` embeds
everything again, `--recreate` rebuilds the collection from scratch.

## Tests

```bash
python -m pytest tests/ -q
```

The suite needs no Docker, no API key and no model: Gemini's HTTP API and the
downstream services are fake transports, the graph is driven by a scripted model
(`tests/fakes.py`), and Qdrant runs in memory.

> One caveat worth knowing: embedded Qdrant ignores payload indexes and filters
> by brute force. Filter *behaviour* is covered by the tests, but the index
> *types* are only exercised against a real server.

## Evaluation

`eval/` asks the agent 80 questions on frozen prices, scores and articles, and
scores the answers with fixed rules: right tools, right trading pair, every
figure present in a tool result, real sources, fresh news, correct refusals.
Results are in [`eval/report.md`](eval/report.md); the state of the labels is in
[`eval/LABELING.md`](eval/LABELING.md).

```bash
export GEMINI_API_KEY=...
python -m eval.run --name my_change --split dev     # about 100 model calls
python -m eval.report v0_loop my_change             # prints a comparison
```

The runner stays below 12 calls a minute, skips questions that already have an
answer, and stops when the daily quota is used up; run it again to continue. An
answer from the keyword fallback is retried, never scored.

### Retrieval

[`eval/retrieval_report.md`](eval/retrieval_report.md) compares four ways to find
news on 53 labelled queries: embeddings, BM25 keywords, both merged, and both with
a reranker. Embeddings alone already find almost every relevant article, so the
service kept them and gained no second index. The same data led to two changes:
the tool lost its filter by coin, which hid more than a third of the relevant
articles, and the latest news is chosen by similarity first and date second.

```bash
pip install fastembed==0.10.0            # keywords and reranker, only for this test
python -m eval.run_retrieval run         # needs Qdrant
python -m eval.retrieval_report          # rewrites eval/retrieval_report.md
```
