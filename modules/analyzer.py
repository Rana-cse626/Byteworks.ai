"""MiniLM semantic evidence plus explicit skill coverage; no automated hiring decisions."""
from .skill_extractor import extract_skills, load_skills
from .similarity import semantic_similarity
from . import minilm

def analyze_resume(text, required, catalog=None, *, role_title="", role_description="", redact_terms=(), encoder=None):
    required=list(dict.fromkeys(required))
    if not required: raise ValueError("At least one required skill is needed.")
    catalog=load_skills() if catalog is None else catalog
    extracted=extract_skills(text,catalog)
    matched=[s for s in required if s in extracted]
    missing=[s for s in required if s not in extracted]
    coverage=len(matched)/len(required)
    concept=semantic_similarity(required,extracted)
    ml=minilm.compare(text,required,catalog,role_title,role_description,redact_terms,encoder)
    # Keep the score mathematically explicit and distinguish the fallback.
    semantic=max(0,ml["cosine"]) if ml["available"] else None
    overall=(.6*semantic+.4*coverage) if semantic is not None else None
    fallback=.8*coverage+.2*concept
    if ml["available"]:
        method="60% MiniLM semantic match + 40% required-skill match"
        score=overall
        overview=(f"MiniLM compared {ml['chunks']} technical CV segment(s) with the role description and required skills. "
                  f"Explicit mentions were detected for {len(matched)} of {len(required)} required skill areas.")
    else:
        method="Fallback only: 80% skill coverage + 20% canonical skill-concept cosine (not MiniLM)"
        score=fallback
        overview=f"Explicit mentions were detected for {len(matched)} of {len(required)} required skill areas. MiniLM semantic match was not computed."
    overview+=(" Discuss missing mentions and confirm practical proficiency during review." if missing
               else " All required concepts were mentioned; verify practical proficiency during review.")
    return {
        "required":required,"extracted":extracted,"matched":matched,"missing":missing,
        "coverage":round(100*coverage,1),"gap":round(100*(1-coverage),1),
        # Compatibility fields for older reports and queue UI.
        "similarity":round(100*(semantic if semantic is not None else concept),1),
        "score":round(100*score,1),"method":method,
        "semantic_model":minilm.MODEL_ID,"semantic_available":ml["available"],
        "semantic_match":round(100*semantic,1) if semantic is not None else None,
        "semantic_cosine":round(ml["cosine"],6) if ml["available"] else None,
        "overall_match":round(100*overall,1) if overall is not None else None,
        "concept_similarity":round(100*concept,1), "semantic_reason":ml["reason"],
        "evidence_chunks":ml["chunks"],"overview":overview,
        "role_title":role_title,"role_description":role_description,
    }
