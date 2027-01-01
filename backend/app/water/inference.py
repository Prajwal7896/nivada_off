import json
import math
import re
from functools import lru_cache
from pathlib import Path

import numpy as np
import onnxruntime as ort

THRESHOLD = 0.60
MODEL_PATH = Path(__file__).resolve().parents[3] / "onnx_model" / "water" / "water_int8.onnx"
TOKEN_PATTERN = re.compile(r"(?u)\b\w\w+\b")

@lru_cache(maxsize=1)
def _load_model():
    if not MODEL_PATH.is_file():
        raise RuntimeError(f"Water model not found: {MODEL_PATH}")

    session = ort.InferenceSession(
        str(MODEL_PATH),
        providers=["CPUExecutionProvider"],
    )
    metadata = session.get_modelmeta().custom_metadata_map

    vocab = json.loads(metadata["vocab"])
    idf = np.asarray(json.loads(metadata["idf"]), dtype=np.float32)
    labels = json.loads(metadata["labels"])

    input_name = session.get_inputs()[0].name
    output_name = session.get_outputs()[0].name
    feature_count = session.get_inputs()[0].shape[1]

    if len(vocab) != len(idf) or len(idf) != feature_count:
        raise RuntimeError("Water model vocabulary/IDF dimensions do not match")

    if len(labels) != session.get_outputs()[0].shape[1]:
        raise RuntimeError("Water model label count does not match output")

    return session, vocab, idf, labels, input_name, output_name


def predict_water_subtype(text: str) -> dict:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Complaint text is empty")

    session, vocab, idf, labels, input_name, output_name = _load_model()

    tokens = TOKEN_PATTERN.findall(text.lower())
    counts = {}

    for i, token in enumerate(tokens):
        counts[token] = counts.get(token, 0) + 1
        if i > 0:
            bigram = tokens[i - 1] + " " + token
            counts[bigram] = counts.get(bigram, 0) + 1

    vector = np.zeros(len(idf), dtype=np.float32)

    for term, count in counts.items():
        index = vocab.get(term)
        if index is not None:
            vector[index] = count * idf[index]

    norm = float(np.linalg.norm(vector))
    if norm == 0:
        return {
            "label": None,
            "confidence": None,
            "status": "review_required",
            "identifier": str(MODEL_PATH),
            "version": "water_int8",
        }

    vector /= norm
    probabilities = session.run(
        [output_name],
        {input_name: vector.reshape(1, -1)},
    )[0][0]

    if not np.all(np.isfinite(probabilities)):
        raise RuntimeError("Water model returned invalid probabilities")

    index = int(np.argmax(probabilities))
    confidence = float(probabilities[index])

    if not 0 <= confidence <= 1:
        raise RuntimeError("Water model returned invalid confidence")

    accepted = confidence >= THRESHOLD

    return {
        "label": labels[index] if accepted else None,
        "predicted_label": labels[index],
        "confidence": confidence,
        "status": "completed" if accepted else "review_required",
        "identifier": str(MODEL_PATH),
        "version": "water_int8",
    }
