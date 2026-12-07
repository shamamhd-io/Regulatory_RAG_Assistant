# Regulatory RAG Assistant (RBI + SEBI)

A local-first research assistant for discovering RBI and SEBI regulatory material,
retrieving cited passages, and flagging sample internal policies for human review.
It is a research aid, not legal advice or a compliance determination.

RSS discovery does **not** establish current legal effect. Newly ingested documents
remain `unknown`; default question answering uses only manually reviewed `active`
documents. Lifecycle language detected in a document is a review signal only.

## Features

- Official RBI and SEBI RSS polling, with conservative SEBI circular URL filtering
  and source-URL deduplication.
- Official-domain PDF/HTML downloads, including PDF attachments embedded in SEBI
  circular pages, bounded by `MAX_DOCUMENT_BYTES`.
- PDF/HTML/text parsing, paragraph chunking, BGE embeddings, and Qdrant plus
  PostgreSQL persistence. SQLite/hash embeddings are available for lightweight local
  development.
- Hybrid dense and lexical retrieval, publication/effective-date filtering,
  active-status filtering, BGE cross-encoder reranking, and paragraph citations.
- Ollama-grounded responses with a source-extractive fallback, no-evidence abstention,
  and clear warnings for unverified/non-active source status.
- Deterministic extraction of the indexed RBI CRR/SLR penal-interest table.
- Ten fictional sample bank policies and potential-impact matches for human review.
- FastAPI, Streamlit, lifecycle-review endpoint, Docker health checks, and Ragas
  evaluation with explicit finite heuristic fallback metrics.

## Architecture

```mermaid
flowchart LR
    RSS["RBI / SEBI RSS"] --> ING["Poll, filter, deduplicate"]
    ING --> FETCH["Official PDF / HTML download"]
    FETCH --> PARSE["Parse, clean, paragraph chunk"]
    PARSE --> EMBED["BGE embeddings"]
    EMBED --> SQL["PostgreSQL metadata + chunks"]
    EMBED --> QD["Qdrant vectors"]
    SQL --> RET["Hybrid search + status/date filters"]
    QD --> RET
    RET --> RANK["BGE reranker"]
    RANK --> GEN["Ollama answer + citations"]
    SQL --> POLICY["Potential policy impact"]
    GEN --> API["FastAPI"]
    POLICY --> API
    API --> UI["Streamlit dashboard"]
    API --> EVAL["Ragas / fallback evaluation"]
```

## Project structure

```text
Regulatory_RAG_Assistant/
├── app/
│   ├── alerts/
│   ├── api/
│   ├── generation/
│   ├── ingestion/
│   ├── processing/
│   ├── retrieval/
│   ├── config.py
│   ├── database.py
│   └── models.py
├── data/
│   ├── policies/       # Ten fictional sample bank policies
│   └── raw/            # Downloaded sources; excluded from Git
├── dashboard/
├── eval/
├── tests/
├── docker-compose.yml
├── Dockerfile
├── requirements-api.txt
├── requirements.txt
└── run.py
```

Python 3.12 is required. The Docker API image installs CPU-only PyTorch and pins
`qdrant-client==1.12.1` for the Qdrant `v1.12.4` server.

## macOS setup: local development

Install Python 3.12. The local demo uses SQLite, hash embeddings, and extractive
answers; it does not require Docker, Ollama, or downloaded BGE weights.

```bash
cd Regulatory_RAG_Assistant
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
cp .env.example .env
```

Start the API and dashboard in separate terminals:

```bash
source .venv/bin/activate
python run.py api
```

```bash
source .venv/bin/activate
streamlit run dashboard/streamlit_app.py
```

Open [http://localhost:8501](http://localhost:8501) for the dashboard and
[http://localhost:8000/docs](http://localhost:8000/docs) for Swagger UI.
The first request initializes the local SQLite schema.

Index a local PDF, HTML, or text file (it remains `unknown` by default):

```bash
python run.py index path/to/circular.pdf \
  --authority RBI \
  --title "Circular title"
```

## Full Docker stack

Install and start Docker Desktop first. Create `.env` from `.env.example` and set a
local URL-safe `POSTGRES_PASSWORD`. Do not change credentials on an already
initialized PostgreSQL volume unless you also deliberately rotate the database
credential.

```bash
cp .env.example .env
# Edit .env and replace POSTGRES_PASSWORD with a local URL-safe password.
docker compose config -q
docker compose up -d --build
docker compose ps
```

The Compose stack binds its ports to loopback and starts PostgreSQL, Qdrant, Ollama,
the API, and dashboard. Pull the local Ollama models once:

```bash
docker compose exec ollama ollama pull llama3.2
docker compose exec ollama ollama pull nomic-embed-text
docker compose ps
```

The first BGE embedding/reranking request downloads its model weights and may take
time and memory. Inspect service logs with `docker compose logs -f api` or
`docker compose logs -f ollama`. The Compose API uses PostgreSQL, Qdrant, BGE, and
Ollama; the host `.env` defaults are for the SQLite demo.

Verify health:

```bash
curl -fsS http://localhost:8000/health
curl -fsS http://localhost:8501/_stcore/health
docker compose ps
```

Poll official feeds after the services and models are ready:

```bash
docker compose exec api python run.py poll
```

The API also exposes `POST /ingest/poll`, available as the dashboard's RSS control.
Ingestion can download official source files into `data/raw/`; that directory is
excluded from Git.

## Environment configuration

Copy `.env.example` to `.env`. `.env` is ignored by Git and must never contain a
committed credential. Common settings:

| Variable | Local default / purpose |
|---|---|
| `DATABASE_URL` | SQLite URL for local mode; Compose overrides it with PostgreSQL |
| `POSTGRES_PASSWORD` | Required by Compose; choose a local URL-safe value |
| `QDRANT_URL` | `http://localhost:6333` locally; Compose uses `http://qdrant:6333` |
| `OLLAMA_BASE_URL` | `http://localhost:11434` locally; Compose uses `http://ollama:11434` |
| `OLLAMA_MODEL` | Local chat model, default `llama3.2` |
| `RAGAS_EMBEDDING_MODEL` | Ollama evaluation embedding model, default `nomic-embed-text` |
| `EMBEDDING_BACKEND` | `hash` for local demo; Compose sets `bge` |
| `EMBEDDING_MODEL` | `BAAI/bge-small-en-v1.5` |
| `RERANKER_MODEL` | `BAAI/bge-reranker-base` |
| `RAGAS_API_BASE_URL` | API URL used by evaluation, default `http://localhost:8000` |
| `MAX_DOCUMENT_BYTES` | Download size bound, default 25 MB |

`docker compose down` preserves named database/vector/model volumes. Do not use
`docker compose down -v` unless you intend to delete that data.

## API examples

List documents:

```bash
curl -fsS http://localhost:8000/documents
```

Ask a question (the default only includes manually reviewed active documents):

```bash
curl -fsS http://localhost:8000/ask \
  -H 'Content-Type: application/json' \
  -d '{"question":"What are the revised penal-interest rates on CRR and SLR shortfalls?"}'
```

For historical research, `include_non_active` may be explicitly enabled. Returned
citation status remains visible and an unverified status is called out:

```bash
curl -fsS http://localhost:8000/ask \
  -H 'Content-Type: application/json' \
  -d '{"question":"What controls are in the SEBI BCP and DR circular?","include_non_active":true}'
```

Manually record lifecycle status only after reviewing authoritative evidence:

```bash
curl -fsS -X PATCH http://localhost:8000/documents/DOCUMENT_ID/status \
  -H 'Content-Type: application/json' \
  -d '{"status":"active","note":"Reviewed against the official source","effective_date":"2026-01-01"}'
```

Routes:

- `GET /health`
- `GET /documents`
- `GET /policies`
- `POST /ingest/poll`
- `POST /ask`
- `PATCH /documents/{document_id}/status`
- `GET /documents/{document_id}/policy-impact`

Policy impact scores are keyword-based triage signals. They are possible review areas,
not findings of breach, non-compliance, or legal effect. The ten sample policies are
fictional.

## Tests and evaluation

Run tests and syntax checks from the workspace root:

```bash
python -m pytest -q
python -m compileall -q app dashboard eval run.py tests
docker compose config -q
```

Evaluation queries the running API (including explicitly labeled unknown-status
sources) and writes finite retrieval/grounding checks to `eval/results.json`:

```bash
python -m eval.run_ragas
```

The local Ollama judge was observed to stop under resource pressure during Ragas
evaluation, so the safe default is the deterministic fallback. To opt in to Ragas
faithfulness and answer-relevancy scoring with `llama3.2` and `nomic-embed-text`:

```bash
RAGAS_ENABLE_LLM_JUDGE=true python -m eval.run_ragas
```

The judge uses one worker and a 600-second task timeout. If Ragas returns
missing/non-finite values or errors, those scores are not reported as successful;
finite heuristic checks are saved instead:
retrieval coverage, lexical answer/context overlap, no-evidence abstention, and
unverified-status warning rate. These checks are diagnostic heuristics, not
legal-correctness or compliance metrics. Evaluation requires a healthy API, an
indexed corpus, and local Ollama models.

## Limitations and troubleshooting

- An empty active-only answer can be correct: discovered documents start `unknown`.
  Review an official source before manually changing status.
- RSS is discovery, not a complete historical archive or proof of current legal
  effect. Amendment/repeal language is recorded as a review signal, not applied as a
  legal conclusion.
- Answers are grounded only in retrieved excerpts; no evidence should yield an
  explicit “Not found” response. Always inspect the official citation.
- The policy matcher is a lexical triage heuristic and may need a human to assess
  context. It never asserts non-compliance.
- If PostgreSQL or Qdrant is unhealthy, check `docker compose ps` and
  `docker compose logs postgres qdrant`. Keep existing volumes intact when restarting.
- If answers fall back to excerpts, confirm the Ollama model is installed and the
  API's `OLLAMA_BASE_URL` is reachable.
- If the dashboard cannot reach the API, verify `API_URL` (`http://api:8000` in
  Compose; `http://localhost:8000` when run on the host).
- If ingestion returns failures, inspect the per-document error and verify network
  access to official RBI/SEBI HTTPS hosts. SEBI pages without an official PDF may
  expose only their available HTML text.
- No license file is included. Choose and document a license before public
  redistribution.
- The API has no authentication; the supplied host and Compose commands bind to
  loopback for local use. Do not expose it to a shared or public network without
  adding authentication, authorization, and transport protection.
