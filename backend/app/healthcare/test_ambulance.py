import unittest
from datetime import datetime, timezone
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.db.db import Base
from backend.app.db.model import (
    User, Admin, Complaint, ComplaintCategory, Hospital, HospitalService,
    HospitalAssignment, Ambulance, AmbulanceCrew, AmbulanceAssignment,
    AmbulanceGPSHistory,
)
from backend.app.healthcare.ambulance_api import (
    assign_ambulance, transition_dispatch, update_gps, crew_assignments,
    DispatchRequest, GPSUpdate,
)


class AmbulanceWorkflowTests(unittest.TestCase):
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
        for model in (AmbulanceGPSHistory, AmbulanceAssignment, AmbulanceCrew, Ambulance,
                      HospitalAssignment, HospitalService, Hospital, Complaint, ComplaintCategory, Admin, User):
            self.db.query(model).delete()
        self.db.commit()
        citizen = User(username="Citizen", email="citizen-ambulance@example.test", password="hash", role="citizen")
        owner = User(username="Hospital owner", email="owner-ambulance@example.test", password="hash", role="citizen")
        crew = User(username="Paramedic", email="crew-ambulance@example.test", password="hash", role="citizen")
        self.db.add_all([citizen, owner, crew])
        self.db.flush()
        self.citizen_id, self.owner_id, self.crew_id = citizen.id, owner.id, crew.id
        officer = Admin(
            username="Hospital officer",
            email="officer-ambulance@example.test",
            password="hash",
            role="officer",
            verification_status="Approved",
        )
        self.db.add(officer)
        self.db.flush()
        self.officer_id = officer.id
        category = ComplaintCategory(name="Health")
        self.db.add(category)
        self.db.flush()
        complaint = Complaint(user_id=citizen.id, category_id=category.id, complaint_text="Emergency fixture",
                              address="Test location", latitude=18.5, longitude=73.8)
        self.db.add(complaint)
        self.db.flush()
        self.complaint_id = complaint.id
        hospital = Hospital(registered_by_officer_id=self.officer_id,
                            name="Fixture hospital", address="Test address",
                            latitude=18.51, longitude=73.81, phone="12345678",
                            verification_status="Approved")
        self.db.add(hospital)
        self.db.flush()
        self.hospital_id = hospital.id
        self.db.add_all([
            HospitalService(hospital_id=hospital.id, service_type="Ambulance", description="Fixture",
                            professions='["Paramedic"]', availability="Available", capacity=2,
                            verification_status="Verified"),
            HospitalAssignment(complaint_id=complaint.id, hospital_id=hospital.id,
                               service_type="Ambulance", status="assigned"),
        ])
        ambulance = Ambulance(hospital_id=hospital.id, vehicle_number="TEST-AMB-9", vehicle_type="Fixture van",
                              capacity=2, capabilities="[]", verification_status="Verified", availability="Available")
        self.db.add(ambulance)
        self.db.flush()
        self.ambulance_id = ambulance.id
        self.db.add(AmbulanceCrew(ambulance_id=ambulance.id, user_id=crew.id,
                                  crew_role="Paramedic", verification_status="Verified"))
        self.db.commit()

    def tearDown(self):
        self.db.close()

    def test_dispatch_is_eligible_and_duplicate_active_dispatch_is_rejected(self):
        request = SimpleNamespace(session={"admin_id": self.officer_id})
        result = assign_ambulance(DispatchRequest(complaint_id=self.complaint_id, ambulance_id=self.ambulance_id), request, self.db)
        self.assertEqual(result["route_status"], "unavailable")
        self.assertIsNone(result["route"])
        with self.assertRaises(HTTPException) as error:
            assign_ambulance(DispatchRequest(complaint_id=self.complaint_id, ambulance_id=self.ambulance_id), request, self.db)
        self.assertEqual(error.exception.status_code, 409)
        self.assertEqual(self.db.query(AmbulanceAssignment).count(), 1)

    def test_only_verified_crew_can_publish_real_gps(self):
        request = SimpleNamespace(session={"admin_id": self.officer_id})
        dispatch = assign_ambulance(DispatchRequest(complaint_id=self.complaint_id, ambulance_id=self.ambulance_id), request, self.db)
        payload = GPSUpdate(latitude=18.52, longitude=73.82, accuracy_m=14.0, recorded_at=datetime.now(timezone.utc))
        with self.assertRaises(HTTPException) as error:
            update_gps(self.ambulance_id, payload, request, self.db)
        self.assertEqual(error.exception.status_code, 403)
        crew_request = SimpleNamespace(session={"user_id": self.crew_id})
        result = update_gps(self.ambulance_id, payload, crew_request, self.db)
        self.assertFalse(result["stale"])
        self.assertEqual(self.db.query(AmbulanceGPSHistory).filter_by(assignment_id=dispatch["assignment_id"]).count(), 1)

    def test_dispatch_status_transitions_are_validated(self):
        request = SimpleNamespace(session={"admin_id": self.officer_id})
        dispatch = assign_ambulance(DispatchRequest(complaint_id=self.complaint_id, ambulance_id=self.ambulance_id), request, self.db)
        changed = transition_dispatch(dispatch["assignment_id"], "Dispatched", request, self.db)
        self.assertEqual(changed["status"], "Dispatched")
        with self.assertRaises(HTTPException) as error:
            transition_dispatch(dispatch["assignment_id"], "Completed", request, self.db)
        self.assertEqual(error.exception.status_code, 409)


    def test_dispatch_access_is_limited_to_assigned_crew(self):
        owner_request = SimpleNamespace(session={"admin_id": self.officer_id})
        dispatch = assign_ambulance(
            DispatchRequest(complaint_id=self.complaint_id, ambulance_id=self.ambulance_id),
            owner_request, self.db
        )

        assignment = self.db.get(AmbulanceAssignment, dispatch["assignment_id"])
        self.assertIsNotNone(assignment.crew_id)

        second_user = User(
            username="Second paramedic",
            email="second-crew@example.test",
            password="hash",
            role="citizen",
        )
        self.db.add(second_user)
        self.db.flush()
        self.db.add(AmbulanceCrew(
            ambulance_id=self.ambulance_id,
            user_id=second_user.id,
            crew_role="Paramedic",
            verification_status="Verified",
        ))
        self.db.commit()

        second_request = SimpleNamespace(session={"user_id": second_user.id})
        payload = GPSUpdate(
            latitude=18.53,
            longitude=73.83,
            accuracy_m=10.0,
            recorded_at=datetime.now(timezone.utc),
        )

        with self.assertRaises(HTTPException) as gps_error:
            update_gps(self.ambulance_id, payload, second_request, self.db)
        self.assertEqual(gps_error.exception.status_code, 409)

        with self.assertRaises(HTTPException) as status_error:
            transition_dispatch(dispatch["assignment_id"], "Dispatched", second_request, self.db)
        self.assertEqual(status_error.exception.status_code, 404)

        self.assertEqual(crew_assignments(second_request, self.db), [])
        original_request = SimpleNamespace(session={"user_id": self.crew_id})
        self.assertEqual(len(crew_assignments(original_request, self.db)), 1)

    def test_busy_crew_member_is_skipped_across_ambulances(self):
        # First crew is already busy on another ambulance.
        first_dispatch = assign_ambulance(
            DispatchRequest(complaint_id=self.complaint_id, ambulance_id=self.ambulance_id),
            SimpleNamespace(session={"admin_id": self.officer_id}), self.db
        )
        first_assignment = self.db.get(AmbulanceAssignment, first_dispatch["assignment_id"])
        self.assertEqual(first_assignment.crew_id,
                         self.db.query(AmbulanceCrew).filter_by(user_id=self.crew_id).first().id)

        second_citizen = User(
            username="Second citizen", email="second-citizen@example.test",
            password="hash", role="citizen"
        )
        second_crew_user = User(
            username="Second paramedic", email="second-paramedic@example.test",
            password="hash", role="citizen"
        )
        self.db.add_all([second_citizen, second_crew_user])
        self.db.flush()

        second_complaint = Complaint(
            user_id=second_citizen.id,
            category_id=self.db.query(ComplaintCategory).filter_by(name="Health").first().id,
            complaint_text="Second emergency",
            address="Another location", latitude=18.6, longitude=73.9,
        )
        second_ambulance = Ambulance(
            hospital_id=self.hospital_id, vehicle_number="TEST-AMB-10",
            vehicle_type="Fixture van", capacity=2, capabilities="[]",
            verification_status="Verified", availability="Available",
        )
        self.db.add_all([second_complaint, second_ambulance])
        self.db.flush()

        self.db.add_all([
            HospitalAssignment(
                complaint_id=second_complaint.id, hospital_id=self.hospital_id,
                service_type="Ambulance", status="assigned"
            ),
            AmbulanceCrew(
                ambulance_id=second_ambulance.id, user_id=self.crew_id,
                crew_role="Paramedic", verification_status="Verified"
            ),
            AmbulanceCrew(
                ambulance_id=second_ambulance.id, user_id=second_crew_user.id,
                crew_role="Paramedic", verification_status="Verified"
            ),
        ])
        self.db.commit()

        result = assign_ambulance(
            DispatchRequest(complaint_id=second_complaint.id, ambulance_id=second_ambulance.id),
            SimpleNamespace(session={"admin_id": self.officer_id}), self.db
        )
        selected = self.db.get(AmbulanceAssignment, result["assignment_id"])
        selected_crew = self.db.get(AmbulanceCrew, selected.crew_id)

        self.assertEqual(selected_crew.user_id, second_crew_user.id)
        self.assertNotEqual(selected_crew.user_id, self.crew_id)

    def test_non_health_complaint_cannot_be_dispatched(self):
        category = ComplaintCategory(name="Infrastructure")
        self.db.add(category)
        self.db.flush()

        complaint = Complaint(
            user_id=self.citizen_id,
            category_id=category.id,
            complaint_text="Road damage",
            address="Test location",
            latitude=18.5,
            longitude=73.8,
        )
        self.db.add(complaint)
        self.db.commit()

        request = SimpleNamespace(session={"admin_id": self.officer_id})
        with self.assertRaises(HTTPException) as error:
            assign_ambulance(
                DispatchRequest(
                    complaint_id=complaint.id,
                    ambulance_id=self.ambulance_id,
                ),
                request,
                self.db,
            )
        self.assertEqual(error.exception.status_code, 404)


if __name__ == "__main__":
    unittest.main()
