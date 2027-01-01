"""Optional second and third stage inference using independently supplied artifacts."""
import os
import joblib
import math
from functools import lru_cache
from pathlib import Path

SERVICES = frozenset({"Ambulance", "Surgery", "Appointment", "Medicine"})


def is_health_category(label: str) -> bool:
    return isinstance(label, str) and label.strip().casefold() in {"health", "healthcare"}


def confidence_status(confidence: float | None, threshold: float) -> str:
    if not 0 <= threshold <= 1:
        raise ValueError("Confidence threshold must be between 0 and 1")
    return "review_required" if confidence is None or confidence < threshold else "completed"


class InferenceUnavailable(RuntimeError):
    pass


@lru_cache(maxsize=2)
def _load_model(stage: str):
    if stage not in {"profession", "service"}:
        raise ValueError("Unsupported healthcare model stage")
    env_name = f"CIVIX_{stage.upper()}_MODEL_PATH"
    filename = f"{stage}_model.pkl"
    configured_path = os.getenv(env_name)
    if not configured_path:
        raise InferenceUnavailable(f"Configure {env_name} to the supplied {filename} artifact")
    model_path = Path(configured_path)
    allowed_names = (
        {"profession_model.pkl", "profession_model_int8_pipeline.joblib"}
        if stage == "profession"
        else {"service_model.pkl"}
    )
    if model_path.name.casefold() not in {name.casefold() for name in allowed_names}:
        raise InferenceUnavailable(f"Configured {env_name} must point to an approved {stage} model artifact")
    if not model_path.is_file():
        raise InferenceUnavailable(f"Required model artifact is unavailable: {filename}")
    try:
        model = joblib.load(model_path)
    except Exception as exc:
        raise InferenceUnavailable(f"Model artifact could not be loaded: {filename}") from exc
    return model, str(model_path), os.getenv(f"CIVIX_{stage.upper()}_MODEL_VERSION", "unversioned")


def predict(stage: str, complaint_text: str) -> dict:
    """Run a supplied sklearn-style model and return auditable prediction metadata."""
    model, identifier, version = _load_model(stage)
    if not isinstance(complaint_text, str) or not complaint_text.strip():
        raise ValueError("Complaint text is empty")
    try:
        label = str(model.predict([complaint_text])[0]).strip()
        confidence = None
        if hasattr(model, "predict_proba"):
            probabilities = model.predict_proba([complaint_text])[0]
            index = list(model.classes_).index(label) if hasattr(model, "classes_") else int(max(range(len(probabilities)), key=probabilities.__getitem__))
            confidence = float(probabilities[index])
    except Exception as exc:
        raise InferenceUnavailable("Model preprocessing or inference failed") from exc
    if not label:
        raise InferenceUnavailable("Model returned an empty label")
    if confidence is not None and (not math.isfinite(confidence) or not 0 <= confidence <= 1):
        raise InferenceUnavailable("Model returned an invalid confidence value")
    if stage == "service" and label not in SERVICES:
        raise InferenceUnavailable("Service model returned an unsupported label")
    if stage == "profession":
        classes = getattr(model, "classes_", None)
        if classes is None and hasattr(model, "named_steps"):
            classifier = model.named_steps.get("clf")
            classes = getattr(classifier, "classes_", None)
        if classes is None:
            raise InferenceUnavailable("Profession model artifact does not expose its supported label set")
        if label not in {str(value) for value in classes}:
            raise InferenceUnavailable("Profession model returned a label outside its artifact label set")
    return {"label": label, "confidence": confidence, "identifier": identifier, "version": version}


def clear_model_cache() -> None:
    _load_model.cache_clear()



