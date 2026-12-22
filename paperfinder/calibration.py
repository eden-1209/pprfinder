"""--calibrate: reproduce the §5.4 noise-floor measurements on fixed probes."""
from __future__ import annotations

from .config import DUP_COSINE, NOISE_FLOOR
from .embed import TfidfEmbedder, cosine, get_embedder

QUERY = "bone density loss in astronauts during long spaceflight"
OFF_TOPIC = [
    "medieval trade routes and the price of wool in northern europe",
    "transformer language models for code completion in large repositories",
    "soil microbial diversity in temperate grassland ecosystems",
]
ON_TOPIC = [
    "microgravity induces bone density loss in astronauts on long spaceflight missions",
    "spaceflight duration and astronaut bone mineral density: a longitudinal study",
]


def _probe(embedder) -> tuple[float, float]:
    vecs = embedder.encode([QUERY] + OFF_TOPIC + ON_TOPIC)
    q = vecs[0:1]
    sims = cosine(vecs[1:], q).ravel()
    off = sims[:len(OFF_TOPIC)]
    on = sims[len(OFF_TOPIC):]
    return float(off.mean()) if off.size else 0.0, float(on.mean()) if on.size else 0.0


def run_calibration() -> str:
    lines = []
    for name, emb in (("tfidf", TfidfEmbedder()), ("model2vec", get_embedder("model2vec")[0])):
        if name == "model2vec" and emb.name != "model2vec":
            lines.append("model2vec: not installed, skipped")
            continue
        off, on = _probe(emb)
        lines.append(f"{name}: off-topic mean cos={off:.3f}, on-topic mean cos={on:.3f}, "
                     f"NOISE_FLOOR[{name!r}]={NOISE_FLOOR[name]}")
    lines.append(f"DUP_COSINE={DUP_COSINE}")
    return "\n".join(lines)
