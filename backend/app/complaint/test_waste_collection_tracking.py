import unittest
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.db.db import Base
from backend.app.db.model import (
    Admin,
    Country,
    State,
    District,
    Taluka,
    Village,
    Complaint,
    ComplaintAIJob,
    ComplaintCategory,
    Department,
    OfficerJurisdiction,
    WasteCollection,
)
from backend import worker


class WasteCollectionWorkerTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine)

    def tearDown(self):
        self.engine.dispose()

    def create_case(self, location_type):
        with self.Session() as db:
            department = Department(name="Waste Management")
            category = ComplaintCategory(name="Waste")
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
                username="waste-worker-test",
                email="waste-worker-test@test.local",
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

            complaint = Complaint(
                complaint_text="Garbage collection is required.",
                village_id=village.id,
                taluka_id=taluka.id,
                district_id=district.id,
                waste_location_type=location_type,
                status="pending",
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

            ids = (complaint.id, job.id)
            db.commit()
            return ids

    def process_case(self, complaint_id, job_id):
        with (
            patch.object(worker, "SessionLocal", self.Session),
            patch.object(
                worker,
                "translate_to_english",
                return_value="Garbage collection is required.",
            ),
            patch.object(
                worker,
                "predict_category",
                return_value=("Waste", 0.99),
            ),
            patch.object(worker, "dispatch_water_village_alert"),
            patch.object(worker, "retry_or_fail_job") as retry,
        ):
            result = worker.process_job({
                "job_id": job_id,
                "complaint_id": complaint_id,
            })

        retry.assert_not_called()
        return result

    def test_household_waste_creates_one_assigned_collection_record(self):
        complaint_id, job_id = self.create_case("Household")

        self.assertTrue(self.process_case(complaint_id, job_id))

        with self.Session() as db:
            complaint = db.get(Complaint, complaint_id)
            records = db.query(WasteCollection).filter_by(
                complaint_id=complaint_id
            ).all()

            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].status, "assigned")
            self.assertEqual(
                records[0].assigned_admin_id,
                complaint.assigned_admin_id,
            )
            self.assertEqual(complaint.status, "pending")
            self.assertEqual(complaint.waste_subtype_status, "manual_review")

    def test_public_place_waste_does_not_create_household_collection(self):
        complaint_id, job_id = self.create_case("Public Place")

        self.assertTrue(self.process_case(complaint_id, job_id))

        with self.Session() as db:
            self.assertEqual(
                db.query(WasteCollection).filter_by(
                    complaint_id=complaint_id
                ).count(),
                0,
            )

    def test_unselected_waste_location_does_not_create_collection(self):
        complaint_id, job_id = self.create_case(None)

        self.assertTrue(self.process_case(complaint_id, job_id))

        with self.Session() as db:
            self.assertEqual(
                db.query(WasteCollection).filter_by(
                    complaint_id=complaint_id
                ).count(),
                0,
            )

    def test_collection_table_has_unique_complaint_constraint(self):
        constraints = {
            constraint.name
            for constraint in WasteCollection.__table__.constraints
        }
        self.assertIn(
            "uq_waste_collections_complaint",
            constraints,
        )


if __name__ == "__main__":
    unittest.main()
