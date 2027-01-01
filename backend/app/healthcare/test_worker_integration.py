import unittest
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.db.db import Base
from backend.app.db.model import (
    Admin, Assignment, Complaint, ComplaintAIJob, ComplaintCategory,
    Country, State, District, Taluka, Village,
    Department, HealthcarePrediction, OfficerHealthcareCapability,
    OfficerJurisdiction, PredictionLog,
)
from backend.app.healthcare import inference
from backend import worker


class WorkerHealthcareIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine)

        with self.Session() as db:
            department = Department(name="Public Health")
            category = ComplaintCategory(name="Healthcare")
            db.add_all([department, category])
            db.flush()

            country = Country(name="Test Country")
            db.add(country)
            db.flush()

            state = State(name="Test State", country_id=country.id)
            db.add(state)
            db.flush()

            district = District(name="Test District", state_id=state.id)
            db.add(district)
            db.flush()

            taluka = Taluka(name="Test Taluka", district_id=district.id)
            db.add(taluka)
            db.flush()

            village = Village(name="Test Village", taluka_id=taluka.id)
            db.add(village)
            db.flush()

            officer = Admin(
                username="worker-test-officer",
                email="worker-test@test.local",
                password="test-hash",
                role="officer",
                verification_status="Approved",
                department_id=department.id,
                village_id=village.id,
                taluka_id=taluka.id,
                district_id=district.id,
            )
            db.add(officer)
            db.flush()

            db.add(OfficerJurisdiction(
                officer_id=officer.id,
                jurisdiction_level="village",
                village_id=village.id,
                approval_status="approved",
            ))

            db.add(OfficerHealthcareCapability(
                officer_id=officer.id,
                profession="Cardiologist",
                service="Appointment",
            ))

            complaint = Complaint(
                complaint_text="Chest pain and needs medical appointment",
                village_id=village.id,
                taluka_id=taluka.id,
                district_id=district.id,
                ai_status="queued",
            )
            db.add(complaint)
            db.flush()

            job = ComplaintAIJob(
                complaint_id=complaint.id,
                status="processing",
            )
            db.add(job)
            db.flush()

            self.complaint_id = complaint.id
            self.job_id = job.id
            self.officer_id = officer.id
            db.commit()

    def tearDown(self):
        self.engine.dispose()

    def run_worker(self, service_status="completed"):
        predictions = {
            "profession": {
                "label": "Cardiologist",
                "confidence": 0.95,
                "identifier": "test-profession",
                "version": "test",
            },
            "service": {
                "label": "Appointment",
                "confidence": 0.95,
                "identifier": "test-service",
                "version": "test",
            },
        }

        with (
            patch.object(worker, "SessionLocal", self.Session),
            patch.object(worker, "translate_to_english", return_value="translated complaint"),
            patch.object(worker, "predict_category", return_value=("Healthcare", 0.95)),
            patch.object(inference, "predict", side_effect=lambda stage, text: predictions[stage]),
            patch.object(
                inference,
                "confidence_status",
                side_effect=lambda confidence, threshold: (
                    "manual_review" if confidence < 0.95 and service_status == "manual_review"
                    else service_status if service_status != "completed" and threshold == 0.60
                    else "completed"
                ),
            ),
            patch.object(worker, "retry_or_fail_job") as retry,
        ):
            result = worker.process_job({
                "job_id": self.job_id,
                "complaint_id": self.complaint_id,
            })

        retry.assert_not_called()
        return result

    def test_completed_predictions_assign_exact_capability_officer(self):
        self.assertTrue(self.run_worker())

        with self.Session() as db:
            complaint = db.get(Complaint, self.complaint_id)
            job = db.get(ComplaintAIJob, self.job_id)

            self.assertEqual(complaint.assigned_admin_id, self.officer_id)
            self.assertEqual(complaint.ai_status, "completed")
            self.assertEqual(complaint.status, "healthcare review")
            self.assertEqual(job.status, "completed")
            self.assertEqual(
                db.query(Assignment).filter_by(
                    complaint_id=self.complaint_id,
                    admin_id=self.officer_id,
                    status="assigned",
                ).count(),
                1,
            )
            self.assertEqual(
                db.query(PredictionLog).filter_by(
                    complaint_id=self.complaint_id
                ).count(),
                1,
            )
            self.assertEqual(
                db.query(HealthcarePrediction).filter_by(
                    complaint_id=self.complaint_id
                ).count(),
                2,
            )

    def test_manual_review_prediction_does_not_auto_assign(self):
        self.assertTrue(self.run_worker(service_status="manual_review"))

        with self.Session() as db:
            complaint = db.get(Complaint, self.complaint_id)
            self.assertIsNone(complaint.assigned_admin_id)
            self.assertEqual(complaint.status, "healthcare review")
            self.assertEqual(
                db.query(Assignment).filter_by(
                    complaint_id=self.complaint_id
                ).count(),
                0,
            )


if __name__ == "__main__":
    unittest.main()
