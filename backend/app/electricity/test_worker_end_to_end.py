import unittest
from datetime import datetime
from unittest.mock import patch

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.db.db import Base
from backend.app.db.model import (
    Country, State, District, Taluka, Village,
    Complaint, ComplaintAIJob,
    ComplaintCategory, Department, PredictionLog,
    Admin, OfficerJurisdiction, Assignment,
)
from backend import worker
from backend.app.electricity import inference as electricity_inference
from backend.app.water import inference as water_inference


class ElectricityWorkerEndToEndTests(unittest.TestCase):

    def setUp(self):
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        @event.listens_for(self.engine, "connect")
        def register_num_nonnulls(connection, record):
            connection.create_function(
                "num_nonnulls",
                -1,
                lambda *values: sum(value is not None for value in values),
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
            db.add(village)
            db.flush()

            self.village_id = village.id

            electricity_category = ComplaintCategory(name="Electricity")
            water_category = ComplaintCategory(name="Water")
            electricity_department = Department(name="Electricity")
            water_department = Department(name="Water")

            db.add_all([
                electricity_category,
                water_category,
                electricity_department,
                water_department,
            ])
            db.flush()

            self.electricity_department_id = electricity_department.id
            self.water_department_id = water_department.id

            self.complaint_id = self._create_complaint(
                db,
                village.id,
                "There is no electricity supply in our area.",
            )

            job = ComplaintAIJob(
                complaint_id=self.complaint_id,
                status="processing",
                attempts=1,
            )
            db.add(job)
            db.flush()

            self.job_id = job.id
            db.commit()

    def _create_complaint(self, db, village_id, text):
        complaint = Complaint(
            complaint_text=text,
            address="Test Village, Pune",
            village_id=village_id,
            ai_status="queued",
            priority="medium",
            timestamp=datetime(2026, 1, 10, 10, 0, 0),
        )
        db.add(complaint)
        db.flush()
        return complaint.id

    def tearDown(self):
        self.engine.dispose()

    def run_electricity_job(self, complaint_text, prediction):
        with (
            patch.object(worker, "SessionLocal", self.Session),
            patch.object(
                worker,
                "translate_to_english",
                return_value=complaint_text,
            ),
            patch.object(
                worker,
                "predict_category",
                return_value=("Electricity", 0.98),
            ),
            patch.object(
                electricity_inference,
                "predict_electricity_subtype",
                return_value=prediction,
            ) as specialist,
            patch.object(
                worker,
                "eligible_officers_for_complaint",
                return_value=[],
            ) as eligibility,
            patch.object(worker, "dispatch_water_village_alert"),
            patch.object(worker, "retry_or_fail_job") as retry,
        ):
            result = worker.process_job({
                "job_id": self.job_id,
                "complaint_id": self.complaint_id,
            })

            self.assertTrue(result)
            specialist.assert_called_once()
            retry.assert_not_called()

            self.assertEqual(
                eligibility.call_args.kwargs["department_id"],
                self.electricity_department_id,
            )

        with self.Session() as db:
            return (
                db.get(Complaint, self.complaint_id),
                db.get(ComplaintAIJob, self.job_id),
                db.query(PredictionLog).filter_by(
                    complaint_id=self.complaint_id
                ).count(),
            )


    def _create_routing_officer(self, db, username, department_id):
        officer = Admin(
            username=username,
            email=f"{username}@test.local",
            password="test-hash",
            role="officer",
            verification_status="Approved",
            department_id=department_id,
        )
        db.add(officer)
        db.flush()
        return officer

    def _add_village_grant(self, db, officer, village_id, status="approved"):
        grant = OfficerJurisdiction(
            officer_id=officer.id,
            jurisdiction_level="village",
            village_id=village_id,
            approval_status=status,
        )
        db.add(grant)
        db.flush()
        return grant

    def _run_job_with_real_routing(self):
        prediction = {
            "label": "Electricity Absence",
            "predicted_label": "Electricity Absence",
            "confidence": 0.98,
            "status": "completed",
        }

        with (
            patch.object(worker, "SessionLocal", self.Session),
            patch.object(
                worker,
                "translate_to_english",
                return_value="There is no electricity supply in our area.",
            ),
            patch.object(
                worker,
                "predict_category",
                return_value=("Electricity", 0.98),
            ),
            patch.object(
                electricity_inference,
                "predict_electricity_subtype",
                return_value=prediction,
            ),
            patch.object(worker, "dispatch_water_village_alert"),
            patch.object(worker, "retry_or_fail_job") as retry,
        ):
            result = worker.process_job({
                "job_id": self.job_id,
                "complaint_id": self.complaint_id,
            })

            self.assertTrue(result)
            retry.assert_not_called()

    def test_real_routing_assigns_only_approved_matching_electricity_officer(self):
        with self.Session() as db:
            complaint_village = db.get(Village, self.village_id)
            sibling_village = Village(
                name="Sibling Village",
                taluka_id=complaint_village.taluka_id,
            )
            db.add(sibling_village)
            db.flush()

            eligible = self._create_routing_officer(
                db, "eligible_electricity", self.electricity_department_id
            )
            sibling_officer = self._create_routing_officer(
                db, "sibling_electricity", self.electricity_department_id
            )
            wrong_department = self._create_routing_officer(
                db, "wrong_department", self.water_department_id
            )

            self._add_village_grant(db, eligible, self.village_id)
            self._add_village_grant(db, sibling_officer, sibling_village.id)
            self._add_village_grant(db, wrong_department, self.village_id)

            eligible_id = eligible.id
            db.commit()

        self._run_job_with_real_routing()

        with self.Session() as db:
            complaint = db.get(Complaint, self.complaint_id)
            assignments = (
                db.query(Assignment)
                .filter(Assignment.complaint_id == self.complaint_id)
                .all()
            )

            assigned_ids = {item.admin_id for item in assignments}

            self.assertEqual(assigned_ids, {eligible_id})
            self.assertEqual(complaint.assigned_admin_id, eligible_id)
            self.assertEqual(complaint.department_id, self.electricity_department_id)

    def test_real_routing_leaves_complaint_unassigned_without_approved_grant(self):
        with self.Session() as db:
            officer = self._create_routing_officer(
                db, "pending_electricity", self.electricity_department_id
            )
            self._add_village_grant(
                db, officer, self.village_id, status="pending"
            )
            db.commit()

        self._run_job_with_real_routing()

        with self.Session() as db:
            complaint = db.get(Complaint, self.complaint_id)
            assignment_count = (
                db.query(Assignment)
                .filter(Assignment.complaint_id == self.complaint_id)
                .count()
            )

            self.assertIsNone(complaint.assigned_admin_id)
            self.assertEqual(assignment_count, 0)

    def test_electricity_absence_is_persisted_and_routed(self):
        complaint, job, log_count = self.run_electricity_job(
            "There is no electricity supply in our area.",
            {
                "label": "Electricity Absence",
                "predicted_label": "Electricity Absence",
                "confidence": 0.98,
                "status": "completed",
            },
        )

        self.assertEqual(complaint.ai_status, "completed")
        self.assertEqual(complaint.electricity_subtype, "Electricity Absence")
        self.assertEqual(complaint.electricity_subtype_status, "classified")
        self.assertFalse(complaint.electricity_review_required)
        self.assertIsNone(complaint.electricity_review_reason)
        self.assertEqual(complaint.priority, "medium")
        self.assertIsNotNone(complaint.category_id)
        self.assertEqual(
            complaint.department_id,
            self.electricity_department_id,
        )
        self.assertEqual(job.status, "completed")
        self.assertEqual(log_count, 1)

    def test_electricity_damage_is_persisted(self):
        complaint, job, log_count = self.run_electricity_job(
            "An electric pole and wire are damaged.",
            {
                "label": "Electricity Damage",
                "predicted_label": "Electricity Damage",
                "confidence": 0.96,
                "status": "completed",
            },
        )

        self.assertEqual(complaint.ai_status, "completed")
        self.assertEqual(complaint.electricity_subtype, "Electricity Damage")
        self.assertEqual(complaint.electricity_subtype_status, "classified")
        self.assertFalse(complaint.electricity_review_required)
        self.assertEqual(job.status, "completed")
        self.assertEqual(log_count, 1)

    def test_possible_live_wire_hazard_requires_review_and_high_priority(self):
        complaint, job, log_count = self.run_electricity_job(
            "A fallen live wire is lying on the road.",
            {
                "label": "Electricity Damage",
                "predicted_label": "Electricity Damage",
                "confidence": 0.97,
                "status": "completed",
            },
        )

        self.assertEqual(complaint.electricity_subtype, "Electricity Damage")
        self.assertEqual(complaint.electricity_subtype_status, "classified")
        self.assertTrue(complaint.electricity_review_required)
        self.assertEqual(
            complaint.electricity_review_reason,
            "possible_live_wire_hazard",
        )
        self.assertEqual(complaint.priority, "high")
        self.assertEqual(job.status, "completed")
        self.assertEqual(log_count, 1)

    def test_specialist_failure_marks_complaint_for_manual_review(self):
        with (
            patch.object(worker, "SessionLocal", self.Session),
            patch.object(
                worker,
                "translate_to_english",
                return_value="There is no electricity supply.",
            ),
            patch.object(
                worker,
                "predict_category",
                return_value=("Electricity", 0.98),
            ),
            patch.object(
                electricity_inference,
                "predict_electricity_subtype",
                side_effect=RuntimeError("Test model failure"),
            ),
            patch.object(
                worker,
                "eligible_officers_for_complaint",
                return_value=[],
            ),
            patch.object(worker, "dispatch_water_village_alert"),
            patch.object(worker, "retry_or_fail_job") as retry,
        ):
            result = worker.process_job({
                "job_id": self.job_id,
                "complaint_id": self.complaint_id,
            })

            self.assertTrue(result)
            retry.assert_not_called()

        with self.Session() as db:
            complaint = db.get(Complaint, self.complaint_id)
            job = db.get(ComplaintAIJob, self.job_id)

            self.assertEqual(complaint.ai_status, "completed")
            self.assertIsNone(complaint.electricity_subtype)
            self.assertEqual(
                complaint.electricity_subtype_status,
                "unavailable",
            )
            self.assertTrue(complaint.electricity_review_required)
            self.assertEqual(
                complaint.electricity_review_reason,
                "electricity_model_unavailable",
            )
            self.assertEqual(job.status, "completed")

    def test_non_electricity_complaint_does_not_call_electricity_model(self):
        with (
            patch.object(worker, "SessionLocal", self.Session),
            patch.object(
                worker,
                "translate_to_english",
                return_value="There is flooding in our village.",
            ),
            patch.object(
                worker,
                "predict_category",
                return_value=("Water", 0.99),
            ),
            patch.object(
                electricity_inference,
                "predict_electricity_subtype",
            ) as electricity_predictor,
            patch.object(
                water_inference,
                "predict_water_subtype",
                return_value={
                    "label": "Flood",
                    "confidence": 0.98,
                    "status": "completed",
                },
            ),
            patch.object(worker, "get_department_name", return_value="Water"),
            patch.object(
                worker,
                "eligible_officers_for_complaint",
                return_value=[],
            ),
            patch.object(worker, "dispatch_water_village_alert"),
            patch.object(worker, "retry_or_fail_job") as retry,
        ):
            result = worker.process_job({
                "job_id": self.job_id,
                "complaint_id": self.complaint_id,
            })

            self.assertTrue(result)
            electricity_predictor.assert_not_called()
            retry.assert_not_called()

        with self.Session() as db:
            complaint = db.get(Complaint, self.complaint_id)

            self.assertEqual(complaint.water_subtype, "Flood")
            self.assertIsNone(complaint.electricity_subtype)
            self.assertIsNone(complaint.electricity_subtype_status)


if __name__ == "__main__":
    unittest.main()


