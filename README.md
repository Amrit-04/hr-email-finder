# HR Email Finder

A local-first, privacy-respecting research dashboard for job seekers to discover publicly available professional email addresses, Talent Acquisition contacts, and hiring managers — with transparent source attribution, DNS/MX validation, and deterministic evidence-based confidence scoring.

## Features

- **Two Discovery Workflows**
  - **Find Person Email**: Search by recruiter/hiring manager name + company (e.g., *Deepshikha Gupta* at *Thales*).
  - **Discover Company Recruiters**: Search by company name (e.g., *IBM*, *EXL*, *Adani*, *Thales*) to find HR/Talent Acquisition professionals and official recruiting inboxes (`careers@`, `jobs@`, `talent@`), prioritizing India teams while supporting global companies.
- **Pluggable Search Architecture**: Built around an abstract `SearchProvider` with **FreeLLMAPI** (`GET /v1/search/engines`, `POST /v1/search`, optional OpenAI-compatible structured extraction, and optional Gemini Google Search grounding).
- **Works With or Without an LLM**: Deterministic regex/de-obfuscation extraction, HTML `mailto:` parsing, corporate pattern detection, DNS/MX validation, and confidence scoring all operate independently without requiring an LLM.
- **Strict Anti-Fabrication Policy**:
  - Publicly listed addresses are labeled `Publicly Found`.
  - Pattern-inferred candidates (derived strictly from independently sourced domain examples) are labeled `Pattern Inferred` with capped scores and cited examples.
  - Emails are never fabricated when no supporting public evidence exists.
- **Evidence & Outreach Tracking**: Dark graphite SaaS dashboard (`Overview`, `Find Contacts`, `Saved Contacts`, `Search History`, `Settings`) backed by local SQLite with versioned migrations, search response caching, CSV export, and outreach notes/follow-ups.

## Quick Start

```bash
git clone https://github.com/Amrit-04/hr-email-finder.git
cd hr-email-finder
python -m venv .venv
.venv\Scripts\activate
pip install -e ".[dev]"
copy .env.example .env
python -m hr_email_finder
```

On macOS/Linux, activate the virtual environment with `source .venv/bin/activate` and use `cp .env.example .env`.

Open the dashboard at: **http://127.0.0.1:8787**

## Running with Docker (Optional)

If you prefer an isolated container instead of a local Python virtual environment:

```bash
docker compose up -d --build
```

Then open **http://127.0.0.1:8787**.

- Your SQLite database is persisted in `./data/hr_email_finder.db`.
- The container binds `127.0.0.1:8787:8787` so it remains local-only.
- By default, `docker-compose.yml` points `FREELLMAPI_BASE_URL` to `http://host.docker.internal:3001` so the container can reach FreeLLMAPI running on your host machine. To override this for another container/host, set `DOCKER_FREELLMAPI_BASE_URL` in `.env` or change the URL in **Settings**.
- Stop the container anytime with `docker compose down`.

## Configuring FreeLLMAPI

1. Start your local [FreeLLMAPI](https://github.com/emmgmm/FreeLLMAPI) gateway (default `http://127.0.0.1:3001`).
2. Add at least one free-tier web search engine key (such as Tavily, Brave Search, or Exa) in FreeLLMAPI's dashboard so `GET /v1/search/engines` reports an available engine.
3. Set your FreeLLMAPI settings in `.env` or in the **Settings** tab of the dashboard:
   - `FREELLMAPI_BASE_URL=http://127.0.0.1:3001`
   - `FREELLMAPI_API_KEY=your-freellmapi-key`
   - `FREELLMAPI_MODEL=gemini-2.5-flash`

### Running Without FreeLLMAPI or Without an LLM

- **Without an LLM**: Leave `HR_FINDER_ENABLE_LLM_EXTRACTION=false` (or omit chat model keys). All search parsing, email extraction, pattern inference, DNS/MX checks, and confidence scoring run deterministically.
- **Without FreeLLMAPI running**: The application starts normally at `http://127.0.0.1:8787`, lets you inspect saved contacts, search history, settings, and load clearly labeled `[DEMO]` sample records from **Overview** to explore the interface.

## Responsible Use & Security

- Binds to `127.0.0.1` by default; API keys are stored locally and never exposed to browser JavaScript.
- Collects only publicly available professional contact details and respects `robots.txt` and per-host rate limits.
- Never scrapes authenticated pages, never bypasses CAPTCHAs, never sends verification probe emails, and excludes personal webmail domains (`gmail.com`, `yahoo.com`, etc.).
- Treats all retrieved web snippets as untrusted data during optional LLM extraction.

## Development & Testing

```bash
pytest -v
ruff check src tests
mypy src
```

All tests mock external search and DNS calls and run completely offline without paid APIs.
