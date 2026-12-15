"""Local all-MiniLM-L6-v2 inference for role-relevant CV evidence.

Model files are downloaded only by the explicit setup command. Normal resume
processing uses the local model directory and never uploads resume text.
"""
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import RLock
from math import sqrt, isfinite
import os
import re
import gc

from . import database as store
from .skill_extractor import extract_skills
from .text_cleaner import clean_text

MODEL_ID = "sentence-transformers/all-MiniLM-L6-v2"
MODEL_DIM = 384
MAX_SNIPPETS = 24
WORDS_PER_CHUNK = 70
_LOCK = RLock()

class ModelUnavailable(RuntimeError):
    """An honest, recoverable model availability problem."""

def model_dir():
    return Path(os.environ.get("BYTEWORKS_MODEL_DIR", str(store.DATA_DIR / "models" / "all-MiniLM-L6-v2"))).expanduser().resolve()

def model_files_present():
    return (model_dir() / "modules.json").is_file() and (model_dir() / "config.json").is_file()

def configure_threads():
    # Limit CPU contention on ordinary developer laptops.
    import torch
    torch.set_num_threads(max(1,min(4,os.cpu_count() or 1)))

@lru_cache(maxsize=1)
def _load_model(path):
    try:
        from sentence_transformers import SentenceTransformer
        configure_threads()
    except Exception as exc:
        raise ModelUnavailable("Sentence Transformers or its PyTorch dependencies could not be loaded.") from exc
    try:
        model = SentenceTransformer(str(path),device="cpu",local_files_only=True,trust_remote_code=False,
                                    model_kwargs={"use_safetensors": True})
        if model.get_sentence_embedding_dimension()!=MODEL_DIM:
            raise ModelUnavailable("The local model does not expose the expected 384-dimensional embeddings.")
        return model
    except ModelUnavailable:
        raise
    except Exception as exc:
        raise ModelUnavailable("The downloaded model is unavailable or could not be loaded.") from exc

def load_model():
    if not model_files_present():
        raise ModelUnavailable("all-MiniLM-L6-v2 model files are not installed. Run the model-setup command.")
    with _LOCK:
        return _load_model(model_dir())

def setup_model():
    """Download the official model, save an atomic local copy, check real inference."""
    target=model_dir()
    if target.exists():
        if not model_files_present():
            raise ModelUnavailable("The model directory is incomplete. Move it aside and run model-setup again.")
        model=load_model()
        _smoke(model)
        return target
    try:
        from sentence_transformers import SentenceTransformer
        configure_threads()
    except Exception as exc:
        raise ModelUnavailable("Install requirements-ai.txt and ensure Sentence Transformers/PyTorch imports correctly before running model-setup.") from exc
    target.parent.mkdir(parents=True,exist_ok=True)
    # The temporary directory lives beside the destination so renaming is atomic.
    try:
        with TemporaryDirectory(prefix=".minilm-",dir=target.parent) as tmp:
            stage=Path(tmp)/"model"
            model=SentenceTransformer(MODEL_ID,device="cpu",trust_remote_code=False,
                                      model_kwargs={"use_safetensors": True})
            _smoke(model)
            model.save_pretrained(str(stage),safe_serialization=True)
            # Test the exact files being installed with local-only loading.
            local=SentenceTransformer(str(stage),device="cpu",local_files_only=True,
                                      trust_remote_code=False,model_kwargs={"use_safetensors": True})
            _smoke(local)
            # Release model/file handles before renaming on Windows.
            del local, model
            gc.collect()
            if target.exists():
                raise ModelUnavailable("The model folder was created by another process. Retry setup.")
            stage.rename(target)
    except ModelUnavailable: raise
    except Exception as exc:
        raise ModelUnavailable("Could not download or save MiniLM. Check internet access and available disk space.") from exc
    _load_model.cache_clear()
    return target

def _smoke(model):
    if model.get_sentence_embedding_dimension()!=MODEL_DIM:
        raise ModelUnavailable("Unexpected MiniLM embedding dimension.")
    vectors=model.encode(["Python data analysis","Machine learning using Python"],
                         batch_size=2,convert_to_numpy=True,normalize_embeddings=True,show_progress_bar=False)
    if len(vectors)!=2 or any(len(v)!=MODEL_DIM for v in vectors):
        raise ModelUnavailable("MiniLM did not produce the expected embedding shape.")
    if any(not isfinite(float(x)) for v in vectors for x in v):
        raise ModelUnavailable("MiniLM returned invalid embeddings.")

def chunks(text,limit=MAX_SNIPPETS):
    words=clean_text(text).split()
    return [" ".join(words[i:i+WORDS_PER_CHUNK]) for i in range(0,min(len(words),limit*WORDS_PER_CHUNK),WORDS_PER_CHUNK)]

# Conservative contact/profile-line redaction: only technical skill-bearing
# segments are encoded. No separate applicant name, phone, education, location,
# experience fields are supplied to the model.
_PROFILE=re.compile(r"^\s*(?:name|full name|address|location|phone|mobile|email|e-mail|gender|sex|date of birth|dob|age|nationality|religion|caste|race|marital status|citizenship)\s*[:\-]",re.I)
_EMAIL=re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b")
_URL=re.compile(r"(?:https?://|www\.)\S+",re.I)
_PHONE=re.compile(r"(?<!\w)\+?\d[\d ()-]{7,}\d(?!\w)")
_PROFILE_PHRASES=re.compile(r"\b(?:date of birth|dob|age|gender|religion|nationality|citizenship|marital status|caste|race|address)\s*:\s*[^;,\n]+",re.I)

def technical_evidence(text,catalog,redact_terms=()):
    result=[]; seen=set()
    # Split by line and sentence boundary; chunk long skills/project paragraphs.
    # Each kept snippet must contain at least one catalogued technical concept.
    for piece in re.split(r"\r?\n|(?<=[.!?;])\s+",text):
        if _PROFILE.match(piece): continue
        piece=_PHONE.sub(" ",_URL.sub(" ",_EMAIL.sub(" ",piece)))
        piece=_PROFILE_PHRASES.sub(" ",piece)
        for term in redact_terms:
            if isinstance(term,str) and len(term.strip())>=3:
                piece=re.sub(r"(?<!\w)"+re.escape(term.strip())+r"(?!\w)"," ",piece,flags=re.I)
        for part in chunks(piece):
            if len(result)>=MAX_SNIPPETS: return result
            if part.casefold() in seen or not extract_skills(part,catalog): continue
            seen.add(part.casefold()); result.append(part)
    return result

def reference_evidence(title,description,required):
    text=clean_text(f"{title}. Required technical skills: {', '.join(required)}. Role responsibilities: {description}")
    return chunks(text,limit=8)

def centroid(vectors):
    """Unit-normalized centroid of L2-normalized embeddings."""
    if not len(vectors): raise ModelUnavailable("No embeddings were generated.")
    if any(len(v)!=MODEL_DIM for v in vectors):
        raise ModelUnavailable("Unexpected MiniLM embedding shape.")
    means=[sum(float(v[i]) for v in vectors)/len(vectors) for i in range(MODEL_DIM)]
    mag=sqrt(sum(x*x for x in means))
    if not isfinite(mag) or mag<=0: raise ModelUnavailable("The model produced invalid embeddings.")
    return [x/mag for x in means]

def compare(text,required,catalog,title="",description="",redact_terms=(),encoder=None):
    """Return semantic cosine, evidence count and a truthful availability state.

    encoder is injectable for unit tests. Production passes no encoder and
    uses the actual locally installed SentenceTransformer.
    """
    snippets=technical_evidence(text,catalog,redact_terms)
    if not snippets:
        return {"available":False,"reason":"No catalogued technical CV evidence was found to encode.","cosine":None,"chunks":0}
    refs=reference_evidence(title,description,required)
    try:
        with _LOCK:
            model=encoder if encoder is not None else load_model()
            vectors=model.encode(refs+snippets,batch_size=8,convert_to_numpy=True,normalize_embeddings=True,show_progress_bar=False)
        if len(vectors)!=len(refs)+len(snippets):
            raise ModelUnavailable("Unexpected number of model embeddings.")
        reference=centroid(vectors[:len(refs)])
        candidate=centroid(vectors[len(refs):])
        cosine=sum(x*y for x,y in zip(reference,candidate))
        return {"available":True,"reason":"","cosine":min(1.0,max(-1.0,cosine)),"chunks":len(snippets)}
    except ModelUnavailable as exc:
        return {"available":False,"reason":str(exc),"cosine":None,"chunks":len(snippets)}
    except Exception:
        return {"available":False,"reason":"MiniLM could not complete local inference; only skill evidence is shown.","cosine":None,"chunks":len(snippets)}
