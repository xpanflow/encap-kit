# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Verify strict JSON encoding and decoding on the source checkout."""

import unittest

from encap_kit import dumps_json, loads_json


class JsonContracts(unittest.TestCase):
    def test_strict_json(self):
        for invalid in ('{"kpi":NaN}', '{"kpi":1e999}', '{"case":"a","case":"b"}', "[]"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                loads_json(invalid)
        with self.assertRaises(ValueError):
            dumps_json({"kpi": float("inf")})
