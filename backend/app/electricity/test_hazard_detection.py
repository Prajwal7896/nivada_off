import unittest

from backend.worker import is_possible_live_wire_hazard


class ElectricityHazardDetectionTests(unittest.TestCase):

    def test_fallen_live_wire_is_detected(self):
        self.assertTrue(
            is_possible_live_wire_hazard(
                "A fallen live wire is lying on the road."
            )
        )

    def test_exposed_cable_is_detected(self):
        self.assertTrue(
            is_possible_live_wire_hazard(
                "An exposed electrical cable is hanging near the road."
            )
        )

    def test_sparking_wire_is_detected(self):
        self.assertTrue(
            is_possible_live_wire_hazard(
                "An electrical wire is sparking."
            )
        )

    def test_no_fallen_wires_is_not_detected(self):
        self.assertFalse(
            is_possible_live_wire_hazard(
                "No damaged poles or fallen wires are visible."
            )
        )

    def test_no_exposed_cables_is_not_detected(self):
        self.assertFalse(
            is_possible_live_wire_hazard(
                "There are no exposed cables in our area."
            )
        )

    def test_no_damaged_wires_is_not_detected(self):
        self.assertFalse(
            is_possible_live_wire_hazard(
                "There are no damaged wires."
            )
        )

    def test_power_outage_is_not_detected(self):
        self.assertFalse(
            is_possible_live_wire_hazard(
                "There has been a complete power outage since morning."
            )
        )


if __name__ == "__main__":
    unittest.main()
