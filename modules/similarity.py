"""Cosine similarity on canonical skill concepts, not personal attributes."""
import math

def semantic_similarity(required, extracted):
    # Restrict the feature space to role requirements; unrelated skills aren't penalized.
    req = set(required)
    relevant = req & set(extracted)
    if not req or not relevant:
        return 0.0
    return len(relevant) / math.sqrt(len(req) * len(relevant))
