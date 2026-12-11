# SiftBase

[![tests](https://github.com/SaTyAbHr2005/SiftBase/actions/workflows/tests.yml/badge.svg)](https://github.com/SaTyAbHr2005/SiftBase/actions/workflows/tests.yml)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

SiftBase is a desktop app that answers questions about your own documents and shows which pages each answer came from. Point it at a folder of PDF, Word, PowerPoint, Excel, image or text files and it indexes them on your PC. When you ask a question, it searches the pages, checks each candidate passage against the question, writes an answer that cites its sources, and then checks every claim against the exact source text. Claims it can't back up are removed, and it tells you what it couldn't find.

Indexing, search and ranking run on your PC. Only the reading and writing steps call a model, and by default those calls go to free providers that keep none of your text: Cloudflare Workers AI and Groq.

## Download

On Windows, download `SiftBase-Setup-0.1.0.exe` from [the latest release](https://github.com/SaTyAbHr2005/SiftBase/releases/latest) and run it. It bundles its own Python and search models, so you don't need to install anything else. The installer isn't code-signed, so Windows SmartScreen warns you the first time. Choose "More info", then "Run anyway".

On macOS and Linux, run it from source (see below).

## First run

SiftBase needs two free API keys. It asks for them the first time it starts and stores them encrypted under your user account.

| Key | Where to get it | What it's used for |
|---|---|---|
| Cloudflare account ID and API token | [dash.cloudflare.com](https://dash.cloudflare.com). Your account ID is on the dashboard. Create a token with the "Workers AI" permission. | Planning, checking sources and writing answers (`@cf/google/gemma-4-26b-a4b-it`) |
| Groq API key | [console.groq.com/keys](https://console.groq.com/keys) | Backup when Cloudflare is busy |

Then:

1. Index a folder of documents. Big collections take a while: 35 PDFs with 6,970 pages took 18 minutes on a 16-thread PC. The index stays on your disk, so you only build it once.
2. Ask a question. The app shows each step as it runs (planning, page search, passage checks, writing, claim checks), and every line of the answer cites its document and page.

In Settings you can move the data folder, allow other providers for public documents, or set a paid model as the writer if you have one. The free models stay on as the backup.

## What to expect

Most answers take between 30 seconds and 3 minutes. Broad questions take longest because more passages get checked.

Cloudflare's free tier allows 10,000 "neurons" a day, enough for about 30 answers. When they run out, SiftBase tells you, and you can try again later.

SiftBase leaves out anything it can't cite, so its answers are accurate more often than they are complete. Here is how it scored on a fixed set of 8 test questions, judged against reference answers by a separate model:

| Run | Answer precision | Answer recall | Notes |
|---|---|---|---|
| Best single run (`run_fix4`) | 72.5% | 32.2% | Written mostly by `qwen3-30b`, which Cloudflare retired on 2026-11-20 |
| Best average over two runs (`run_figures_a` and `_b`) | 63.7% | 31.3% | Same retired model |
| Best precision on the current free model (`run_gemma_b`) | 68.9% | 22.9% | `gemma-4-26b` |
| Best recall on the current free model (`run_main_c`) | 57.6% | 40.5% | `gemma-4-26b`, close to the code on `main` today; one run |

Precision is the share of points in SiftBase's answer that the reference answer also makes. Recall is the share of the reference answer's points that SiftBase's answer covers. Recall is low because the reference answers often combine many passages, and SiftBase drops anything it can't cite. Two runs of the same code can differ by up to 26 points, so judge it by the average of several runs. [The project guide](docs/PROJECT.md) lists every measured run.

If you ask whether a single report is consistent ("are there any inconsistencies in this report?"), SiftBase also checks the report's figures against each other across all its pages: the same figure stated in several places, values that don't match, and columns or totals that don't add up. Each finding cites its pages. It can't apply accounting rules, such as recomputing financial ratios.

## Privacy

By default (`KB_PRIVATE` on), document text goes only to Cloudflare Workers AI and Groq. Cloudflare keeps none of it and doesn't train on it. Groq keeps none of it by default; you can also turn off its abuse logging in Groq's Data Controls. Other providers (OpenRouter, Gemini) may log or train on what they receive, so SiftBase uses them only if you allow it in Settings. Only allow that for public documents. Your files and your index stay on your PC.

## Run from source

You need Python 3.10 to 3.12 (the OCR package doesn't support 3.13 yet) and Node 22 or later.

```bash
python -m venv .venv
.venv/bin/python -m pip install -r requirements.txt   # Windows: .venv\Scripts\python
cd desktop
npm install
npm start
```

The app starts its local API on 127.0.0.1 with a new key each launch and stops it when you quit. If `python` on your PATH isn't the environment above, set `SIFTBASE_PYTHON` to its path. You can also put your keys in a `.env` file in the repo root (see `.env.example`). Never commit that file.

## Build the Windows installer

```bash
cd desktop
npm run build:backend
npm run dist
```

`build:backend` runs on Windows with Python 3.10. It puts the official embeddable Python 3.10.11, the pinned packages, the SiftBase code and the local search models into `desktop/build/backend` (about 635 MB). `dist` writes `desktop/dist/SiftBase-Setup-0.1.0.exe` (about 430 MB).

## For developers

The app is a thin layer over a local HTTP API that you can also use on its own:

```bash
.venv/bin/python -m scripts.serve --env-file .env --host 127.0.0.1 --port 8000
.venv/bin/python -m scripts.index_local --src /path/to/documents --collection demo
.venv/bin/python scripts/check_llm.py    # one small call to each provider, to test your keys
```

`POST /index` takes a multipart `file` (a ZIP of documents) and a `collection_name`. `POST /query` takes `{"collection_name":"demo","query":"..."}` and returns the answer, the source passages with their pages, and a trace of all ten steps. Each step can also be logged to Langfuse if you set Langfuse keys, but that's optional.

| Variable | Default | What it does |
|---|---|---|
| `KB_PRIVATE` | on | Sends document text only to providers that keep none of it (see Privacy) |
| `KB_LLM_PROVIDERS` | `cloudflare,groq` | Order of providers, optionally with models, for example `cloudflare,groq:openai/gpt-oss-20b` |
| `KB_WRITER_PROVIDERS` | same as above | A separate order for the answer writer |
| `KB_REQUIRE_LANGFUSE` | `1` for the server, `0` in the app | Refuses queries when Langfuse tracing isn't available |
| `KB_API_KEYS` | none | Requires a key on every API request (`X-API-Key` or `Authorization: Bearer`) |

Tests:

```bash
.venv/bin/python -m pytest -q        # 463 tests; every model call is stubbed
cd desktop && node --test            # desktop app tests
```

[docs/PROJECT.md](docs/PROJECT.md) covers the code layout, the ten pipeline steps, every measured run, known risks and next steps. An older web version of SiftBase lives on the [`legacy-web`](https://github.com/SaTyAbHr2005/SiftBase/tree/legacy-web) branch, which is no longer maintained.

## License

SiftBase's own code is under the [MIT](LICENSE) licence.

Some dependencies have their own terms. PDF reading uses PyMuPDF (`pymupdf`, `pymupdf4llm`, `pymupdf-layout` in `requirements.txt`), which is available under the AGPL or a paid commercial licence from Artifex. The Windows installer bundles it, so anyone who redistributes SiftBase or offers it as a service should check what the AGPL requires of them. The app's fonts are under the SIL Open Font License, with the licence texts in `desktop/renderer/fonts/`.
