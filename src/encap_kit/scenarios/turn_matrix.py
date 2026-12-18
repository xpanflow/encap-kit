# Copyright (c) 2026 Xiao Pan. All rights reserved.
"""Frontal v1.2 CCFtap matrix identity and transcribed longitudinal checkpoints."""

CCFTAP = "frontal.CCFtap"
TURN_MATRIX_VERSION = "ccftap-osi-1"
CHECKPOINT_SOURCE = "Frontal v1.2 §1.2.1.1, printed p. 9"
CHECKPOINT_GAP = "Frontal v1.2 §1.2.1.1 has no longitudinal checkpoint for GVT 80 km/h"
GAP_CELLS = {
    "frontal.CCFtap.62d66085a3f19224": "J64",
    "frontal.CCFtap.c0bdb86b99734726": "J65",
    "frontal.CCFtap.16acaa88183ce39e": "J66",
    "frontal.CCFtap.060196a6756b5a5b": "J67",
}

# Desired VUT front X, then GVT front X at 30, 45 and 60 km/h.
CHECKPOINTS_M = {
    10: (-10.84, (27.90, 42.48, 57.06)),
    15: (-17.69, (26.00, 40.58, 55.17)),
    20: (-24.93, (23.71, 38.29, 52.87)),
    25: (-29.79, (23.71, 38.29, 52.87)),
}


def is_checkpoint_gap(case: dict) -> bool:
    return (
        case["family_id"] == CCFTAP
        and case["parameters"].get("target_speed_kmh") == 80
        and case["case_id"] in GAP_CELLS
        and GAP_CELLS[case["case_id"]] == case["official_address"]["cell"]
    )


def checkpoint(ego: int, target: int) -> dict:
    vut_x, target_xs = CHECKPOINTS_M[ego]
    gvt_x = dict(zip((30, 45, 60), target_xs, strict=True)).get(target)
    return {
        "source": CHECKPOINT_SOURCE,
        "vut_front_x_m": vut_x if gvt_x is not None else None,
        "gvt_front_x_m": gvt_x,
        "protocol_tolerance_m": 1.0,
        "tolerance_status": "provisional",
        "protocol_gap": CHECKPOINT_GAP if gvt_x is None else None,
    }
