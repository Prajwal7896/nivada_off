import unittest

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.db.db import Base
from backend.app.db.model import (
    Admin,
    Assignment,
    Complaint,
    Country,
    State,
    District,
    Taluka,
    Village,
    Department,
    HealthcarePrediction,
    OfficerHealthcareCapability,
    OfficerJurisdiction,
)
from backend.app.healthcare.capability_matching import (
    assign_healthcare_officer,
    retry_unassigned_manually_reviewed_complaints,
    select_healthcare_officer,
)
from backend.app.services.jurisdiction_eligibility import (
    eligible_officers_for_complaint,
    officer_has_approved_jurisdiction,
)


class OfficerCapabilityMatchingTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )

        @event.listens_for(self.engine, "connect")
        def register_postgres_compatibility(dbapi_connection, connection_record):
            dbapi_connection.create_function(
                "num_nonnulls",
                -1,
                lambda *values: sum(value is not None for value in values),
            )

        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine)
        self.db = self.Session()

        department = Department(name="Health")
        self.db.add(department)
        self.db.flush()
        self.department_id = department.id

        # Build a real geographic hierarchy for every test.
        country = Country(name="Test Country")
        self.db.add(country)
        self.db.flush()

        state = State(name="Test State", country_id=country.id)
        self.db.add(state)
        self.db.flush()

        district = District(name="Test District", state_id=state.id)
        self.db.add(district)
        self.db.flush()

        taluka = Taluka(name="Test Taluka", district_id=district.id)
        self.db.add(taluka)
        self.db.flush()

        village = Village(name="Test Village", taluka_id=taluka.id)
        sibling_village = Village(
            name="Sibling Village",
            taluka_id=taluka.id,
        )
        self.db.add_all([village, sibling_village])
        self.db.flush()

        self.geo = {
            "country_id": country.id,
            "state_id": state.id,
            "district_id": district.id,
            "taluka_id": taluka.id,
            "village_id": village.id,
        }
        self.sibling_village_id = sibling_village.id

    def tearDown(self):
        self.db.close()
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    def make_complaint(self, **overrides):
        values = {
            "department_id": self.department_id,
            "status": "healthcare review",
            "complaint_text": "Test healthcare complaint",
            **self.geo,
        }
        values.update(overrides)

        complaint = Complaint(**values)
        self.db.add(complaint)
        self.db.flush()
        return complaint

    def add_grant(
        self,
        officer,
        level="village",
        status="approved",
        location_id=None,
    ):
        field = f"{level}_id"
        if location_id is None:
            location_id = self.geo[field]

        grant = OfficerJurisdiction(
            officer_id=officer.id,
            jurisdiction_level=level,
            approval_status=status,
            **{field: location_id},
        )
        self.db.add(grant)
        self.db.flush()
        return grant

    def add_officer(
        self,
        name,
        profession="Cardiologist",
        service="Appointment",
        status="Approved",
        role="officer",
        department_id=None,
        grant_level="village",
        grant_status="approved",
        create_grant=True,
        grant_location_id=None,
    ):
        officer = Admin(
            username=name,
            email=f"{name.lower()}@test.local",
            password="test-hash",
            role=role,
            verification_status=status,
            department_id=(
                department_id
                if department_id is not None
                else self.department_id
            ),
            # These legacy fields must never authorize assignment.
            country_id=self.geo["country_id"],
            state_id=self.geo["state_id"],
            district_id=self.geo["district_id"],
            taluka_id=self.geo["taluka_id"],
            village_id=self.geo["village_id"],
        )
        self.db.add(officer)
        self.db.flush()

        self.db.add(
            OfficerHealthcareCapability(
                officer_id=officer.id,
                profession=profession,
                service=service,
            )
        )
        self.db.flush()

        if create_grant:
            self.add_grant(
                officer,
                level=grant_level,
                status=grant_status,
                location_id=grant_location_id,
            )

        return officer

    def match(
        self,
        complaint=None,
        profession="Cardiologist",
        service="Appointment",
    ):
        if complaint is None:
            complaint = self.make_complaint()

        return select_healthcare_officer(
            db=self.db,
            complaint=complaint,
            profession=profession,
            service=service,
        )

    def test_exact_profession_and_service_pair_matches(self):
        officer = self.add_officer("exact")
        complaint = self.make_complaint()
        self.db.commit()

        selected = self.match(complaint=complaint)

        self.assertIsNotNone(selected)
        self.assertEqual(selected.id, officer.id)

    def test_wrong_profession_or_service_does_not_match(self):
        self.add_officer("wrong-profession", profession="Dentist")
        self.add_officer("wrong-service", service="Surgery")
        complaint = self.make_complaint()
        self.db.commit()

        self.assertIsNone(self.match(complaint=complaint))

    def test_all_five_approved_jurisdiction_levels_are_eligible(self):
        levels = ("country", "state", "district", "taluka", "village")
        officers = [
            self.add_officer(
                f"scope-{level}",
                grant_level=level,
            )
            for level in levels
        ]
        complaint = self.make_complaint()
        self.db.commit()

        eligible = eligible_officers_for_complaint(
            self.db,
            complaint,
            department_id=self.department_id,
            profession="Cardiologist",
            service="Appointment",
        )
        eligible_ids = {officer.id for officer in eligible}

        self.assertEqual(
            eligible_ids,
            {officer.id for officer in officers},
        )

    def test_same_grant_changes_eligibility_when_approved_and_revoked(self):
        officer = self.add_officer(
            "approval-transition",
            grant_status="pending",
        )
        complaint = self.make_complaint()

        grant = (
            self.db.query(OfficerJurisdiction)
            .filter(OfficerJurisdiction.officer_id == officer.id)
            .one()
        )

        def eligible_ids():
            return {
                item.id
                for item in eligible_officers_for_complaint(
                    self.db,
                    complaint,
                    department_id=self.department_id,
                    profession="Cardiologist",
                    service="Appointment",
                )
            }

        # Pending jurisdiction must not authorize assignment.
        self.assertEqual(grant.approval_status, "pending")
        self.assertNotIn(officer.id, eligible_ids())

        # Approval of the same grant must authorize the matching village.
        grant.approval_status = "approved"
        self.db.flush()

        self.assertIn(officer.id, eligible_ids())

        # Revocation must immediately remove assignment eligibility.
        grant.approval_status = "revoked"
        self.db.flush()

        self.assertNotIn(officer.id, eligible_ids())
    def test_officer_access_accepts_all_five_approved_levels(self):
        levels = ("country", "state", "district", "taluka", "village")

        for level in levels:
            with self.subTest(level=level):
                officer = self.add_officer(
                    f"access-{level}",
                    grant_level=level,
                )
                complaint = self.make_complaint()

                self.assertTrue(
                    officer_has_approved_jurisdiction(
                        self.db, officer.id, complaint
                    )
                )

    def test_officer_access_rejects_unapproved_grants(self):
        for status in ("pending", "rejected", "revoked"):
            with self.subTest(status=status):
                officer = self.add_officer(
                    f"access-{status}",
                    grant_status=status,
                )
                complaint = self.make_complaint()

                self.assertFalse(
                    officer_has_approved_jurisdiction(
                        self.db, officer.id, complaint
                    )
                )

    def test_officer_access_rejects_another_officers_grant(self):
        officer = self.add_officer("access-owner")
        another_officer = self.add_officer(
            "access-other",
            create_grant=False,
        )
        complaint = self.make_complaint()

        self.assertTrue(
            officer_has_approved_jurisdiction(
                self.db, officer.id, complaint
            )
        )
        self.assertFalse(
            officer_has_approved_jurisdiction(
                self.db, another_officer.id, complaint
            )
        )

    def test_officer_access_rejects_sibling_village(self):
        officer = self.add_officer(
            "access-sibling",
            grant_location_id=self.sibling_village_id,
        )
        complaint = self.make_complaint()

        self.assertFalse(
            officer_has_approved_jurisdiction(
                self.db, officer.id, complaint
            )
        )

    def test_officer_access_rejects_missing_or_inconsistent_geography(self):
        officer = self.add_officer("access-invalid")

        missing = self.make_complaint(
            country_id=None,
            state_id=None,
            district_id=None,
            taluka_id=None,
            village_id=None,
        )
        inconsistent = self.make_complaint(
            district_id=999999,
        )

        self.assertFalse(
            officer_has_approved_jurisdiction(
                self.db, officer.id, missing
            )
        )
        self.assertFalse(
            officer_has_approved_jurisdiction(
                self.db, officer.id, inconsistent
            )
        )
    def test_sibling_village_grant_does_not_match(self):
        officer = self.add_officer(
            "sibling-only",
            grant_location_id=self.sibling_village_id,
        )
        complaint = self.make_complaint()
        self.db.commit()

        eligible = eligible_officers_for_complaint(
            self.db,
            complaint,
            profession="Cardiologist",
            service="Appointment",
        )

        self.assertNotIn(officer.id, {item.id for item in eligible})
        self.assertIsNone(self.match(complaint=complaint))

    def test_pending_rejected_and_revoked_grants_are_not_eligible(self):
        for grant_status in ("pending", "rejected", "revoked"):
            self.add_officer(
                f"grant-{grant_status}",
                grant_status=grant_status,
            )

        complaint = self.make_complaint()
        self.db.commit()

        self.assertIsNone(self.match(complaint=complaint))

    def test_legacy_admin_geography_without_grant_is_not_authorized(self):
        officer = self.add_officer(
            "legacy-only",
            create_grant=False,
        )
        complaint = self.make_complaint()
        self.db.commit()

        self.assertEqual(officer.village_id, complaint.village_id)
        self.assertIsNone(self.match(complaint=complaint))

    def test_invalid_or_inconsistent_complaint_geography_is_rejected(self):
        self.add_officer("eligible")
        complaint = self.make_complaint(
            district_id=999999,
        )
        self.db.commit()

        self.assertIsNone(self.match(complaint=complaint))

    def test_missing_complaint_geography_is_rejected(self):
        self.add_officer("eligible")
        complaint = self.make_complaint(
            country_id=None,
            state_id=None,
            district_id=None,
            taluka_id=None,
            village_id=None,
        )
        self.db.commit()

        self.assertIsNone(self.match(complaint=complaint))

    def test_unapproved_account_wrong_role_and_wrong_department_are_excluded(self):
        other_department = Department(name="Other Department")
        self.db.add(other_department)
        self.db.flush()

        self.add_officer("pending-account", status="Pending")
        self.add_officer("wrong-role", role="admin")
        self.add_officer(
            "wrong-department",
            department_id=other_department.id,
        )
        complaint = self.make_complaint()
        self.db.commit()

        self.assertIsNone(self.match(complaint=complaint))

    def test_least_loaded_officer_is_selected(self):
        busy = self.add_officer("busy")
        free = self.add_officer("free")
        complaint = self.make_complaint()

        self.db.add_all([
            Assignment(
                complaint_id=complaint.id,
                admin_id=busy.id,
                status="assigned",
            ),
            Assignment(
                complaint_id=complaint.id,
                admin_id=busy.id,
                status="pending",
            ),
            Assignment(
                complaint_id=complaint.id,
                admin_id=busy.id,
                status="in progress",
            ),
            Assignment(
                complaint_id=complaint.id,
                admin_id=free.id,
                status="resolved",
            ),
        ])
        self.db.commit()

        selected = self.match(complaint=complaint)

        self.assertEqual(selected.id, free.id)

    def test_equal_workload_uses_lowest_officer_id(self):
        first = self.add_officer("first")
        second = self.add_officer("second")
        complaint = self.make_complaint()
        self.db.commit()

        selected = self.match(complaint=complaint)

        self.assertEqual(selected.id, min(first.id, second.id))

    def test_missing_prediction_label_returns_no_match(self):
        self.add_officer("eligible")
        complaint = self.make_complaint()
        self.db.commit()

        self.assertIsNone(
            self.match(complaint=complaint, profession=None)
        )
        self.assertIsNone(
            self.match(complaint=complaint, service=None)
        )

    def test_manual_assignment_creates_exact_officer_assignment(self):
        officer = self.add_officer("manual-target")
        complaint = self.make_complaint()
        self.db.commit()

        assigned_id = assign_healthcare_officer(
            self.db,
            complaint,
            "Cardiologist",
            "Appointment",
        )
        self.db.flush()

        assignment = self.db.query(Assignment).filter_by(
            complaint_id=complaint.id
        ).one()

        self.assertEqual(assigned_id, officer.id)
        self.assertEqual(assignment.admin_id, officer.id)
        self.assertEqual(assignment.status, "assigned")
        self.assertEqual(complaint.assigned_admin_id, officer.id)

    def test_manual_assignment_is_idempotent_for_same_officer(self):
        officer = self.add_officer("idempotent-target")
        complaint = self.make_complaint()
        self.db.commit()

        first = assign_healthcare_officer(
            self.db, complaint, "Cardiologist", "Appointment"
        )
        second = assign_healthcare_officer(
            self.db, complaint, "Cardiologist", "Appointment"
        )
        self.db.flush()

        rows = self.db.query(Assignment).filter_by(
            complaint_id=complaint.id,
            admin_id=officer.id,
        ).all()

        self.assertEqual(first, second)
        self.assertEqual(len(rows), 1)

    def test_manual_assignment_without_exact_match_creates_no_assignment(self):
        self.add_officer("different-capability", profession="Dentist")
        complaint = self.make_complaint()
        self.db.commit()

        assigned_id = assign_healthcare_officer(
            self.db,
            complaint,
            "Cardiologist",
            "Appointment",
        )
        self.db.flush()

        self.assertIsNone(assigned_id)
        self.assertEqual(
            self.db.query(Assignment).filter_by(
                complaint_id=complaint.id
            ).count(),
            0,
        )
        self.assertIsNone(complaint.assigned_admin_id)

    def test_reassignment_supersedes_old_active_assignment(self):
        old_officer = self.add_officer("old-target")
        new_officer = self.add_officer("new-target")
        complaint = self.make_complaint()

        self.db.add(
            Assignment(
                complaint_id=complaint.id,
                admin_id=old_officer.id,
                status="assigned",
            )
        )
        complaint.assigned_admin_id = old_officer.id
        old_officer.verification_status = "Suspended"
        self.db.commit()

        assigned_id = assign_healthcare_officer(
            self.db,
            complaint,
            "Cardiologist",
            "Appointment",
        )
        self.db.flush()

        old_assignment = self.db.query(Assignment).filter_by(
            complaint_id=complaint.id,
            admin_id=old_officer.id,
        ).one()
        new_assignment = self.db.query(Assignment).filter_by(
            complaint_id=complaint.id,
            admin_id=new_officer.id,
        ).one()

        self.assertEqual(assigned_id, new_officer.id)
        self.assertEqual(old_assignment.status, "superseded")
        self.assertEqual(new_assignment.status, "assigned")
        self.assertEqual(complaint.assigned_admin_id, new_officer.id)

    def add_reviewed_predictions(self, complaint, status="manually_reviewed"):
        self.db.add_all([
            HealthcarePrediction(
                complaint_id=complaint.id,
                model_stage="profession",
                label="Cardiologist",
                status=status,
            ),
            HealthcarePrediction(
                complaint_id=complaint.id,
                model_stage="service",
                label="Appointment",
                status=status,
            ),
        ])
        self.db.flush()

    def test_delayed_approved_grant_registration_retries_manual_complaint(self):
        complaint = self.make_complaint()
        self.add_reviewed_predictions(complaint)
        officer = self.add_officer(
            "late-grant",
            create_grant=False,
        )
        self.db.commit()

        self.assertEqual(
            retry_unassigned_manually_reviewed_complaints(self.db),
            [],
        )
        self.assertIsNone(complaint.assigned_admin_id)

        # A capability alone is insufficient; an approved grant is required.
        self.add_grant(officer, level="village", status="pending")
        self.db.commit()

        self.assertEqual(
            retry_unassigned_manually_reviewed_complaints(self.db),
            [],
        )

        self.db.query(OfficerJurisdiction).filter_by(
            officer_id=officer.id
        ).one().approval_status = "approved"
        self.db.commit()

        assigned = retry_unassigned_manually_reviewed_complaints(self.db)
        self.db.commit()

        self.assertEqual(
            assigned,
            [{"complaint_id": complaint.id, "officer_id": officer.id}],
        )
        self.assertEqual(complaint.assigned_admin_id, officer.id)

    def test_retry_does_not_assign_predictions_awaiting_review(self):
        complaint = self.make_complaint()
        self.add_reviewed_predictions(
            complaint,
            status="review_required",
        )
        self.add_officer("eligible-but-not-reviewed")
        self.db.commit()

        assigned = retry_unassigned_manually_reviewed_complaints(self.db)

        self.assertEqual(assigned, [])
        self.assertIsNone(complaint.assigned_admin_id)
        self.assertEqual(
            self.db.query(Assignment).filter_by(
                complaint_id=complaint.id
            ).count(),
            0,
        )

    def test_retry_does_not_duplicate_existing_active_assignment(self):
        complaint = self.make_complaint()
        self.add_reviewed_predictions(complaint)
        officer = self.add_officer("already-assigned")

        self.db.add(
            Assignment(
                complaint_id=complaint.id,
                admin_id=officer.id,
                status="assigned",
            )
        )
        self.db.commit()

        assigned = retry_unassigned_manually_reviewed_complaints(self.db)

        self.assertEqual(assigned, [])
        self.assertEqual(
            self.db.query(Assignment).filter_by(
                complaint_id=complaint.id,
                admin_id=officer.id,
            ).count(),
            1,
        )


if __name__ == "__main__":
    unittest.main()

