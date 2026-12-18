# Scenario and measurement notes

The Kit keeps the input units in its case catalogue. Scenario motion uses metres, seconds, and radians. Convert km/h to m/s by dividing by 3.6. For a body-fixed offset `r` and yaw `ψ`, the world point is `p + R(ψ)r`. Its velocity is `v + yaw_rate × J R(ψ)r`, with `J(x,y) = (-y,x)`. Use the protocol reference points for nominal alignment and the body shapes for contact.

| Family | Nominal geometry | Measurement |
| --- | --- | --- |
| CCCscp | Solve both vehicles' deployment positions for a common reference-point arrival time. For a target that starts at `t_start` and ramps linearly to `v` over `t_ramp`, travel by `T` after the ramp is `v (T - t_start - t_ramp / 2)`. The near and far layouts bind different lane directions. | First box contact and test vehicle speed at that time. The nominal timing check is separate from closed-loop contact. |
| CCRs | Place the moving front-centre point at the distance travelled during the nominal approach to the stationary target's rear. Apply the row's lateral overlap, including valid values beyond 100%. | Compute signed front-to-rear gap and closing speed along the vehicle heading. TTC is gap divided by positive closing speed when the target overlaps the path and the gap is nonnegative. Record the FCW event separately. |
| CPNA and CPNCO | Bind the pedestrian reference point, target speed, day or night label, and impact percentage. Include the CPNCO screen and its geometry in the manifest. | Check nominal reference alignment. Compute first contact and relative impact speed from the OSI observations. Visibility gates the reference controller's input when that mode is selected. |
| CCFtap | Sample the front-axle turn path and transform each pose to the rear-axle origin used by the vehicle. Align the oncoming target with the pinned checkpoint. | Bound the first contact of translating and rotating boxes between frames. Record target-path entry separately. Four 80 km/h rows retain engineering measurements with a protocol-gap status. |
| Road Edge | Set the signed departure direction from the passenger-side road edge. Transform the outer front-wheel point using axle pose and wheel heading. | Track its clearance over the measurement window. Report the minimum, endpoint clearance, and lateral velocity. Keep LDW and ELK timing separate and compare the endpoint IVEX band with the Lane window result. |

OSI samples use the observed entity IDs from the first frame. Preserve the seed, transformation, input hashes, simulator version, and controller settings with each run. More geometry and parameter equations are in the [generation requirements](../../data/2026/EuroNCAP-2026-Generation-Requirements.yaml). See [traceability](EuroNCAP-2026-Scenario-Traceability-Requirements.md) for protocol sections and source rows.

Copyright (c) 2026 Xiao Pan. All rights reserved.
