"""Ranks videos against the clue with a small multilingual model that runs on this computer."""

import os
from pathlib import Path

import numpy as np

from finder.youtube import Video

MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"  # a 0.22 GB download, once
MODELS_DIR = Path(__file__).resolve().parent.parent / "data" / "models"
DESCRIPTION_CHARS = 200  # the rest is mostly links
PLACE_BONUS = 0.1  # for the first search result, falling to 0 for the 50th


class Shortlist:
    """Keeps every video's embedding in memory, so each one is worked out once."""

    def __init__(self, embed=None) -> None:
        self._embed = embed or load_model()
        self._vectors: dict[str, np.ndarray] = {}

    def _add(self, videos: list[Video]) -> None:
        new = [v for v in videos if v.id not in self._vectors]
        if new:
            vectors = self._embed([f"{v.title}. {v.description[:DESCRIPTION_CHARS]}" for v in new])
            self._vectors.update({v.id: vector for v, vector in zip(new, vectors)})

    def best(
        self, queries: list[str], videos: list[Video], keep: int, places: dict[str, int] | None = None
    ) -> dict[str, float]:
        """The videos closest to any of the queries, as {id: closeness}, best first.

        places: how high YouTube ranked them. It knows about more than the title.
        """
        if not videos:
            return {}
        self._add(videos)
        wanted = np.array(self._embed(queries))
        close = {
            v.id: float(max(wanted @ self._vectors[v.id]))
            + PLACE_BONUS * max(0, 1 - (places or {}).get(v.id, 50) / 50)
            for v in videos
        }
        return dict(sorted(close.items(), key=lambda pair: -pair[1])[:keep])

    def similar(self, video: Video, others: list[Video]) -> dict[str, float]:
        """How close other videos are to this one, from -1 to 1."""
        self._add([video, *others])
        return {v.id: float(self._vectors[v.id] @ self._vectors[video.id]) for v in others}


def load_model():
    """Returns a function that turns texts into vectors of length 1."""
    os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")  # harmless on Windows
    from fastembed import TextEmbedding  # slow to import

    model = TextEmbedding(MODEL, cache_dir=str(MODELS_DIR))

    def embed(texts: list[str]) -> list[np.ndarray]:
        return [vector / np.linalg.norm(vector) for vector in model.embed(texts)]

    return embed
