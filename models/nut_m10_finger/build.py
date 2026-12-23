"""M10 finger nut: 8-lobe scalloped grip, chamfers, crown finger slots, helical thread.

Mesh kernel. The internal thread is a helical chain of cutters. Never reads reference files.
"""

from __future__ import annotations

import math

import manifold3d as mf
import numpy as np
import trimesh

# Injected by mesh sandbox: MeshPart, clean_mesh

KERNEL = "mesh"


def _cyl(radius: float, height: float, segments: int) -> mf.Manifold:
    return mf.Manifold.cylinder(height, radius, radius, segments)


def _to_manifold(tm: trimesh.Trimesh) -> mf.Manifold:
    v, f = clean_mesh(
        np.asarray(tm.vertices, dtype=np.float64),
        np.asarray(tm.faces, dtype=np.int64),
    )
    return mf.Manifold(mf.Mesh(vert_properties=v, tri_verts=f))


def make(
    outer_radius: float = 10.498,
    height: float = 7.0,
    lobe_count: int = 8,
    scallop_radius: float = 2.6,
    scallop_center_radius: float = 11.4,
    scallop_phase_deg: float = 22.5,
    bottom_chamfer: float = 0.6,
    top_chamfer: float = 0.6,
    bore_clearance_radius: float = 5.35,
    thread_root_radius: float = 4.40,
    thread_pitch: float = 1.5,
    thread_z0: float = 1.20,
    thread_z1: float = 5.80,
    thread_lefthand: int = 0,
    lead_in_radius: float = 6.20,
    lead_in_end_radius: float = 5.20,
    lead_in_depth: float = 1.00,
    crown_slot_inner_radius: float = 7.05,
    crown_slot_outer_radius: float = 7.95,
    crown_slot_span_deg: float = 86.0,
    crown_slot_depth: float = 0.50,
    crown_slot_count: int = 2,
    crown_slot_phase_deg: float = 83.0,
    revolve_segments: int = 128,
) -> MeshPart:
    n = int(revolve_segments)
    body = _cyl(outer_radius, height, n)

    for i in range(int(lobe_count)):
        ang = math.radians(scallop_phase_deg + 360.0 * i / float(lobe_count))
        cx = scallop_center_radius * math.cos(ang)
        cy = scallop_center_radius * math.sin(ang)
        cutter = _cyl(scallop_radius, height + 0.4, 48).translate([cx, cy, -0.2])
        body = body - cutter

    if bottom_chamfer > 0.0:
        # Cut the bed-face rim back by a 45 deg chamfer.
        # Cone must cover the whole chamfer band; a short cone leaves a full disk cut.
        cone = mf.Manifold.cylinder(
            bottom_chamfer,
            outer_radius - bottom_chamfer,
            outer_radius,
            n,
        )
        ring = _cyl(outer_radius + 1.2, bottom_chamfer, n)
        body = body - (ring - cone)

    if top_chamfer > 0.0:
        cone = mf.Manifold.cylinder(
            top_chamfer,
            outer_radius,
            outer_radius - top_chamfer,
            n,
        ).translate([0.0, 0.0, height - top_chamfer])
        ring = _cyl(outer_radius + 1.2, top_chamfer, n).translate(
            [0.0, 0.0, height - top_chamfer]
        )
        body = body - (ring - cone)

    # Crest bore is the smaller radius; the helical groove cuts out to the root radius.
    crest_r = min(thread_root_radius, bore_clearance_radius)
    root_r = max(thread_root_radius, bore_clearance_radius)
    body = body - _cyl(crest_r, height + 0.4, n).translate([0.0, 0.0, -0.2])

    # Helical trapezoid cutter. Root flat 0.10 mm, flank 0.60 mm, crest flat 0.20 mm.
    # Cut the thread before the lead-in so the 45 deg mouths clip the first and last turns.
    hand = -1.0 if int(thread_lefthand) else 1.0
    root_center0 = thread_z0 + 0.05
    root_center1 = thread_z1 - 0.05
    # Extend past the first and last roots so each flank is complete; the lead-in clips the mouths.
    half_crest = 0.65
    helix_z0 = root_center0 - half_crest
    helix_z1 = root_center1 + half_crest
    turns = max((helix_z1 - helix_z0) / thread_pitch, 1.0)
    steps = max(int(round(turns * 48.0)), 48)
    # Cutter profile in the radial/axial plane, centered on the groove root.
    half_root = 0.05
    profile = np.array(
        [
            [crest_r - 0.04, -half_crest],
            [root_r + 0.02, -half_root],
            [root_r + 0.02, half_root],
            [crest_r - 0.04, half_crest],
        ],
        dtype=np.float64,
    )
    verts = []
    for i in range(steps + 1):
        z = helix_z0 + (helix_z1 - helix_z0) * i / float(steps)
        ang = hand * 2.0 * math.pi * ((z - root_center0) / thread_pitch)
        c, s = math.cos(ang), math.sin(ang)
        for r, dz in profile:
            verts.append([r * c, r * s, z + dz])
    verts = np.asarray(verts, dtype=np.float64)
    faces = []
    ring = len(profile)
    for i in range(steps):
        for k in range(ring):
            a = i * ring + k
            b = i * ring + (k + 1) % ring
            c = (i + 1) * ring + k
            d = (i + 1) * ring + (k + 1) % ring
            faces.append([a, c, d])
            faces.append([a, d, b])
    # Cap both ends.
    faces.append([0, 1, 2])
    faces.append([0, 2, 3])
    base = steps * ring
    faces.append([base, base + 2, base + 1])
    faces.append([base, base + 3, base + 2])
    cutter_tm = trimesh.Trimesh(vertices=verts, faces=np.asarray(faces), process=False)
    if cutter_tm.volume < 0:
        cutter_tm.invert()
    body = body - _to_manifold(cutter_tm)

    if lead_in_depth > 0.0:
        # 45 deg mouth continues past the end face until it meets the thread crest.
        runout = max(lead_in_end_radius - crest_r, 0.0)
        lead_bot = mf.Manifold.cylinder(
            lead_in_depth + runout + 0.02,
            lead_in_radius + 0.02,
            crest_r,
            n,
        ).translate([0.0, 0.0, -0.02])
        lead_top = mf.Manifold.cylinder(
            lead_in_depth + runout + 0.02,
            crest_r,
            lead_in_radius + 0.02,
            n,
        ).translate([0.0, 0.0, height - lead_in_depth - runout])
        body = body - lead_bot - lead_top

    slot_z = height - crown_slot_depth
    # Measured crown slot: one flared end, then a straight band, then a square end.
    # Radii are stored at the reference inner/outer values and scaled by the slot params.
    flare = (
        (39.5, 7.455, 7.520),
        (40.0, 7.410, 7.540),
        (42.0, 7.240, 7.630),
        (44.0, 7.080, 7.730),
        (46.0, 6.940, 7.850),
        (48.0, 6.810, 7.970),
        (50.0, 6.690, 8.120),
        (52.0, 6.590, 8.280),
        (54.0, 6.495, 8.455),
        (54.5, 6.475, 8.500),
    )
    r_in_scale = crown_slot_inner_radius / 7.05
    r_out_scale = crown_slot_outer_radius / 7.95
    start_deg = crown_slot_phase_deg - crown_slot_span_deg / 2.0
    ang_scale = crown_slot_span_deg / 86.0
    for i in range(int(crown_slot_count)):
        rot = 360.0 * i / float(max(crown_slot_count, 1))
        outer_pts = []
        inner_pts = []
        for ang, r_in, r_out in flare:
            a = math.radians(start_deg + (ang - 39.5) * ang_scale + rot)
            outer_pts.append([r_out * r_out_scale * math.cos(a), r_out * r_out_scale * math.sin(a)])
            inner_pts.append([r_in * r_in_scale * math.cos(a), r_in * r_in_scale * math.sin(a)])
        straight0 = start_deg + (55.0 - 39.5) * ang_scale + rot
        straight1 = start_deg + (125.0 - 39.5) * ang_scale + rot
        for ang in np.linspace(straight0, straight1, 36):
            a = math.radians(float(ang))
            outer_pts.append(
                [crown_slot_outer_radius * math.cos(a), crown_slot_outer_radius * math.sin(a)]
            )
            inner_pts.append(
                [crown_slot_inner_radius * math.cos(a), crown_slot_inner_radius * math.sin(a)]
            )
        poly = np.asarray(outer_pts + inner_pts[::-1], dtype=np.float64)
        cutter = mf.CrossSection([poly]).extrude(crown_slot_depth + 0.2).translate(
            [0.0, 0.0, slot_z]
        )
        body = body - cutter

    # Keep the manifold solid. A float32 trimesh round-trip drops the bed chamfer.
    return MeshPart.from_manifold(body.simplify(0.001))
