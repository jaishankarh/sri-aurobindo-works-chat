# Deployment spec

**Status:** draft, nothing built. Decisions marked *proposed* are open to challenge.
**Prices and limits checked:** 2026-12-26, through web search summaries of the linked pages. Recheck before signing up.

## Goal

Run the app at a private URL for a few people, for close to $0 a month plus model usage, on an existing AWS account.

Out of scope: running models ourselves (Ollama, local bge-m3), public launch, high availability.

## Proposed design

```
Browser ── static site (S3 + CloudFront)
   │
   ├── HTTPS / streamed events ──► API Lambda (FastAPI, function URL)
   │                                 │  starts the answer        │ reads tokens
   │                                 ▼                           ▼
   │                            Worker Lambda ── tokens ──► Upstash Redis
   │                                 │
   │                                 ├── Neon Postgres (pgvector)
   │                                 ├── Neo4j AuraDB
   │                                 └── hosted bge-m3 + LLM
   │
   └── short-lived signed links ──► S3 (PDFs)

Your computer ── ingestion script ──► Neon, AuraDB, S3
```

| Piece | Proposed | Limit that matters |
|---|---|---|
| API and worker | Lambda, one container image, two functions | Free each month: 1M requests, 400,000 GB-seconds [1] |
| Postgres + pgvector | Neon Free | 1 GB per project; writes fail when full; sleeps after 5 idle minutes [2][3] |
| Graph | Neo4j AuraDB Free | 200,000 nodes, 400,000 relationships [4]; pauses after 3 days without writes [5] |
| Redis | Upstash Free | 500,000 commands a month [6] |
| Embeddings | Hosted bge-m3, e.g. DeepInfra | About $0.01 per million tokens [7] |
| LLM | A current low-cost Gemini model | Usage-based; see change 7 |
| Frontend and PDFs | S3 + CloudFront | Not yet priced; expected to be small |
| PDF ingestion | Run by hand on your computer | None |

### Why ingestion stays off Lambda

It needs `docling` and `torch`, runs long, and happens rarely. Running it locally with `EMBEDDING_PROVIDER=bge_m3` is free, and those vectors are compatible with hosted bge-m3.

## What must change in the code

The app can't run on Lambda as it is today.

1. **Restore `backend/app/models/`.** It isn't in git, so the backend can't start. This blocks everything else.
2. **Replace the chat WebSocket.** Lambda has no long-lived server process to hold it. Use:
   - `POST` to start an answer, returning a `message_id`
   - `GET` to stream that message's events, starting after a given stream ID

   Reconnecting is the same `GET`, so Replay-then-Tail carries over. Python needs the Lambda Web Adapter to stream [8].
3. **Move answer generation to the worker function.** Today `asyncio.create_task` runs it after the socket is set up. Lambda can freeze once a response ends, which would cut the answer off. The API should invoke the worker asynchronously, with automatic retries set to 0 so tokens aren't published twice.
4. **Stop needing a Prefect server for chat.** Call the pipeline steps directly in production and keep Prefect for local use and ingestion. This departs from the rule in `.claude/rules/backend.md` that RAG queries run as Prefect flows, so it needs explicit agreement.
5. **Move PDFs to S3.** `/documents/{id}/file` reads a local path. It should return a signed link instead.
6. **Create database schemas at deploy time, not startup.** Every start currently runs schema setup in Postgres and Neo4j, and a paused Neo4j would stop the app from starting.
7. **Update the Gemini model.** `.env.example` recommends `gemini-2.5-flash`, whose listed shutdown date was December 1, 2026. The listed replacement is `gemini-3.5-flash-lite`, which replaces the `thinking_budget` option our client sets [9].
8. **Use fewer Redis commands.** Each token costs two (`XADD` and `EXPIRE`), plus reads. A 500-token answer could use about 1,500 commands, or roughly 330 answers a month on the free plan. Set the expiry once and publish tokens in small groups. Connect over TCP: Upstash's REST API doesn't support blocking stream reads [10].
9. **Use small database connection pools.** The current pool is 10 plus 20 overflow per process. Use Neon's pooled address, and check that `asyncpg` prepared statements work through it.

## Access and security

**The API has no login today.** Anyone with the URL could spend model credit, delete documents, or ask the server to ingest any file path it can read. Before anything is reachable:

- Require sign-in on every route except `/health`. *Proposed:* one shared passcode exchanged for a signed session cookie; Cognito if people need their own accounts.
- Turn off the ingest and delete routes in production.
- Keep the PDF bucket private.
- Keep keys in SSM Parameter Store, not in the repo or image.
- Limit Lambda concurrency, cap spending at the LLM provider, and set an AWS budget alert.
- Return generic errors. `/api/v1/health/db` and the chat stream currently expose raw error text.

**Copyright:** the Ashram site says its texts are for personal use only and prohibits unauthorised distribution, including electronic [11]. Keep the app private, and ask the Trust before sharing it widely or serving the PDFs publicly.

## Known trade-offs

- **Weaker exact-word search.** Hosted bge-m3 gives no sparse vectors, so the keyword channel switches off. This matters most for Sanskrit terms and exact quotations. Postgres full-text search could replace it later.
- **The graph can go to sleep.** Reads don't count as activity on AuraDB Free, so a scheduled write every two days is needed. After 30 days paused, the data is deleted [5]. Answers still work without the graph, but lose its results.
- **Slow first request.** Lambda and Neon both need to wake up. The delay hasn't been measured.
- **Large image.** The chat dependencies came to about 450 MB in a rough install, too big for a normal Lambda zip but fine as a container image.

### Will the corpus fit?

- **Postgres: unknown, and the biggest risk to $0.** Each chunk needs about 4 KB for its vector, plus text and index space. At a guessed 10–15 KB per chunk, 1 GB holds roughly 65,000–100,000 chunks. Measure with a few real volumes first.
- **Neo4j: probably.** Ingestion only reads the first 50 chunks of each document for the graph.

## Alternative: one small server

Run the existing Docker Compose setup on a Lightsail server with hosted models and the same free databases.

| | Lambda | Small server |
|---|---|---|
| Monthly cost before models | About $0 | $12 for 2 GB, $24 for 4 GB [12] |
| Code changes | Items 1–9 | Items 1 and 7, plus security |
| WebSockets and Prefect | Must be replaced | Work as they are |
| Maintenance | Little | OS updates, restarts, backups |

**Recommendation:** choose Lambda if near-zero cost matters most. Choose the server if getting online quickly matters more, because it avoids rewriting chat streaming. 2 GB is untested and may be tight with Prefect on the same machine.

## Delivery plan

1. **App runs from a clean clone:** models folder restored, CI green.
2. **Size check:** ingest 3 volumes (prose, poetry, French or Sanskrit) and measure storage.
3. **Safe to expose:** sign-in, spending limits, admin routes off.
4. **Lambda changes:** items 2–6, 8 and 9, tested locally.
5. **First deployment:** infrastructure as code (*proposed:* AWS SAM), GitHub Actions deploying from `main` through OIDC, with no stored AWS keys.
6. **Full corpus:** ingest the rest, then add the AuraDB keep-alive.

## Done when

- A signed-in user gets a streamed, cited answer, and can open the cited PDF page.
- Dropping the connection mid-answer and reconnecting shows every token exactly once.
- Requests without sign-in are refused.
- With Neo4j paused, chat still answers.
- A bad deployment can be rolled back to the previous image.
- A month of normal use stays within the agreed budget.

## Open questions

1. What is the most you'd pay per month, including models?
2. Who will use it, and roughly how many questions a day?
3. Lambda with a chat rewrite, or a $12–24 server sooner?
4. Is losing exact-word search acceptable at first?
5. Is Prefect worth keeping outside local development?
6. Do you need the whole corpus at launch, or a few volumes?
7. Has the corpus already been ingested anywhere? If so, how large is that database?
8. Which AWS region, and is Neon available nearby?
9. Will the app stay private, or do you need the Trust's permission?

## Sources

1. [AWS Lambda pricing](https://aws.amazon.com/lambda/pricing/)
2. [Neon Free plan limits](https://neon.com/faqs/free-plan-limits-and-quotas)
3. [Neon and pgvector](https://neon.com/faqs/postgres-databases-vector-embeddings-scale-to-zero)
4. [Neo4j Aura quotas](https://neo4j.com/docs/aura/quotas-and-limits/)
5. [AuraDB Free pausing](https://support.neo4j.com/s/article/4406830696083-Why-is-my-AuraDB-Free-Instance-Paused), [instance actions](https://neo4j.com/docs/aura/managing-instances/instance-actions/)
6. [Upstash Redis pricing](https://upstash.com/pricing/redis)
7. [bge-m3 on LLM Gateway](https://llmgateway.io/models/bge-m3/deepinfra)
8. [Lambda response streaming](https://docs.aws.amazon.com/lambda/latest/dg/configuration-response-streaming.html)
9. [Gemini deprecations](https://ai.google.dev/gemini-api/docs/deprecations)
10. [Upstash REST API](https://upstash.com/docs/redis/features/restapi)
11. [Ashram site, The Mother's writings](https://sriaurobindoashram.org/mother/writings.php)
12. [Lightsail bundles](https://docs.aws.amazon.com/lightsail/latest/userguide/amazon-lightsail-bundles.html)
