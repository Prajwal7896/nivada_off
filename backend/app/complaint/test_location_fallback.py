import asyncio
import inspect
import unittest
from unittest.mock import AsyncMock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from starlette.requests import Request
from fastapi import BackgroundTasks

from backend.app.db.db import Base
from backend.app.db.model import (
    Country, State, District, Taluka, Village,
    User, Complaint, ComplaintAIJob,
)
from backend.app.complaint import complaints


class ComplaintLocationFallbackTests(unittest.TestCase):

    def setUp(self):
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        Base.metadata.create_all(self.engine)
        self.Session = sessionmaker(bind=self.engine)
        self.db = self.Session()

        country = Country(name="India")
        self.db.add(country)
        self.db.flush()

        state = State(name="Maharashtra", country_id=country.id)
        self.db.add(state)
        self.db.flush()

        district = District(name="Pune", state_id=state.id)
        self.db.add(district)
        self.db.flush()

        taluka = Taluka(name="Haveli", district_id=district.id)
        self.db.add(taluka)
        self.db.flush()

        village = Village(name="Dehurood", taluka_id=taluka.id)
        self.db.add(village)
        self.db.flush()

        self.location = {
            "country_id": country.id,
            "state_id": state.id,
            "district_id": district.id,
            "taluka_id": taluka.id,
            "village_id": village.id,
        }

        self.citizen = User(
            username="location-test-citizen",
            email="location-test@test.local",
            password="test",
            role="citizen",
            village_id=village.id,
        )
        self.db.add(self.citizen)
        self.db.commit()

        self.endpoint = inspect.unwrap(
            complaints.create_complaint
        )

    def tearDown(self):
        self.db.close()
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    def make_request(self):
        return Request({
            "type": "http",
            "method": "POST",
            "path": "/api/complaints",
            "headers": [],
            "query_string": b"",
            "server": ("test", 80),
            "client": ("test", 123),
            "scheme": "http",
            "session": {"user_id": self.citizen.id},
        })

    def submit(self, latitude=None, longitude=None):
        background_tasks = BackgroundTasks()

        with (
            patch.object(
                complaints,
                "invalidate_complaint_cache_async",
                new_callable=AsyncMock,
            ),
            patch.object(
                complaints,
                "process_complaint_ai_job",
            ) as worker_task,
        ):
            result = asyncio.run(self.endpoint(
                request=self.make_request(),
                background_tasks=background_tasks,
                description="Water supply problem in our village.",
                address="Dehurood, Pune",
                latitude=latitude,
                longitude=longitude,
                country_id=None,
                state_id=None,
                district_id=None,
                taluka_id=None,
                village_id=None,
                image=None,
                db=self.db,
            ))

        self.assertEqual(len(background_tasks.tasks), 1)
        worker_task.assert_not_called()

        return result

    def test_without_gps_inherits_registered_village(self):
        result = self.submit()

        for key, expected in self.location.items():
            self.assertEqual(result[key], expected, key)

        complaint = self.db.get(
            Complaint, result["complaint_id"]
        )
        self.assertEqual(complaint.village_id, self.location["village_id"])
        self.assertEqual(complaint.ai_status, "queued")

        job = self.db.query(ComplaintAIJob).filter_by(
            complaint_id=complaint.id
        ).one()

        self.assertEqual(job.status, "queued")
        self.assertEqual(job.attempts, 0)

    def test_gps_location_takes_precedence_over_profile_village(self):
        gps_location = {
            "country_id": 101,
            "state_id": 102,
            "district_id": 103,
            "taluka_id": 104,
            "village_id": 105,
        }

        with patch.object(
            complaints,
            "get_admin_location",
            return_value=gps_location,
        ) as gps_lookup:
            background_tasks = BackgroundTasks()

            with (
                patch.object(
                    complaints,
                    "invalidate_complaint_cache_async",
                    new_callable=AsyncMock,
                ),
                patch.object(complaints, "process_complaint_ai_job"),
            ):
                result = asyncio.run(self.endpoint(
                    request=self.make_request(),
                    background_tasks=background_tasks,
                    description="Water supply problem in our village.",
                    address="GPS location",
                    latitude=18.5204,
                    longitude=73.8567,
                    country_id=None,
                    state_id=None,
                    district_id=None,
                    taluka_id=None,
                    village_id=None,
                    image=None,
                    db=self.db,
                ))

        gps_lookup.assert_called_once()

        for key, expected in gps_location.items():
            self.assertEqual(result[key], expected, key)

    def test_citizen_without_registered_village_keeps_location_unset(self):
        self.citizen.village_id = None
        self.db.commit()

        result = self.submit()

        for key in self.location:
            self.assertIsNone(result[key], key)

        complaint = self.db.get(
            Complaint, result["complaint_id"]
        )
        self.assertIsNone(complaint.village_id)
        self.assertEqual(complaint.ai_status, "queued")


if __name__ == "__main__":
    unittest.main()
