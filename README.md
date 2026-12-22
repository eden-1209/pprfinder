# paperfinder

Legal, open-access sources only. Full design in SPEC.md.

    pip install -e ".[embed,dev]"
    pytest
    paperfinder --topic "bone density loss in astronauts"
    paperfinder --topic "microgravity bone loss" --serve     # ephemeral local viewer
    pprfinder "microgravity bone loss"                       # run and open the dashboard
    pprfinder                                                # asks for a topic, then opens it

## Status

The package is implemented through M6 (SPEC §13): keyphrase extraction and role flags,
adaptive policy, TF-IDF fallback embeddings (model2vec when installed), the four keyless
sources plus optional OpenAlex / Semantic Scholar / CORE and the Unpaywall resolver,
eligibility filters, exact and fuzzy dedupe, composite ranking with MMR, JSON/text report,
local viewer server, caching and `--calibrate`.

- `paperfinder/data/freq_table.json` is the cold-start Zipf table (§4.4), built from the
  public Hermit Dave FrequencyWords `en_50k.txt` list (log10 frequency per billion, 1..8).
- The prototype `paperfinder.py` was not supplied, so M1 was implemented from SPEC.md.
- CI-style tests replay `tests/fixtures/pool_*.json` offline; regenerate fixtures by hand,
  never automatically. The live smoke test runs with `pytest -m network`.

## Settled questions from the skeleton

1. §5.2 z cut contradiction: implemented as `-(3.5 - r_bar)` so a specific query gets the
   tighter (higher) cut, as the prose requires.
2. Order: anchor gate before similarity cut (§5.3), counts reported separately.
3. Fallback policy uses fixed defaults: `target_keep=0.35`, `modz_cut=-3.0`, `iqr_mult=1.5`.
4. Clamps that valid inputs cannot reach are tested through `clamp()` directly.
5. `text.ngrams` forbids bigrams across stopwords (strict §4.1 reading).
6. `viewer.py` and `test_viewer.py` implement §11.3.
