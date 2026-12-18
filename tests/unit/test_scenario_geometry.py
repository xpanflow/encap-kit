# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Check invalid geometry and the compatibility of the CCCscp layout equations."""

import unittest
import xml.etree.ElementTree as ET

from encap_kit.metrics.osi import Box
from encap_kit.metrics.swept_contact import clearance_pair, first_swept_contact
from encap_kit.scenarios.common import read_resource
from encap_kit.scenarios.crossing import SCENARIO
from encap_kit.scenarios.layouts import configure_layout


class ScenarioGeometry(unittest.TestCase):
    def test_degenerate_box_is_rejected(self):
        a = Box((0, 0), 0, 0, 2, (0, 0))
        b = Box((5, 0), 0, 2, 2, (0, 0))
        with self.assertRaisesRegex(ValueError, "positive dimensions"):
            clearance_pair(a, b)
        self.assertEqual(first_swept_contact((a, b), (a, b), 1).reason, "invalid_box")

    def test_clearance_for_two_separated_boxes(self):
        a = Box((0, 0), 0, 2, 2, (0, 0))
        b = Box((5, 0), 0, 2, 2, (0, 0))
        p, q = clearance_pair(a, b)
        self.assertAlmostEqual(q[0] - p[0], 3)
        self.assertAlmostEqual(p[1], q[1])

    def test_farside_rejects_a_changed_source_equation(self):
        root = ET.fromstring(read_resource(SCENARIO))
        ego = root.find("./ParameterDeclarations/ParameterDeclaration[@name='EgoStartS']")
        ego.set("value", ego.get("value").replace("297.35", "298.35"))
        with self.assertRaisesRegex(ValueError, "requires the supported EgoStartS equation"):
            configure_layout(root, approach="farside", obstructed=False)
