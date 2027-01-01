import unittest
from datetime import datetime
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.db.db import Base
from backend.app.db.model import (
    Country, State, District, Taluka, Village,
    User, Complaint, ComplaintAIJob,
    ComplaintCategory, Department,
    PredictionLog, Notification, WaterVillageAlert,
)
from backend import worker
from backend.app.water import inference as water_inference
from backend.app.water import monitoring


class WaterWorkerEndToEndTests(unittest.TestCase):

    def setUp(self):
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine)

        with self.Session() as db:
            country = Country(name="India")
            db.add(country)
            db.flush()

            state = State(name="Maharashtra", country_id=country.id)
            db.add(state)
            db.flush()

            district = District(name="Pune", state_id=state.id)
            db.add(district)
            db.flush()

            taluka = Taluka(name="Haveli", district_id=district.id)
            db.add(taluka)
            db.flush()

            village = Village(name="Test Village", taluka_id=taluka.id)
            other_village = Village(
                name="Other Village",
                taluka_id=taluka.id,
            )
            db.add_all([village, other_village])
            db.flush()

            self.village_id = village.id
            self.other_village_id = other_village.id

            citizen1 = User(
                username="water-test-citizen-1",
                email="water-test-1@test.local",
                password="test",
                role="citizen",
                village_id=village.id,
            )
            citizen2 = User(
                username="water-test-citizen-2",
                email="water-test-2@test.local",
                password="test",
                role="citizen",
                village_id=village.id,
            )
            other_citizen = User(
                username="water-test-other-village",
                email="water-test-other@test.local",
                password="test",
                role="citizen",
                village_id=other_village.id,
            )
            db.add_all([citizen1, citizen2, other_citizen])
            db.flush()

            self.expected_recipient_ids = {
                citizen1.id,
                citizen2.id,
            }
            self.other_recipient_id = other_citizen.id

            category = ComplaintCategory(name="Water")
            department = Department(name="Water")
            db.add_all([category, department])
            db.flush()

            complaint = Complaint(
                complaint_text="There is flooding in our village.",
                address="Test Village, Pune",
                village_id=village.id,
                taluka_id=taluka.id,
                district_id=district.id,
                water_subtype=None,
                ai_status="queued",
                timestamp=datetime(2026, 1, 10, 10, 0, 0),
            )
            db.add(complaint)
            db.flush()

            job = ComplaintAIJob(
                complaint_id=complaint.id,
                status="processing",
                attempts=1,
            )
            db.add(job)
            db.flush()

            self.complaint_id = complaint.id
            self.job_id = job.id
            db.commit()

    def tearDown(self):
        self.engine.dispose()

    def test_real_worker_persists_water_alert_and_notifies_village(self):

        water_prediction = {
            "label": "Flood",
            "confidence": 0.98,
            "status": "completed",
        }

        with (
            patch.object(worker, "SessionLocal", self.Session),
            patch.object(monitoring, "SessionLocal", self.Session),
            patch.object(
                worker,
                "translate_to_english",
                return_value="Flooding in the village",
            ) as translator,
            patch.object(
                worker,
                "predict_category",
                return_value=("Water", 0.99),
            ) as category_predictor,
            patch.object(
                water_inference,
                "predict_water_subtype",
                return_value=water_prediction,
            ) as water_predictor,
            patch.object(
                worker,
                "get_department_name",
                return_value="Water",
            ),
            patch.object(worker, "retry_or_fail_job") as retry,
        ):

            result = worker.process_job({
                "job_id": self.job_id,
                "complaint_id": self.complaint_id,
            })

            self.assertTrue(result)

            translator.assert_called_once()
            category_predictor.assert_called_once()
            water_predictor.assert_called_once()
            retry.assert_not_called()

            with self.Session() as db:
                complaint = db.get(Complaint, self.complaint_id)
                job = db.get(ComplaintAIJob, self.job_id)

                self.assertEqual(complaint.ai_status, "completed")
                self.assertEqual(complaint.water_subtype, "Flood")
                self.assertIsNotNone(complaint.category_id)
                self.assertIsNotNone(complaint.department_id)
                self.assertEqual(job.status, "completed")

                self.assertEqual(
                    db.query(PredictionLog).filter_by(
                        complaint_id=self.complaint_id
                    ).count(),
                    1,
                )

                self.assertEqual(
                    db.query(WaterVillageAlert).filter_by(
                        village_id=self.village_id,
                        subtype="Flood",
                    ).count(),
                    1,
                )

                notifications = db.query(Notification).filter_by(
                    complaint_id=self.complaint_id
                ).all()

                recipient_ids = {
                    notification.user_id
                    for notification in notifications
                }

                self.assertEqual(
                    recipient_ids,
                    self.expected_recipient_ids,
                )
                self.assertNotIn(
                    self.other_recipient_id,
                    recipient_ids,
                )
                self.assertEqual(len(notifications), 2)

                # Simulate a retry after the complaint was completed.
                job.status = "processing"
                db.commit()

            duplicate_result = worker.process_job({
                "job_id": self.job_id,
                "complaint_id": self.complaint_id,
            })

            self.assertTrue(duplicate_result)

            with self.Session() as db:
                self.assertEqual(
                    db.query(WaterVillageAlert).filter_by(
                        village_id=self.village_id,
                        subtype="Flood",
                    ).count(),
                    1,
                )

                self.assertEqual(
                    db.query(Notification).filter_by(
                        complaint_id=self.complaint_id
                    ).count(),
                    2,
                )

                self.assertEqual(
                    db.query(PredictionLog).filter_by(
                        complaint_id=self.complaint_id
                    ).count(),
                    1,
                )


if __name__ == "__main__":
    unittest.main()
