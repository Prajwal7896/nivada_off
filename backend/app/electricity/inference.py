import json
import re
from functools import lru_cache
from pathlib import Path

import numpy as np
import onnxruntime as ort


THRESHOLD = 0.60

MODEL_PATH = (
    Path(__file__).resolve().parents[3]
    / "electricity_int8.onnx"
)

EXPECTED_LABELS = [
    "Electricity Absence",
    "Electricity Damage",
]

TOKEN_PATTERN = re.compile(r"(?u)\b\w\w+\b")


@lru_cache(maxsize=1)
def _load_model():
    if not MODEL_PATH.is_file():
        raise RuntimeError(f"Electricity model not found: {MODEL_PATH}")

    session = ort.InferenceSession(
        str(MODEL_PATH),
        providers=["CPUExecutionProvider"],
    )

    metadata = session.get_modelmeta().custom_metadata_map

    required = ("vocab", "idf", "labels")
    missing = [key for key in required if key not in metadata]

    if missing:
        raise RuntimeError(
            f"Electricity model metadata missing: {missing}"
        )

    vocab = json.loads(metadata["vocab"])
    idf = np.asarray(
        json.loads(metadata["idf"]),
        dtype=np.float32,
    )
    labels = json.loads(metadata["labels"])

    if not isinstance(vocab, dict):
        raise RuntimeError("Electricity vocabulary must be a dictionary")

    if labels != EXPECTED_LABELS:
        raise RuntimeError(
            f"Unexpected Electricity model labels: {labels}"
        )

    if idf.ndim != 1 or not np.all(np.isfinite(idf)):
        raise RuntimeError("Electricity model IDF metadata is invalid")

    try:
        indices = [int(index) for index in vocab.values()]
    except (TypeError, ValueError):
        raise RuntimeError("Electricity vocabulary indices are invalid")

    if (
        len(indices) != len(idf)
        or sorted(indices) != list(range(len(idf)))
    ):
        raise RuntimeError(
            "Electricity vocabulary indices do not match IDF dimensions"
        )

    input_info = session.get_inputs()[0]
    output_info = session.get_outputs()[0]

    if len(input_info.shape) != 2:
        raise RuntimeError("Electricity model input must be two-dimensional")

    if input_info.shape[1] != len(idf):
        raise RuntimeError(
            "Electricity model input dimension does not match vocabulary"
        )

    if len(output_info.shape) != 2 or output_info.shape[1] != len(labels):
        raise RuntimeError(
            "Electricity model output dimension does not match labels"
        )

    return (
        session,
        vocab,
        idf,
        labels,
        input_info.name,
        output_info.name,
    )


def predict_electricity_subtype(text: str) -> dict:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Complaint text is empty")

    (
        session,
        vocab,
        idf,
        labels,
        input_name,
        output_name,
    ) = _load_model()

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
            vector[int(index)] = count * idf[int(index)]

    norm = float(np.linalg.norm(vector))

    if not np.isfinite(norm) or norm == 0:
        return {
            "label": None,
            "predicted_label": None,
            "confidence": None,
            "status": "review_required",
            "identifier": str(MODEL_PATH),
            "version": "electricity_int8",
        }

    vector /= norm

    probabilities = session.run(
        [output_name],
        {input_name: vector.reshape(1, -1)},
    )[0]

    if probabilities.shape != (1, len(labels)):
        raise RuntimeError(
            "Electricity model returned an unexpected output shape"
        )

    probabilities = probabilities[0]

    if not np.all(np.isfinite(probabilities)):
        raise RuntimeError(
            "Electricity model returned invalid probabilities"
        )

    if np.any(probabilities < 0) or np.any(probabilities > 1):
        raise RuntimeError(
            "Electricity model returned values outside probability range"
        )

    if not np.isclose(float(np.sum(probabilities)), 1.0, atol=1e-4):
        raise RuntimeError(
            "Electricity model output does not sum to one"
        )

    index = int(np.argmax(probabilities))
    confidence = float(probabilities[index])

    accepted = confidence >= THRESHOLD

    return {
        "label": labels[index] if accepted else None,
        "predicted_label": labels[index],
        "confidence": confidence,
        "status": "completed" if accepted else "review_required",
        "identifier": str(MODEL_PATH),
        "version": "electricity_int8",
    }
