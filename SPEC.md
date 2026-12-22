# paperfinder — Implementation Spec

**Purpose:** take a free-text topic summary, find the research papers that actually match it, and
discard the noise. Hand this file to the implementing agent; everything it needs is here.

**Status:** a working single-file prototype exists at `paperfinder.py` (929 lines, tested end to end
against live APIs). The job below is to refactor it into the package layout in §3 and add the
adaptive policy layer in §5, which the prototype does not have.

**Hard constraint:** legal sources only. No Sci-Hub, no mirror scraping, no paywalled full text.
Discovery runs on open APIs; full text resolves through open-access routes only (Unpaywall, CORE,
Europe PMC, arXiv). This is a design requirement, not a preference — do not add a piracy backend
even behind a flag.

---

## 1. What the tool does

```
topic summary
   -> keyword extraction + flagging        §4
   -> retrieval from open APIs             §6
   -> eligibility filters                  §7
   -> semantic similarity scoring          §8
   -> adaptive policy: derive thresholds   §5   <-- the differentiating piece
   -> outlier removal + dedupe             §9
   -> composite ranking + diversification  §10
   -> ranked JSON + human report           §11
```

The pipeline is linear and deterministic given the same inputs and the same retrieved pool. No LLM
is required anywhere in the default path; an optional hook exists for keyword role classification
(§4.3) but must degrade gracefully to the lexical rules when absent.

---

## 2. Design principles

1. **Measured, not guessed.** Every threshold either comes from a calibrated measurement (recorded
   in §5.4) or from a formula over observable query features. No magic numbers without a comment
   saying where the number came from.
2. **Bounded adaptivity.** Derived metrics are clamped to hard bounds. Adaptive behaviour must never
   be able to produce an absurd threshold. See §5.5.
3. **Auditable.** The result JSON reports every derived parameter and why it took that value. A user
   must be able to see exactly why a paper was dropped.
4. **Degrade, don't crash.** Missing abstracts, missing citation counts, rate-limited sources and an
   absent embedding model all have defined fallbacks.
5. **Reproducible.** `--seed` plus cached raw API responses must reproduce a run byte for byte.

---

## 3. Package layout

```
paperfinder/
├── pyproject.toml
├── README.md
├── SPEC.md                      # this file
├── paperfinder/
│   ├── __init__.py              # exports run(), find()
│   ├── cli.py                   # argparse entry point
│   ├── config.py                # dataclasses: Limits, Weights, Bounds, SourceConfig
│   ├── text.py                  # clean(), tokenize(), stem(), ngrams(), norm_title(), norm_doi()
│   ├── keywords.py              # extract_keyphrases(), flag_keyphrases(), select_anchors()
│   ├── policy.py                # derive_policy()  <-- §5, the core new module
│   ├── embed.py                 # Embedder protocol, Model2VecEmbedder, TfidfEmbedder
│   ├── sources/
│   │   ├── base.py              # Source protocol, Paper dataclass, http helper with retry
│   │   ├── arxiv.py
│   │   ├── europepmc.py
│   │   ├── crossref.py
│   │   ├── doaj.py
│   │   ├── openalex.py          # optional key
│   │   ├── semanticscholar.py   # optional key
│   │   ├── core.py              # optional key
│   │   └── unpaywall.py         # resolver: DOI -> legal OA PDF, email param only
│   ├── filters.py               # eligibility rules §7
│   ├── dedupe.py                # exact + fuzzy duplicate collapse §9
│   ├── rank.py                  # scoring, MMR §10
│   ├── pipeline.py              # orchestration, returns Result
│   └── report.py                # render_text(), to_json()
└── tests/
    ├── test_text.py
    ├── test_keywords.py
    ├── test_policy.py           # table-driven, the most important tests
    ├── test_dedupe.py
    ├── test_pipeline_offline.py # fixture-backed, no network
    └── fixtures/
        ├── pool_bones.json
        ├── pool_gnn.json
        └── pool_broad.json
```

`Paper` is the one shared record type; define it once in `sources/base.py` and import everywhere.

---

## 4. Keyword extraction and flagging

### 4.1 Extraction

From the topic summary, produce candidate phrases of 1–3 tokens. Rules:

- Tokenise with lowercasing, Unicode NFKD, ASCII fold, strip punctuation.
- Drop stopwords (`text.STOPWORDS`) and tokens shorter than 3 chars.
- Generate n-grams only from tokens that were **adjacent in the original text**, allowing at most one
  stopword gap. Do not form bigrams across removed stopwords — the prototype did this and produced
  junk like `duration spaceflight` from "long duration spaceflight".
- Score each candidate: `freq * (1 + 0.5 * (n_tokens - 1))`. Prefer longer, repeated phrases.
- Keep the top 12 candidates, dropping any whose token set is a subset of an already-kept one.

### 4.2 Flags

Each candidate gets a `KeywordFlag` record:

| field | type | meaning |
|---|---|---|
| `phrase` | str | the surface form |
| `tokens` | list[str] | stemmed tokens |
| `rarity` | float 0–1 | corpus-grounded IDF, see §4.4 |
| `role` | enum | `entity`, `method`, `outcome`, `domain`, `intent`, `generic` |
| `weight` | float | contribution to coverage scoring, from role |
| `is_anchor` | bool | see §4.5 |

### 4.3 Role classification

Lexical rules first, in this order, first match wins:

| role | detection | weight |
|---|---|---|
| `intent` | in `INTENT_LEXICON`: review, survey, overview, state of the art, recent, latest, foundational, seminal, historical, benchmark, comparison, tutorial | 0.0 (never matched against papers) |
| `method` | in `METHOD_LEXICON` or ends with `-tion`, `-sis`, `-ing` and is in a known method list: network, model, algorithm, regression, classification, sequencing, spectroscopy, assay, simulation, transformer, embedding | 0.7 |
| `outcome` | in `OUTCOME_LEXICON`: prediction, detection, yield, mortality, accuracy, survival, risk, efficacy, toxicity, loss | 0.8 |
| `domain` | in `DOMAIN_LEXICON`: patient, astronaut, mouse, cell, soil, ocean, student, firm, market | 0.5 |
| `entity` | default for nouns not matched above | 1.0 |
| `generic` | in `GENERIC_LEXICON`: effect, impact, role, study, analysis, approach, factor, change, relationship | 0.2 |

Optional `--role-classifier` hook: a callable `(phrase) -> role | None`. Use it only to override
`entity`/`generic` ambiguity. If it raises or returns `None`, keep the lexical result. The default
build must not require it.

### 4.4 Rarity, and the cold-start problem

Rarity needs a corpus. Two stages:

- **Pre-retrieval (cold start):** estimate rarity from a bundled static frequency table
  (`keywords.FREQ_TABLE`, ~50k English + academic terms with Zipf frequencies, ship as JSON). Rarity
  is `1 - normalised_zipf`. Used only to seed anchors for retrieval.
- **Post-retrieval (authoritative):** once the candidate pool exists, recompute
  `idf(term) = log((1 + N) / (1 + df(term))) + 1` over the pool, then normalise per query to `[0,1]`
  by dividing by the max IDF among the query's candidates. This is what feeds the policy.
- If `N < 10`, keep the cold-start values and set `policy.rarity_source = "static"`.

Rationale: a term that is rare in the retrieved pool is genuinely discriminating for *this* query,
which is what the thresholds need to respond to. A term common across the pool (e.g. `microgravity`
in a microgravity query) carries little discriminating power even though it is rare in general
English.

### 4.5 Anchor selection

Anchors are the phrases a paper must be substantively about. Selection:

1. Exclude `intent` and `generic` roles.
2. Keep candidates with `weight >= 0.7` and `rarity >= median(rarity of remaining candidates)`.
3. Sort by `rarity * weight`, keep at most 5, minimum 1 if any candidate qualifies.
4. If nothing qualifies, anchors are empty and the anchor gate in §5.3 is disabled.

---

## 5. Adaptive policy — the metrics

This is the part that must be built new. **The point: the tool decides its own thresholds from the
keywords it flagged, instead of using fixed constants.** Fixed constants remain only as clamps and
fallbacks.

### 5.1 Inputs

```
n_anchors        int          from §4.5
r_bar            float 0-1    mean rarity of anchors
r_max            float 0-1    max rarity of anchors
sims             array        candidate similarity distribution
intent_flags     set[str]     subset of {review, recency, foundational, historical}
pool_size        int
```

### 5.2 Derived parameters

**Relevance floor (replaces the fixed absolute floor).**
Specific topics should return a tighter set; broad topics a wider one. So the floor is set by a
target retention rate, not a fixed similarity value:

```
target_keep = clamp(0.55 - 0.35 * r_bar, 0.15, 0.60)
floor_target = quantile(sims, 1 - target_keep)
abs_floor    = max(floor_target, NOISE_FLOOR[embedder])
```

`NOISE_FLOOR` is the calibrated per-backend noise level (§5.4): `model2vec: 0.30`, `tfidf: 0.10`.
Worked example: `r_bar = 0.85` gives `target_keep = 0.2525`, keeping roughly the top quarter — a
narrow, specific question. `r_bar = 0.20` gives `0.48`, keeping nearly half — a broad one.

**Robust z cut.** Tighter when the query is specific, because a specific query has less excuse for
near-misses:

```
modz_cut = -(2.5 + 1.0 * r_bar)        # range -2.5 .. -3.5
```

**IQR fence multiplier.** Loosen slightly when the pool is large, since a big pool has naturally
heavier tails:

```
iqr_mult = clamp(1.5 + 0.5 * log10(pool_size / 50), 1.0, 2.5)
```

**Effective similarity cut** — as in the prototype, take the most aggressive of the three:

```
cut = max(iqr_floor, modz_floor, abs_floor)
```

**Anchor coverage gate.** A paper must contain at least a keyword-derived minimum number of anchors
(verbatim, on stemmed tokens, in title+abstract):

```
min_anchor_hits = 1 if n_anchors <= 2 else ceil(0.5 * n_anchors)
```

A paper failing this is dropped regardless of its similarity score. This is the strongest lever the
keywords have, and it is what removes the "matched one generic word" noise. Disable when
`n_anchors == 0`.

**Ranking weights.** Start from `(rel 0.62, impact 0.23, recency 0.15)`, then apply intent
multipliers and renormalise:

| intent flag | effect |
|---|---|
| `foundational` / `historical` | recency `x0.3`, impact `x1.6` |
| `recency` | recency `x1.8`, impact `x0.7` |
| `review` | impact `x1.3` |

Then clamp: relevance weight must stay `>= 0.50` after renormalisation (the prototype showed that
letting recency dominate pushes on-topic-but-older papers out of the top results). If clamping
changes the weights, renormalise the remaining two proportionally.

**Year window.** If the summary contains an explicit year or range (`since 2015`, `2015-2020`,
`last 5 years`, `past decade`), derive `max_age` from it. Otherwise use the configured default (30).
Parse conservatively: only accept a 4-digit year in 1900–2100, or the phrases `last N years` and
`past decade`.

### 5.3 Order of operations

1. Score every eligible candidate for similarity (§8).
2. Recompute rarity over the pool, re-run anchor selection with pool-grounded rarity.
3. Derive the policy from the final anchors and the similarity distribution.
4. Apply the anchor coverage gate, then the similarity cut.
5. Dedupe, then rank.

The gate runs before the similarity cut so that the reported outlier count separates the two causes.

### 5.4 Calibration measurements to record

Ship these as constants with a comment stating the measurement, and add a `--calibrate` script that
reproduces them:

| constant | value | how measured |
|---|---|---|
| `NOISE_FLOOR["model2vec"]` | 0.30 | cosine of clearly off-topic text against a query measures ~0.00; on-topic ~0.70 (measured on three off-topic and two on-topic probes). 0.30 sits between noise and signal. |
| `NOISE_FLOOR["tfidf"]` | 0.10 | same probe method on the TF-IDF backend, whose cosines live on a much smaller scale |
| `DUP_COSINE` | 0.97 | near-duplicate abstracts (preprint vs published) cluster above this; distinct papers in the same subfield sit well below |

### 5.5 Hard bounds — non-negotiable clamps

Every derived value is clamped, and a clamp firing is recorded in diagnostics:

```
target_keep   in [0.15, 0.60]
abs_floor     in [NOISE_FLOOR, 0.75]
modz_cut      in [-4.0, -2.0]
iqr_mult      in [1.0, 2.5]
min_anchor_hits in [0, 3]
W_rel         in [0.50, 0.85]
max_age       in [1, 60]
```

If any input is missing or the pool is smaller than 10, fall back entirely to the documented fixed
defaults and set `policy.mode = "fallback"`. Never let a degenerate distribution (all similarities
identical, MAD = 0) produce a NaN — the prototype's `modified_z` already handles this by falling back
to standard z, then to zeros; port that.

---

## 6. Sources

`Source` protocol in `sources/base.py`:

```python
class Source(Protocol):
    name: str
    requires_key: bool
    def search(self, query: str, limit: int) -> list[Paper]: ...
```

Resolver protocol, separate because it takes a DOI rather than a query:

```python
class Resolver(Protocol):
    name: str
    def resolve(self, doi: str) -> str | None: ...   # returns an OA PDF URL or None
```

| source | key | notes |
|---|---|---|
| arXiv | none | prefer `http://export.arxiv.org`, `search_query` built as AND-ed terms; arXiv rejects long phrases |
| Europe PMC | none | `resultType=core` for abstracts, `citedByCount`, OA full-text URLs |
| Crossref | none | send `mailto` for the polite pool; abstracts arrive as JATS XML, strip tags |
| DOAJ | none | everything returned is open access by definition |
| OpenAlex | free key | best metadata: citation counts, retraction flags, OA locations. `api_key` param. Now effectively key-required for real use |
| Semantic Scholar | free key | 1 RPS with key; keyless pool is congested and rate-limits often |
| CORE | free key | largest OA aggregator, hosts its own PDFs |
| Unpaywall | email param | not a search source; resolver for DOI -> legal OA PDF. Append `?email=`. Reject placeholder domains (the API returns 422) |

Rules for all sources:

- Retry on 429/5xx with linear backoff, max 3 tries, then return `[]` and record the failure in
  diagnostics. A dead source must never fail the run.
- 30s timeout, single `User-Agent` from config with a contact address.
- Never raise from `search()`; return `[]` and log.
- Fetch sources concurrently with a thread pool (the prototype does this; keep it).
- Cache raw responses to `.cache/` keyed by `sha1(source + query + limit)` when `--cache` is set.

---

## 7. Eligibility filters

Applied in this order, each incrementing a counter reported in diagnostics:

1. Empty title — drop.
2. Abstract shorter than `MIN_ABSTRACT_WORDS` (40) — drop. No abstract means no way to judge topical
   fit, and title-only matching is what produces the false positives this tool exists to avoid.
3. Missing or implausible year, or older than `max_age` — drop.
4. Retracted (OpenAlex/S2 flag) — drop.
5. Non-English — drop.
6. Publication type in the non-research set (editorial, erratum, letter, comment, paratext,
   peer-review, dataset, grant) unless the type also contains "article" — drop.
7. `--oa-only` and no known open-access route — drop.

---

## 8. Similarity

- `Embedder` protocol: `encode(texts: list[str]) -> np.ndarray`, L2-normalised rows.
- Default backend `model2vec` (`minishlab/potion-base-8M`) — small, fast, no torch. Import lazily;
  if unavailable, fall back to a NumPy TF-IDF built over the candidate pool, and record
  `embedder: "tfidf"` so the correct noise floor is used.
- Similarity is the **raw cosine clipped at 0**, not rescaled. Clipping is justified because negative
  cosine carried no topical signal in measurement; keeping the native scale is what makes the
  calibrated noise floor meaningful.
- Score `title + ". " + abstract`. Weighting the title more heavily is a possible later improvement;
  do not do it in v1.
- Before combining into the ranking score, min-max normalise similarities **within the retained
  pool**. The prototype's raw cosine spread is roughly 0.55–0.70, so leaving it unnormalised let a
  full-range term like recency silently outweigh relevance.

---

## 9. Outlier removal and dedupe

Order matters. Report counts separately.

1. **Topical outliers** — the combined cut from §5.2. Report how many dropped and which rule bound.
2. **Anchor gate failures** — §5.2, reported separately from similarity failures.
3. **Exact duplicates** — same normalised DOI, or same normalised title. Keep the record with the
   higher `citations / max(1, age)`.
4. **Fuzzy duplicates** — pairwise abstract cosine `>= DUP_COSINE`; keep the higher-impact record.
   O(n²) is fine for pools under a few thousand; note the limit in the docstring.
5. **Impact is winsorised, not removed** — clip `log1p(citations/year)` at the 99th percentile and
   convert to a percentile rank. A paper with 50,000 citations is a landmark, not noise; deleting it
   would be a bug, not a feature. Document this reasoning in the docstring.

---

## 10. Ranking

```
score = (W_rel * sim_norm + W_impact * impact_pct + W_recency * recency) / sum(weights present)
```

- `recency = 0.5 ** (age / 8.0)` — an 8-year half-life, so a decade-old paper retains meaningful
  weight rather than collapsing to zero.
- If `impact_pct` is missing (arXiv and DOAJ supply no citation counts), drop that term and
  renormalise over the remaining weights rather than imputing a value.
- Diversification: MMR with `lambda = 0.78` over the available embeddings, applied only when
  `top < pool_size`. Then restore score ordering for display so the ranking still reads monotonically.
- Every output row reports its score components so a user can see why it ranked where it did.

---

## 11. Output

### 11.1 CLI

```
paperfinder --topic "..."            # or --topic-file
           --top 15
           --sources arxiv,europepmc,crossref,doaj
           --oa-only
           --resolve-pdf              # attach Unpaywall OA links
           --json out.json
           --explain                  # include score components and policy trace
           --max-age 30
           --per-source 60
           --cache / --no-cache
           --serve                    # open results in the default browser (see §11.3)
           --no-browser               # with --serve, print the URL only
           --idle-timeout 1800        # with --serve, seconds idle before auto-stop
           --quiet
```

Exit codes: `0` success, `1` no results after filtering, `2` bad input, `3` all sources failed.

### 11.2 JSON output

```json
{
  "query": {"topic": "...", "retrieval_query": "...", "keyphrases": [...]},
  "policy": {
    "mode": "adaptive | fallback",
    "rarity_source": "pool | static",
    "n_anchors": 3,
    "anchors": ["bone density", "microgravity", "spaceflight"],
    "r_bar": 0.71,
    "target_keep": 0.30,
    "abs_floor": 0.34,
    "modz_cut": -3.21,
    "iqr_mult": 1.55,
    "effective_cut": 0.34,
    "min_anchor_hits": 2,
    "weights": {"relevance": 0.62, "impact": 0.23, "recency": 0.15},
    "max_age": 30,
    "clamps_fired": []
  },
  "papers": [
    {
      "rank": 1,
      "title": "...",
      "year": 2024,
      "venue": "...",
      "doi": "...",
      "url": "...",
      "pdf_url": "...",
      "citations": 9,
      "source": "europepmc",
      "similarity": 0.659,
      "anchor_hits": 3,
      "score": 0.865,
      "components": {"relevance": 0.71, "impact": 0.55, "recency": 0.94}
    }
  ],
  "diagnostics": {
    "sources": {"arxiv": {"returned": 60}, "crossref": {"error": "429"}},
    "filters": {"short_abstract": 22, "too_old": 7},
    "removed": {"topical_outliers": 18, "anchor_gate": 9, "duplicates": 4},
    "after_filters": 87,
    "final": 15,
    "embedder": "model2vec"
  }
}
```

`components` present only with `--explain`. `policy` always present — an adaptive system that cannot
be inspected is not debuggable.

### 11.3 Local viewer (temporary server)

The interactive path. After a run, the CLI starts an **ephemeral loopback HTTP server**, opens the
results page in the user's default browser, and shuts the server down when the user closes it.

**Lifecycle**

1. Bind `127.0.0.1:0` — an OS-assigned port on loopback, never `0.0.0.0`. Port 0 avoids collisions
   with whatever else the user is running; no port configuration is exposed.
2. Generate a `secrets.token_urlsafe(16)` path token. Every URL is `/{token}/...`.
3. Start `ThreadingHTTPServer` on a daemon thread, then `webbrowser.open(url)`.
4. Block in the main thread until one of: the user clicks **Close server** (POST), `Ctrl+C`, or the
   idle timeout expires.
5. `shutdown()` then `server_close()` in a `finally` block. The port is released and the process
   exits with the normal code. Nothing is written to disk.

**Endpoints**

| method | path | behaviour |
|---|---|---|
| GET | `/{token}/` | results page, self-contained HTML, no external requests |
| GET | `/{token}/data.json` | the same JSON as `--json`, in memory |
| POST | `/{token}/shutdown` | stops the server, returns `{"closed": true}` |
| GET | `/` or any wrong path | `404`, no partial leak |

**Security requirements — all mandatory, all tested**

- **Loopback bind only.** Never reachable off-machine.
- **Unguessable path token.** Another local process or a stray link cannot reach the results.
- **`Host` header validation.** Accept only `127.0.0.1`, `localhost`, `::1`; otherwise `403`. This is
  DNS-rebinding defence: without it a malicious website could point a hostname at localhost and read
  the results.
- **Shutdown is POST-only.** A GET shutdown can be fired by browser prefetch, link previews, or an
  `<img>` tag on any page the user visits.
- **Escape all interpolated content.** Titles and venues are untrusted text from third-party APIs;
  they go through `html.escape`. The token is injected into JS via `json.dumps`.
- **`Cache-Control: no-store`** and `X-Content-Type-Options: nosniff` on every response.

**Failure modes that must be handled**

- Browser does not launch (headless, no `BROWSER`): print the URL to stderr and keep serving. Never
  block on `webbrowser.open` returning `True`.
- Port binding fails transiently: retry once with a fresh port 0.
- Idle timeout default 1800s, so an abandoned viewer cannot hold a port forever.
- `protocol_version = "HTTP/1.1"` requires an accurate `Content-Length` on every response, or the
  client hangs waiting for a body. Set it explicitly.
- Serve the page from a prebuilt in-memory string. Do not read templates off disk, and do not fetch
  fonts, CSS or JS from a CDN — the viewer must work offline and leak nothing to third parties.

**Page content** (reverse priority order): title, match ranking with year/venue/citations/similarity
per result, PDF and DOI links opening in a new tab, the filter statistics, the derived policy
parameters so the adaptive thresholds are visible, and the Close button. Respect
`prefers-color-scheme`. No tracking, no analytics, no external requests.

---

## 12. Test plan

Priority order. The policy tests are the ones that matter most, because that is the new logic.

1. **`test_policy.py`** — table-driven. Given a feature vector (`n_anchors`, `r_bar`, `intent_flags`,
   `pool_size`, a synthetic similarity distribution) assert the exact derived values. At minimum:
   - highly specific query (`r_bar = 0.9`) yields a tighter floor and more negative `modz_cut` than
     a broad one (`r_bar = 0.2`) on the same distribution;
   - `foundational` intent shifts weight from recency to impact, and relevance never drops below 0.50;
   - every clamp fires at its boundary and is recorded in `clamps_fired`;
   - degenerate inputs (identical similarities, `pool_size < 10`, zero anchors) return the fallback
     policy and never NaN.
2. **Monotonicity properties** — as `r_bar` increases, `target_keep` must be non-increasing and
   `abs_floor` non-decreasing. Assert over a sweep. This is the invariant that makes the adaptivity
   meaningful rather than arbitrary.
3. **`test_keywords.py`** — bigrams do not span removed stopwords; intent words are excluded from
   anchors; anchor count is capped at 5; anchor selection survives an all-generic summary.
4. **`test_pipeline_offline.py`** — replay the JSON fixtures in `tests/fixtures/` so the suite never
   touches the network. Assert the top-5 ordering for each canned topic and the exact diagnostic
   counts. Regenerate fixtures deliberately, never automatically in CI.
5. **`test_dedupe.py`** — DOI match, title match, fuzzy match, and the "keep higher impact" rule.
6. **`test_viewer.py`** — lifecycle and security, no browser needed (patch `webbrowser.open`):
   - page returns 200 and contains a known title; HTML in a title is escaped, not executed;
   - bare `/` and a wrong token both return 404;
   - POST with a foreign `Host` returns 403 **and the server stays alive**;
   - POST to the correct shutdown path stops the thread and the port refuses connections afterwards;
   - a short `--idle-timeout` reaps an idle server without a request.
7. Live smoke test, marked `@pytest.mark.network` and skipped by default: one topic, assert non-empty
   and that every PDF URL resolves.

---

## 13. Build order

| milestone | deliverable | done when |
|---|---|---|
| M0 | package skeleton, `text.py`, `Paper`, `config.py` | imports clean, `test_text.py` green |
| M1 | port the four keyless sources + filters + dedupe from the prototype | offline fixtures replay and reproduce the prototype's counts |
| M2 | `embed.py` + similarity + fallback | model2vec and TF-IDF both produce sane scores on fixtures |
| M3 | `keywords.py` + `policy.py` | `test_policy.py` and the monotonicity sweep green |
| M4 | `rank.py` + `report.py` + CLI | end-to-end run matches the §11 schema |
| M4b | local viewer server (§11.3) | `test_viewer.py` green: token, host check, POST-only shutdown, idle reap, port released |
| M5 | optional sources (OpenAlex, S2, CORE) + Unpaywall resolver | `--resolve-pdf` returns live OA links |
| M6 | caching, reproducibility, `--calibrate` | cached rerun is byte-identical |

---

## 14. Known traps, learned the hard way in the prototype

- **Do not build the retrieval query from bigrams across stopword gaps.** It produced
  `duration spaceflight effect microgravity microgravity bone loss astronaut density long`, which
  retrieved fewer on-topic papers than plain ordered content words. Use `build_query()`: the top 8
  content words, frequency-ranked then restored to original order.
- **Do not put raw cosines into a weighted sum with full-range components.** Relevance spread is
  narrow; recency and impact are not. Without min-max normalisation, a 2025 paper about a different
  organ outranks the exact topic. This bug was observed and fixed.
- **arXiv rejects over-quoted phrase queries**; AND-ed bare terms work better.
- **Semantic Scholar's keyless pool rate-limits aggressively** — treat it as optional, never required.
- **OpenAlex without a key is now unreliable**; my own probe returned a budget-exhausted 429. Require
  the key or expect failures.
- **Crossref abstracts are JATS XML**, so strip tags before embedding or the vectors fill with markup.
- **Overlapping bigrams waste query budget.** Deduplicate phrases before building the query.
- **HTTP/1.1 needs an exact `Content-Length`.** The stdlib handler defaults to HTTP/1.0; switching to
  1.1 without setting the header makes the browser hang waiting for a body that never ends.
- **A GET shutdown is a real vulnerability**, not a nitpick. Browsers and chat clients prefetch links
  and render images from pages the user never clicked. Shutdown must be POST plus the path token.

---

## 15. Explicit non-goals for v1

- PDF download or parsing. Link out; don't fetch.
- Any paywalled or infringing source.
- LLM-based reranking in the default path (the role-classifier hook is the only optional LLM surface).
- Multi-language search beyond an English filter.
- A hosted or long-lived web service. The local viewer in §11.3 is deliberately ephemeral, loopback
  only, read-only, and dies with the process.
