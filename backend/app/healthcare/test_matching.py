import json
import unittest
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from fastapi import HTTPException

from backend.app.db.db import Base
from backend.app.db.model import (
    User, Complaint, ComplaintCategory, HealthcarePrediction, Hospital,
    HospitalService, HospitalAssignment, Notification, Admin,
    Ambulance, AmbulanceCrew, AmbulanceAssignment,
)
from backend.app.healthcare.api import (
    eligible_hospitals, match_hospitals, assign_hospital,
    manual_healthcare_review, AssignmentRequest, HealthcareManualReview,
)


class HealthcareMatchingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(cls.engine)
        cls.Session = sessionmaker(bind=cls.engine, autoflush=False, autocommit=False)

    @classmethod
    def tearDownClass(cls):
        Base.metadata.drop_all(cls.engine)
        cls.engine.dispose()

    def setUp(self):
        self.db = self.Session()
        self.db.query(Notification).delete()
        self.db.query(HospitalAssignment).delete()
        self.db.query(HospitalService).delete()
        self.db.query(Hospital).delete()
        self.db.query(HealthcarePrediction).delete()
        self.db.query(Complaint).delete()
        self.db.query(ComplaintCategory).delete()
        self.db.query(User).delete()
        self.db.commit()
        user = User(username="Test citizen", email="citizen@example.test", password="hash", role="citizen")
        self.db.add(user)
        self.db.flush()
        self.user_id = user.id
        category = ComplaintCategory(name="Health")
        self.db.add(category)
        self.db.flush()
        self.complaint = Complaint(user_id=user.id, category_id=category.id, complaint_text="Test complaint",
                                  address="Test area", latitude=18.5, longitude=73.8, status="healthcare review")
        self.db.add(self.complaint)
        self.db.flush()
        self.db.add_all([
            HealthcarePrediction(complaint_id=self.complaint.id, model_stage="profession", label="Cardiologist", status="completed"),
            HealthcarePrediction(complaint_id=self.complaint.id, model_stage="service", label="Appointment", status="completed"),
        ])
        self.db.commit()

    def tearDown(self):
        self.db.close()

    def add_hospital(self, name, tier="low", rating=4.5, *, verified=True, availability="Available", profession="Cardiologist", capacity=20):
        user = User(username=name, email=f"{name.lower().replace(' ', '')}@example.test", password="hash", role="citizen")
        self.db.add(user)
        self.db.flush()
        hospital = Hospital(owner_user_id=user.id, name=name, address="Real test fixture address",
                            latitude=18.51, longitude=73.81, phone="12345678",
                            verification_status="Approved", subscription_tier=tier, official_rating=rating)
        self.db.add(hospital)
        self.db.flush()
        self.db.add(HospitalService(hospital_id=hospital.id, service_type="Appointment",
                                    description="Test fixture service", professions=json.dumps([profession]),
                                    availability=availability, capacity=capacity,
                                    verification_status="Verified" if verified else "Pending"))
        self.db.flush()
        return hospital

    def test_safety_eligibility_precedes_deterministic_commercial_ranking(self):
        high_high = self.add_hospital("High high", "high", 4.8)
        low_high = self.add_hospital("Low high", "low", 4.7)
        low_low = self.add_hospital("Low low", "low", 3.2)
        high_low = self.add_hospital("High low", "high", 3.1)
        self.add_hospital("Not verified", "high", 5.0, verified=False)
        self.add_hospital("Unavailable", "high", 5.0, availability="Temporarily Unavailable")
        self.add_hospital("Wrong profession", "high", 5.0, profession="Dentist")
        self.add_hospital("No capacity", "high", 5.0, capacity=0)
        ranked = eligible_hospitals(self.db, self.complaint, "Cardiologist", "Appointment")
        self.assertEqual([item["id"] for item in ranked], [high_high.id, low_high.id, low_low.id, high_low.id])

    def test_initial_matching_response_is_limited_to_ten_real_records(self):
        for index in range(12):
            self.add_hospital(f"Fixture {index}", "low", 4.1)
        result = match_hospitals(self.complaint.id, SimpleNamespace(session={"user_id": self.user_id}), db=self.db)
        self.assertEqual(result["total"], 12)
        self.assertEqual(len(result["items"]), 10)
        self.assertEqual(result["citizen_location"], {"latitude": 18.5, "longitude": 73.8})

    def test_assignment_is_idempotent_and_notifies_only_selected_hospital(self):
        selected = self.add_hospital("Selected", "low", 4.5)
        request = SimpleNamespace(session={"user_id": self.user_id})
        payload = AssignmentRequest(hospital_id=selected.id, idempotency_key="request-key-0001")
        first = assign_hospital(self.complaint.id, payload, request, self.db)
        second = assign_hospital(self.complaint.id, payload, request, self.db)
        self.assertEqual(first, second)
        self.assertEqual(self.db.query(HospitalAssignment).count(), 1)
        notifications = self.db.query(Notification).all()
        self.assertEqual(len(notifications), 1)
        self.assertEqual(notifications[0].user_id, selected.owner_user_id)
        other = User(username="Other citizen", email="other-citizen@example.test", password="hash", role="citizen")
        self.db.add(other)
        self.db.commit()
        with self.assertRaises(HTTPException) as error:
            assign_hospital(self.complaint.id, payload, SimpleNamespace(session={"user_id": other.id}), self.db)
        self.assertEqual(error.exception.status_code, 404)

    def test_idempotency_key_cannot_be_reused_for_another_hospital(self):
        first_hospital = self.add_hospital("Idempotency First")
        second_hospital = self.add_hospital("Idempotency Second")
        request = SimpleNamespace(session={"user_id": self.user_id})
        payload = AssignmentRequest(
            hospital_id=first_hospital.id,
            idempotency_key="shared-request-key-01",
        )
        assign_hospital(self.complaint.id, payload, request, self.db)

        reused_payload = AssignmentRequest(
            hospital_id=second_hospital.id,
            idempotency_key="shared-request-key-01",
        )
        with self.assertRaises(HTTPException) as error:
            assign_hospital(self.complaint.id, reused_payload, request, self.db)

        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(self.db.query(HospitalAssignment).count(), 1)

    def test_service_without_capacity_cannot_be_assigned(self):
        hospital = self.add_hospital("Unknown Capacity", capacity=None)
        ranked = eligible_hospitals(
            self.db, self.complaint, "Cardiologist", "Appointment"
        )
        self.assertNotIn(hospital.id, [item["id"] for item in ranked])

        request = SimpleNamespace(session={"user_id": self.user_id})
        payload = AssignmentRequest(
            hospital_id=hospital.id,
            idempotency_key="unknown-capacity-key-01",
        )
        with self.assertRaises(HTTPException) as error:
            assign_hospital(self.complaint.id, payload, request, self.db)

        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(self.db.query(HospitalAssignment).count(), 0)

    def test_citizen_cannot_match_another_users_complaint(self):
        with self.assertRaises(HTTPException) as error:
            match_hospitals(self.complaint.id, SimpleNamespace(session={"user_id": -1}), db=self.db)
        self.assertEqual(error.exception.status_code, 401)

    def test_low_confidence_prediction_allows_provisional_matches_but_blocks_assignment(self):
        hospital = self.add_hospital("Provisional fixture", "low", 4.5)

        self.db.query(HealthcarePrediction).filter_by(
            complaint_id=self.complaint.id
        ).update({"status": "review_required"})
        self.db.commit()

        request = SimpleNamespace(session={"user_id": self.user_id})

        result = match_hospitals(
            self.complaint.id,
            request,
            db=self.db,
        )

        self.assertTrue(result["is_provisional"])
        self.assertEqual(result["review_status"], "pending_officer_review")
        self.assertEqual(result["profession_status"], "review_required")
        self.assertEqual(result["service_status"], "review_required")
        self.assertIn(hospital.id, [item["id"] for item in result["items"]])

        payload = AssignmentRequest(
            hospital_id=hospital.id,
            idempotency_key="provisional-block-key-01",
        )

        with self.assertRaises(HTTPException) as error:
            assign_hospital(self.complaint.id, payload, request, self.db)

        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(self.db.query(HospitalAssignment).count(), 0)
    def test_admin_manual_review_persists_auditable_labels(self):
        owner = User(username="Hospital owner", email="owner@example.test", password="hash", role="citizen")
        self.db.add(owner)
        self.db.flush()
        hospital = Hospital(owner_user_id=owner.id, name="Review fixture", address="Fixture address",
                            latitude=18.5, longitude=73.8, phone="12345678", verification_status="Pending")
        self.db.add(hospital)
        self.db.flush()
        self.db.add(HospitalService(hospital_id=hospital.id, service_type="Appointment", professions='["Cardiologist"]'))
        reviewer = Admin(username="Platform reviewer", email="reviewer@example.test", password="hash", role="platform_admin")
        self.db.add(reviewer)
        self.db.commit()
        result = manual_healthcare_review(
            self.complaint.id,
            HealthcareManualReview(profession="Cardiologist", service="Appointment", remarks="Manual routing review"),
            SimpleNamespace(session={"admin_id": reviewer.id}), self.db,
        )
        self.assertEqual(result["status"], "manually_reviewed")
        self.assertEqual(self.db.query(HealthcarePrediction).filter_by(complaint_id=self.complaint.id, status="manually_reviewed").count(), 2)

    def test_manual_review_requires_admin_session(self):
        with self.assertRaises(HTTPException) as error:
            manual_healthcare_review(
                self.complaint.id,
                HealthcareManualReview(profession="Cardiologist", service="Appointment", remarks="Review"),
                SimpleNamespace(session={"user_id": self.user_id}), self.db,
            )
        self.assertEqual(error.exception.status_code, 403)

    def test_ambulance_service_requires_verified_available_vehicle_and_crew(self):
        self.db.query(HealthcarePrediction).filter_by(complaint_id=self.complaint.id, model_stage="service").update({"label": "Ambulance"})
        hospital = self.add_hospital("Ambulance provider", "low", 4.5)
        service = self.db.query(HospitalService).filter_by(hospital_id=hospital.id).first()
        service.service_type = "Ambulance"
        ambulance = Ambulance(hospital_id=hospital.id, vehicle_number="TEST-AMB-01", vehicle_type="Test fixture",
                              capacity=1, verification_status="Verified", availability="Available")
        crew_user = User(username="Crew fixture", email="crew@example.test", password="hash", role="citizen")
        self.db.add_all([ambulance, crew_user])
        self.db.flush()
        self.db.add(AmbulanceCrew(ambulance_id=ambulance.id, user_id=crew_user.id,
                                  crew_role="Paramedic", verification_status="Verified"))
        self.db.commit()
        rows = eligible_hospitals(self.db, self.complaint, "Cardiologist", "Ambulance")
        self.assertEqual([row["id"] for row in rows], [hospital.id])
        active = AmbulanceAssignment(complaint_id=self.complaint.id, ambulance_id=ambulance.id, status="Assigned")
        self.db.add(active)
        self.db.commit()
        self.assertEqual(eligible_hospitals(self.db, self.complaint, "Cardiologist", "Ambulance"), [])


if __name__ == "__main__":
    unittest.main()
