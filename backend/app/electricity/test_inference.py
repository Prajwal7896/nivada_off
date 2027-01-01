import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from backend.app.electricity import inference


class FakeSession:
    def __init__(self, output=None, metadata=None, input_shape=None,
                 output_shape=None):
        self.output = (
            np.asarray([[0.1, 0.9]], dtype=np.float32)
            if output is None else np.asarray(output, dtype=np.float32)
        )
        self.metadata = metadata or {
            "vocab": json.dumps({
                "electricity": 0,
                "no": 1,
                "power": 2,
            }),
            "idf": json.dumps([1.0, 1.0, 1.0]),
            "labels": json.dumps([
                "Electricity Absence",
                "Electricity Damage",
            ]),
        }
        self.input_shape = input_shape or [None, 3]
        self.output_shape = output_shape or [None, 2]
        self.received_feed = None

    def get_modelmeta(self):
        return SimpleNamespace(custom_metadata_map=self.metadata)

    def get_inputs(self):
        return [
            SimpleNamespace(name="x", shape=self.input_shape)
        ]

    def get_outputs(self):
        return [
            SimpleNamespace(name="probs", shape=self.output_shape)
        ]

    def run(self, output_names, feed):
        self.received_feed = feed
        return [self.output]


class ElectricityInferenceTests(unittest.TestCase):

    def setUp(self):
        inference._load_model.cache_clear()
        self.temp_dir = tempfile.TemporaryDirectory()
        self.model_path = Path(self.temp_dir.name) / "electricity_int8.onnx"
        self.model_path.write_bytes(b"test-model-placeholder")

    def tearDown(self):
        inference._load_model.cache_clear()
        self.temp_dir.cleanup()

    def predict_with_session(self, session, text="no power"):
        with (
            patch.object(inference, "MODEL_PATH", self.model_path),
            patch.object(
                inference.ort,
                "InferenceSession",
                return_value=session,
            ),
        ):
            return inference.predict_electricity_subtype(text)

    def test_predicts_electricity_damage(self):
        session = FakeSession(output=[[0.1, 0.9]])

        result = self.predict_with_session(session)

        self.assertEqual(result["label"], "Electricity Damage")
        self.assertEqual(result["predicted_label"], "Electricity Damage")
        self.assertEqual(result["status"], "completed")
        self.assertAlmostEqual(result["confidence"], 0.9)

    def test_predicts_electricity_absence(self):
        session = FakeSession(output=[[0.95, 0.05]])

        result = self.predict_with_session(session)

        self.assertEqual(result["label"], "Electricity Absence")
        self.assertEqual(result["status"], "completed")

    def test_unknown_vocabulary_returns_manual_review(self):
        session = FakeSession()

        result = self.predict_with_session(
            session,
            "qzxv plmok ijuh",
        )

        self.assertIsNone(result["label"])
        self.assertIsNone(result["confidence"])
        self.assertEqual(result["status"], "review_required")
        self.assertIsNone(session.received_feed)

    def test_empty_text_is_rejected(self):
        with self.assertRaises(ValueError):
            inference.predict_electricity_subtype("")

        with self.assertRaises(ValueError):
            inference.predict_electricity_subtype("   ")

    def test_missing_model_is_reported(self):
        missing_path = Path(self.temp_dir.name) / "missing.onnx"

        with (
            patch.object(inference, "MODEL_PATH", missing_path),
            patch.object(inference.ort, "InferenceSession") as loader,
        ):
            with self.assertRaisesRegex(RuntimeError, "model not found"):
                inference.predict_electricity_subtype("no power")

            loader.assert_not_called()

    def test_unexpected_labels_are_rejected(self):
        session = FakeSession()
        session.metadata["labels"] = json.dumps([
            "Electricity Damage",
            "Electricity Absence",
        ])

        with self.assertRaisesRegex(RuntimeError, "Unexpected"):
            self.predict_with_session(session)

    def test_invalid_output_probabilities_are_rejected(self):
        session = FakeSession(output=[[0.2, 0.2]])

        with self.assertRaisesRegex(RuntimeError, "does not sum to one"):
            self.predict_with_session(session)

    def test_non_finite_output_is_rejected(self):
        session = FakeSession(output=[[float("nan"), 0.5]])

        with self.assertRaisesRegex(RuntimeError, "invalid probabilities"):
            self.predict_with_session(session)

    def test_output_outside_probability_range_is_rejected(self):
        session = FakeSession(output=[[-0.1, 1.1]])

        with self.assertRaisesRegex(RuntimeError, "outside probability range"):
            self.predict_with_session(session)

    def test_low_score_requires_manual_review(self):
        session = FakeSession(output=[[0.55, 0.45]])

        result = self.predict_with_session(session)

        self.assertIsNone(result["label"])
        self.assertEqual(result["predicted_label"], "Electricity Absence")
        self.assertEqual(result["status"], "review_required")

    def test_input_dimension_mismatch_is_rejected(self):
        session = FakeSession(input_shape=[None, 4])

        with self.assertRaisesRegex(RuntimeError, "input dimension"):
            self.predict_with_session(session)


if __name__ == "__main__":
    unittest.main()
