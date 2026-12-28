import os
import pickle
import tempfile
import unittest
from unittest.mock import patch

from backend.app.healthcare.inference import (
    InferenceUnavailable, clear_model_cache, predict, is_health_category,
    confidence_status,
)


class FakeEstimator:
    classes_ = ["Cardiologist", "Dentist"]

    def predict(self, texts):
        return ["Cardiologist"]

    def predict_proba(self, texts):
        return [[0.85, 0.15]]


class FakeBadService(FakeEstimator):
    classes_ = ["Checkup", "Procedure"]

    def predict(self, texts):
        return ["Checkup"]


class UncalibratedEstimator:
    classes_ = ["Doctor"]
    def predict(self, texts):
        return ["Doctor"]
    def decision_function(self, texts):
        return [2.7]


class HealthcareInferenceTests(unittest.TestCase):
    def tearDown(self):
        clear_model_cache()

    def test_profession_prediction_returns_confidence_and_artifact_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "profession_model.pkl")
            with open(path, "wb") as artifact:
                pickle.dump(FakeEstimator(), artifact)
            with patch.dict(os.environ, {"CIVIX_PROFESSION_MODEL_PATH": path, "CIVIX_PROFESSION_MODEL_VERSION": "test-v1"}):
                clear_model_cache()
                result = predict("profession", "Heart concerns")
        self.assertEqual(result["label"], "Cardiologist")
        self.assertEqual(result["confidence"], 0.85)
        self.assertEqual(result["version"], "test-v1")

    def test_service_classifier_rejects_labels_outside_fixed_vocabulary(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "service_model.pkl")
            with open(path, "wb") as artifact:
                pickle.dump(FakeBadService(), artifact)
            with patch.dict(os.environ, {"CIVIX_SERVICE_MODEL_PATH": path}):
                clear_model_cache()
                with self.assertRaises(InferenceUnavailable):
                    predict("service", "Need care")

    def test_missing_artifact_is_reported_as_unavailable(self):
        with patch.dict(os.environ, {"CIVIX_PROFESSION_MODEL_PATH": "Z:/missing/profession_model.pkl"}):
            clear_model_cache()
            with self.assertRaises(InferenceUnavailable):
                predict("profession", "Need care")

    def test_unknown_model_stage_is_rejected(self):
        with self.assertRaises(ValueError):
            predict("category", "Need care")

    def test_decision_scores_are_not_reported_as_confidence(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, "profession_model.pkl")
            with open(path, "wb") as artifact:
                pickle.dump(UncalibratedEstimator(), artifact)
            with patch.dict(os.environ, {"CIVIX_PROFESSION_MODEL_PATH": path}):
                clear_model_cache()
                result = predict("profession", "Need care")
        self.assertIsNone(result["confidence"])
        self.assertEqual(confidence_status(result["confidence"], 0.6), "review_required")

    def test_healthcare_models_branch_only_for_health(self):
        self.assertTrue(is_health_category(" Health "))
        self.assertFalse(is_health_category("Transport"))

    def test_low_confidence_uses_manual_review_status(self):
        self.assertEqual(confidence_status(0.42, 0.6), "review_required")
        self.assertEqual(confidence_status(0.8, 0.6), "completed")
        self.assertEqual(confidence_status(None, 0.6), "review_required")


if __name__ == "__main__":
    unittest.main()
