import re

import numpy as np

from .embedding import Models


def terms(text: str) -> set[str]:
    parts = re.findall(r"[a-z0-9_+.:-]+|[\u3400-\u9fff]+", text.casefold())
    return {
        token
        for part in parts
        for token in (
            [part]
            if part.isascii() or len(part) == 1
            else [part[i : i + 2] for i in range(len(part) - 1)]
        )
    }


def scores(models: Models, query: str, passages: list[str]) -> list[float]:
    if not passages:
        return []
    if models.mode == "stub":
        tokens = terms(query)
        return [len(tokens & terms(p)) / max(len(tokens), 1) for p in passages]
    logits = models.cross_encoder.run([(query, p) for p in passages]).reshape(-1)
    if len(logits) != len(passages) or not np.isfinite(logits).all():
        raise ValueError("Expected one finite relevance logit per passage")
    return [float(x) for x in logits]
