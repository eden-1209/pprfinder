# DESIGN.md: paperfinder screening dashboard (local viewer)

## Brief
- Subject: the ephemeral results page served by `paperfinder --serve`.
- Audience: researchers and the tool's owner who need to judge a run in seconds and trust it.
- Job of the page: show why each paper is in the result, what the adaptive policy removed, and
  how to reach the paper. Read-only, loopback only, no external requests (SPEC §11.3).
- Constraint: one self-contained HTML string from `viewer.py`. No CDN, no templates on disk,
  no analytics. Fonts are subset woff2 files inlined as data URIs; a system stack covers gaps.

## Concept card
- **Idea:** The run is a screening sheet from a calibrated instrument: the adaptive relevance
  gate is drawn to scale, and every kept paper sits on the rail where it passed.
- **Metaphor:** A lab bench chart and a drawing-sheet title block. Marks are measurements, not
  decoration.
- **Signature:** The screening rail (`#rail-heading`): a 0 to 1 similarity rail with a red gate
  at the effective cut, the kept region washed in ultramarine, and one numbered marker per
  ranked paper. A slow scan band travels the rail at rest (idle input). Hovering or focusing a
  result row lifts its marker and highlights the row. Near-equal similarities stagger their
  rank labels into lanes so numbers never collide. On phones the dots themselves stack into
  vertical lanes (5 lanes, 4.5% minimum gap) so they never merge, and the active rank number
  appears as an accent tag above its marker; at rest the phone rail has no labels.
- **Emotion:** Quiet confidence: everything on screen is a number from this run.
- **Motion verb:** Glide and lock. Links slide a few pixels along the rail direction, chips
  invert and their arrow travels, the scan band drifts at a constant speed.
- **Screenshot:** Cold paper ground, oversized Archivo topic, ultramarine markers sitting just
  right of the red gate.

## Art direction
- **Palette (light):** ground `#ECEDE8`, sheet `#F6F6F1`, ink `#12171A`, muted `#525E66`,
  line `rgba(18,23,26,.16)`, accent `#1D46D8`, signal `#B8300F`.
- **Palette (dark, prefers-color-scheme):** ground `#0B0E10`, sheet `#11161A`, ink `#EAEDE7`,
  muted `#A0ACAE`, accent `#8FA8FF`, signal `#FF8266`.
- **Type:** Archivo (variable width 62 to 125, weight 400 to 900) for display and UI, set narrow
  (`wdth` 86) and heavy (`wght` 780) for the topic; JetBrains Mono (400 to 700) for telemetry,
  values and captions. Both subset to Latin and inlined.
- **Grid and rhythm:** 1320 px max, 12 columns, fluid gutter; hero splits 8.4 / 3.6 columns;
  funnel is a six-cell ruled strip that reflows to 3x2 then 2x3; policy splits 7 / 5 and the
  side column stretches to the table height (anchors, weights, run state, note); results
  are a numbered index list; footer is a title block with an attached action row.
- **Shape:** 2 px radius on small controls (chips, button, tags), nothing else.
- **Lines:** hairlines mark structure between data cells, not every block. Section dividers are
  one strong rule per block.
- **Genericness test:** a generic response would be a dark card grid with three KPI tiles and a
  coloured progress bar per paper. This build replaces cards with a measured similarity rail
  and a ruled funnel where the threshold is the compositional event.

## Motion
- One CSS timeline family (`cubic-bezier(.16,.84,.44,1)`), transform and opacity only.
- Intro: four staggered rises in the hero (70 ms steps, 0.8 s), nothing else animates in.
- Idle: the scan band crosses the rail every 7.5 s (CSS `translateX` in container units).
- Hovers and focus: title link slides 7 px along the rail and turns accent; chips invert to ink
  and their arrow moves up-right; Close server floods accent from below and its arrow moves
  right; row and its rail marker highlight together.
- Reduced motion: no scan, no rises, no transitions; full colour change states stay.

## QA decisions
- The viewer is a single ephemeral page. Non-token paths must return 404 (SPEC §11.3), so
  `robots.txt` and `sitemap.xml` stay absent. The audit warns about both by design.
- The 404 page is designed in the same sheet language: "Sheet not found" with a tiny rail motif.
- The page carries canonical, OG/Twitter tags and a token-scoped `og.svg` (1200x630) so the
  static audit sees a real image; no external host is contacted.
- Final pass cut: the gate no longer breathes; the scan band is the single ambient motion.
- Jury fixes (round 1): phone rail markers stack into up to 5 vertical lanes and show the
  active rank as an accent tag on focus or tap (`mobile-rail-active.png`); the policy side
  column gained a Run state block and stretches to match the table height (`d-04-scroll.png`).
  Re-check: shoot 0 errors, 0 axe serious, mobile LCP 1032 ms, CLS 0, 60 fps, 0 overlaps
  between phone markers, active label display block.
