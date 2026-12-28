import unittest
from datetime import datetime
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend.app.db.db import Base
from backend.app.db.model import (
    Complaint,
    Notification,
    User,
    WaterVillageAlert,
)
from backend.app.water import monitoring


class WaterVillageAlertTests(unittest.TestCase):

    def setUp(self):
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine)
        self.db = self.Session()

        self.db.add_all([
            User(
                username="water-citizen-1",
                email="water-citizen-1@test.local",
                password="test",
                role="citizen",
                village_id=10,
            ),
            User(
                username="water-citizen-2",
                email="water-citizen-2@test.local",
                password="test",
                role="citizen",
                village_id=10,
            ),
            User(
                username="other-village-citizen",
                email="other-village@test.local",
                password="test",
                role="citizen",
                village_id=20,
            ),
        ])
        self.db.commit()

        self.session_patch = patch.object(
            monitoring, "SessionLocal", self.Session
        )
        self.session_patch.start()

    def tearDown(self):
        self.session_patch.stop()
        self.db.close()
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    def add_complaint(
        self,
        subtype,
        event_date,
        village_id=10,
        ai_status="completed",
    ):
        complaint = Complaint(
            complaint_text=f"Test complaint: {subtype}",
            village_id=village_id,
            water_subtype=subtype,
            ai_status=ai_status,
            timestamp=datetime.combine(
                event_date, datetime.min.time()
            ),
        )
        self.db.add(complaint)
        self.db.flush()
        return complaint

    def count_alerts(self, subtype, village_id=10):
        return self.db.query(WaterVillageAlert).filter_by(
            subtype=subtype,
            village_id=village_id,
        ).count()

    def count_notifications(self):
        return self.db.query(Notification).count()

    def test_flood_creates_one_alert_per_village(self):
        first = self.add_complaint(
            "Flood", datetime(2026, 1, 10).date()
        )
        second = self.add_complaint(
            "Flood", datetime(2026, 1, 11).date()
        )
        self.db.commit()

        self.assertTrue(
            monitoring.process_water_village_alert(first.id)
        )
        self.assertFalse(
            monitoring.process_water_village_alert(second.id)
        )

        self.db.expire_all()
        self.assertEqual(self.count_alerts("Flood"), 1)
        self.assertEqual(self.count_notifications(), 2)

    def test_water_pollution_creates_one_alert_per_village(self):
        first = self.add_complaint(
            "Water Pollution", datetime(2026, 1, 10).date()
        )
        second = self.add_complaint(
            "Water Pollution", datetime(2026, 1, 11).date()
        )
        self.db.commit()

        self.assertTrue(
            monitoring.process_water_village_alert(first.id)
        )
        self.assertFalse(
            monitoring.process_water_village_alert(second.id)
        )

        self.db.expire_all()
        self.assertEqual(self.count_alerts("Water Pollution"), 1)
        self.assertEqual(self.count_notifications(), 2)

    def test_lack_of_water_alerts_at_50_summer_complaints(self):
        complaints = [
            self.add_complaint(
                "Lack of Water", datetime(2026, 3, 15).date()
            )
            for _ in range(49)
        ]
        self.db.commit()

        self.assertFalse(
            monitoring.process_water_village_alert(complaints[-1].id)
        )
        self.assertEqual(self.count_alerts("Lack of Water"), 0)

        fiftieth = self.add_complaint(
            "Lack of Water", datetime(2026, 3, 16).date()
        )
        self.db.commit()

        self.assertTrue(
            monitoring.process_water_village_alert(fiftieth.id)
        )
        self.assertFalse(
            monitoring.process_water_village_alert(fiftieth.id)
        )

        self.db.expire_all()
        self.assertEqual(self.count_alerts("Lack of Water"), 1)
        self.assertEqual(self.count_notifications(), 2)

    def test_water_overflow_alerts_at_50_monsoon_complaints(self):
        complaints = [
            self.add_complaint(
                "Water Overflow", datetime(2026, 7, 15).date()
            )
            for _ in range(49)
        ]
        self.db.commit()

        self.assertFalse(
            monitoring.process_water_village_alert(complaints[-1].id)
        )

        fiftieth = self.add_complaint(
            "Water Overflow", datetime(2026, 7, 16).date()
        )
        self.db.commit()

        self.assertTrue(
            monitoring.process_water_village_alert(fiftieth.id)
        )
        self.assertFalse(
            monitoring.process_water_village_alert(fiftieth.id)
        )

        self.db.expire_all()
        self.assertEqual(self.count_alerts("Water Overflow"), 1)
        self.assertEqual(self.count_notifications(), 2)

    def test_seasonal_alerts_do_not_trigger_outside_season(self):
        summer = self.add_complaint(
            "Lack of Water", datetime(2026, 2, 15).date()
        )
        monsoon = self.add_complaint(
            "Water Overflow", datetime(2026, 10, 15).date()
        )
        self.db.commit()

        self.assertFalse(
            monitoring.process_water_village_alert(summer.id)
        )
        self.assertFalse(
            monitoring.process_water_village_alert(monsoon.id)
        )
        self.assertEqual(self.db.query(WaterVillageAlert).count(), 0)
        self.assertEqual(self.count_notifications(), 0)

    def test_flood_alerts_are_independent_between_villages(self):
        first = self.add_complaint(
            "Flood", datetime(2026, 1, 10).date(), village_id=10
        )
        second = self.add_complaint(
            "Flood", datetime(2026, 1, 10).date(), village_id=20
        )
        self.db.commit()

        self.assertTrue(
            monitoring.process_water_village_alert(first.id)
        )
        self.assertTrue(
            monitoring.process_water_village_alert(second.id)
        )

        self.db.expire_all()
        self.assertEqual(self.count_alerts("Flood", 10), 1)
        self.assertEqual(self.count_alerts("Flood", 20), 1)
        self.assertEqual(self.count_notifications(), 3)


    def test_alert_notifies_only_citizens_of_affected_village(self):
        complaint = self.add_complaint(
            "Flood", datetime(2026, 1, 10).date(), village_id=10
        )
        self.db.commit()

        self.assertTrue(
            monitoring.process_water_village_alert(complaint.id)
        )

        # Reprocessing must not create duplicate notifications.
        self.assertFalse(
            monitoring.process_water_village_alert(complaint.id)
        )

        self.db.expire_all()

        recipients = (
            self.db.query(User.username, Notification.user_id)
            .join(Notification, Notification.user_id == User.id)
            .filter(Notification.complaint_id == complaint.id)
            .all()
        )

        recipient_ids = {row.user_id for row in recipients}
        expected_ids = {
            user.id for user in self.db.query(User).filter(
                User.village_id == 10,
                User.role == "citizen",
            ).all()
        }

        other_village_ids = {
            user.id for user in self.db.query(User).filter(
                User.village_id == 20,
                User.role == "citizen",
            ).all()
        }

        self.assertEqual(recipient_ids, expected_ids)
        self.assertTrue(recipient_ids.isdisjoint(other_village_ids))
        self.assertEqual(len(recipients), 2)


if __name__ == "__main__":
    unittest.main()
