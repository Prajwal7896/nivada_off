from backend.app.db.model import Complaint


def test_waste_subtype_fields_exist_and_are_nullable():
    assert Complaint.__table__.c.waste_subtype.nullable is True
    assert Complaint.__table__.c.waste_subtype_status.nullable is True


def test_waste_subtype_status_constraint_exists():
    constraints = {
        constraint.name: str(getattr(constraint, "sqltext", ""))
        for constraint in Complaint.__table__.constraints
    }

    sql = constraints.get("ck_complaints_waste_subtype_status_valid", "")
    assert "pending" in sql
    assert "manual_review" in sql
    assert "classified" in sql


def test_waste_location_type_remains_available():
    assert "waste_location_type" in Complaint.__table__.c
