# WebSignal Intelligence

Scans a public website, detects real technical / SEO / performance / UX / conversion / technology signals, and turns them into
**evidence-backed commercial opportunities** a freelancer or agency could offer. Evidence first, AI second.

* Every finding is produced by deterministic code from observed HTML, headers and browser measurements. **AI never creates findings or scores.**
* Opportunity scores (0-100) use a transparent formula. They rate evidence quality and service fit, **not** purchase likelihood.
* Each opportunity separates: *confirmed technical problem* → *inferred business implication* → *potential commercial opportunity* → *purchasing intent (always "unverified")*.
* Works fully without Ollama. With Ollama you additionally get grouped problems, plain-language interpretation and outreach suggestions.

## What's new in 1.1

* **Issues shown on the site itself**: the *On the site* tab shows desktop and mobile screenshots with numbered boxes on the exact elements behind findings
  (images without alt, unlabeled form fields, broken links, generic CTAs, tiny tap targets, mobile overflow...). Each marker links to its finding and shows the HTML snippet.
* **Feature ideas for each site**: a business-type guess (with matched keywords), an inventory of which features were/weren't detected (booking, FAQ, reviews, WhatsApp, map...),
  rule-based suggestions, and **AI-tailored ideas from Ollama** based on the site's own headings and navigation. Ideas already present on the site are removed, claims about revenue/intent are stripped, and they are always labelled "ideas, not findings".
* **Wider detection**: mixed content, cookie flags, server version banners, soft-404s, www/non-www duplicates, favicon, accessibility names, tap-target size, CTA below the fold, privacy link near email forms, legacy image formats, embedded form tools.
* **Workability**: *Since the previous scan* comparison (fixed / new / worse), cancel a running scan, choose 5/10/20 pages per scan, element snippets inside each finding's evidence.
* Reports saved by 1.0 still open (new sections simply show as empty).

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
playwright install chromium                              # optional: browser analysis (JS rendering, mobile check, timing)
cp .env.example .env                                     # Windows: copy .env.example .env
python scripts/check_setup.py                            # shows what is available and what is missing
python run.py                                            # open http://127.0.0.1:8000
```

Then open the dashboard → **New scan** → enter a public URL.

### Try it without scanning anyone's site
```bash
# terminal 1: set ALLOW_PRIVATE_NETWORKS=true in .env (local testing only!), then
python scripts/serve_demo_site.py        # a small real-estate demo site on http://127.0.0.1:9100
# terminal 2
python run.py                            # scan http://127.0.0.1:9100/
```
Set `ALLOW_PRIVATE_NETWORKS` back to `false` afterwards. It disables the SSRF protection and must never be enabled on a server.

## AI with Ollama

```bash
ollama serve
ollama list                       # see what you have installed
ollama pull qwen3.5:4b            # or any model; the tag in .env must exist on your machine
```
`.env`: `AI_PROVIDER=ollama_local`, `OLLAMA_BASE_URL=http://localhost:11434`, `OLLAMA_MODEL=<tag from ollama list>`.
The dashboard sidebar and `python scripts/check_setup.py` show whether the model is reachable and installed, with setup steps if not.
If a scan finished while Ollama was off, open its report → **AI analysis** → *Run AI analysis again*.

Other providers: `AI_PROVIDER=ollama_cloud` (+ `OLLAMA_API_KEY`) or `AI_PROVIDER=none`. To add another provider, implement
`AIProvider` in `app/ai/base.py` (`status()` and `generate_json()`) and register it in `app/ai/service.py:get_provider`.

AI safeguards: only compact scanner findings are sent (never raw pages); website text is sanitised and passed as JSON data under a system prompt that
declares it untrusted; output is forced to a JSON schema and validated with Pydantic (one repair retry); unknown signal/opportunity ids are dropped;
sentences with buying-intent claims, traffic/ranking claims, or numbers not present in the scan data are removed and listed in the UI.

## How it works

```
URL → SSRF validation → robots.txt + sitemap → prioritised crawl (≤10 pages) → link & resource checks → optional browser pass
    → analyzers (technology, technical, seo, performance, ux/conversion) → signals (deduplicated, numbered, with evidence)
    → opportunity rules (each signal type maps to exactly one service) → deterministic scoring → report (15 sections, saved to DB)
    → optional AI interpretation (validated) → dashboard / JSON / PDF
```

**Score** = 30% problem severity + 30% evidence confidence + 25% service relevance + 15% scope of impact. Each dimension's calculation is shown under
"How this score was calculated" on every opportunity (formulas in `app/intelligence/scoring.py`).
Tiers: 80-100 high-priority, 60-79 good, 40-59 moderate, 0-39 low.

## Security

* **SSRF**: only http/https; credentials in URLs rejected; hostname resolved and every IP checked (loopback, private, link-local, reserved, multicast, IPv4-mapped IPv6, 169.254.x.x metadata, decimal/hex IP tricks).
  Every redirect hop is re-validated, and the connection is **pinned to the validated IP** (Host header + SNI keep the real name) so DNS cannot change between check and connect.
* **Browser**: every navigation and sub-resource request goes through the same guard (non-http schemes and internal hosts are aborted). Residual risk: Chromium does its own DNS, so a
  DNS-rebinding attacker could still race the browser; for a public deployment run the scanner in a network-isolated container/VM with egress filtering.
* Respects robots.txt (and Crawl-delay), never bypasses auth/CAPTCHA/bot protection (403/429 are not reported as "broken").
* Limits: page count/depth, timeouts, retries, per-request rate delay, max response size (streamed), max redirects, concurrent scans.
* No authentication is built in: **do not expose it to the internet as-is.** Add auth (API key/JWT) and run behind a reverse proxy first.
* Lighthouse (optional, `ENABLE_LIGHTHOUSE=true`, needs the `lighthouse` CLI) is run by an external process that does its own networking; keep it off for untrusted use.

## Tests

```bash
pytest -q        # 180+ tests; no external network needed
```
Covers URL security, fetcher (timeouts, redirects, size limits), crawler (robots, sitemap, page limit), every analyzer, signal integrity, opportunity mapping, scoring,
Ollama provider against a fake Ollama server (valid, malformed, schema-violating, unavailable, injected output), and end-to-end API workflows against locally hosted sites
(unavailable, robots-blocked, no sitemap, one page, redirects, large pages, prompt-injection site, restart recovery). The real-browser test runs only when Chromium is installed.

## API (docs at /docs)

`POST /api/scans` · `GET /api/scans` · `GET /api/scans/{id}` · `/report` · `/report.json` · `/report.pdf` · `/logs` · `/pages` · `POST /api/scans/{id}/ai` · `DELETE /api/scans/{id}` · `GET /api/stats` · `GET /api/ai/status` · `GET /api/health`

## Known limitations (MVP)

* Pages are fetched sequentially (polite by design); one URL per scan; up to 10 pages by default.
* Heuristics (CTA wording, booking relevance, thin content) are labelled "possible recommendation" and carry lower confidence/score weight.
* Technology detection uses signatures; absence means "not detected", never "absent".
* Core Web Vitals are not measured. HTTP timings are approximate; browser timings are headless-Chromium measurements; only real Lighthouse output is labelled Lighthouse.
* The scan runs in-process (background asyncio task). Scans interrupted by a restart are marked failed. For many users, move to a job queue and PostgreSQL.
* No schema migrations yet (tables are created on start).

## Structure

```
app/  config.py main.py security.py
      crawler/       fetcher.py parser.py discovery.py browser.py engine.py
      analyzers/     technical.py seo.py performance.py ux.py technology.py context.py
      intelligence/  signals.py opportunities.py scoring.py recommendations.py report.py pipeline.py
      ai/            base.py ollama_local.py ollama_cloud.py prompts.py schemas.py service.py
      database/      models.py session.py      services/  scan_service.py pdf_export.py
      api/           routes/ schemas/          templates/ static/   (dashboard: plain HTML/CSS/JS)
tests/  scripts/  run.py  requirements.txt  .env.example
```
