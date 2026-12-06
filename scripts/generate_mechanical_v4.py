"""Parametric 3D CAD generator for AURA-X5 V4 Rotating Turntable Desktop Console (7.0" HDMI + MG996R/DS3218 Base).

Reuses V3 faceplate, rear cover, knob, and sloped body builders, and adds:
  1. v4_turntable_base.stl   - Weighted D156x38mm desktop pedestal with MG996R/DS3218 servo bay
                               (41.2x20.5mm, 49.5x10.0mm M3 flange holes), rear cable channel, and
                               concentric R54..64mm low-friction glide bearing track.
  2. v4_swivel_adapter.stl   - D134mm rotating coupling plate with central 25T metal servo horn pocket,
                               matching R56..62mm glide runner ring, and 80x80mm M3 chassis mount holes.
  3. v4_console_body.stl     - V3 chassis floor updated with matching 80x80mm M3 turntable mount holes.
"""
from pathlib import Path
import json
import math
import sys
import cadquery as cq
import trimesh

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import generate_mechanical_v3 as v3

ROOT = SCRIPT_DIR.parent
OUT = ROOT / "mechanical" / "v4"
PRINT_DIR = OUT / "print"
OUT.mkdir(parents=True, exist_ok=True)
PRINT_DIR.mkdir(parents=True, exist_ok=True)

# Standard MG996R / DS3218 servo dimensions (mm)
SERVO_BODY_W = 41.2
SERVO_BODY_D = 20.5
SERVO_MOUNT_DX = 49.5
SERVO_MOUNT_DY = 10.0
SERVO_SHAFT_OFFSET_X = 10.0  # Standard 20-tooth/25T output shaft is offset ~10mm from servo center

BASE_RADIUS = 78.0
BASE_HEIGHT = 38.0
SWIVEL_RADIUS = 67.0
MOUNT_SPAN = 80.0
MOUNT_CY = 6.0


def build_v4_console_body() -> cq.Workplane:
    """V3 console body with 4x M3 turntable mounting bores & central pass-through on base."""
    body = v3.build_console_body()
    for mx in (-MOUNT_SPAN / 2, MOUNT_SPAN / 2):
        for my in (MOUNT_CY - MOUNT_SPAN / 2, MOUNT_CY + MOUNT_SPAN / 2):
            body = body.cut(
                cq.Workplane("XY").center(mx, my).circle(1.7).extrude(v3.WALL * 4, both=True)
            )
    return body


def build_v4_turntable_base() -> cq.Workplane:
    """Stationary weighted D156mm desk pedestal housing MG996R/DS3218 servo + glide track."""
    base = (
        cq.Workplane("XY")
        .circle(BASE_RADIUS)
        .extrude(BASE_HEIGHT)
        .edges(">Z")
        .chamfer(2.0)
        .edges("<Z")
        .chamfer(1.2)
    )

    # Shift servo pocket along -X so the offset 25T output shaft lands exactly at (0, 0) rotation center!
    sx = -SERVO_SHAFT_OFFSET_X
    # Hollow servo cavity from top face down 31mm
    base = base.cut(
        cq.Workplane("XY")
        .workplane(offset=BASE_HEIGHT - 31.0)
        .center(sx, 0.0)
        .rect(SERVO_BODY_W, SERVO_BODY_D)
        .extrude(33.0)
    )
    # 4x M3 mounting pilot holes for MG996R/DS3218 flange ears
    for fx in (sx - SERVO_MOUNT_DX / 2, sx + SERVO_MOUNT_DX / 2):
        for fy in (-SERVO_MOUNT_DY / 2, SERVO_MOUNT_DY / 2):
            base = base.cut(
                cq.Workplane("XY")
                .workplane(offset=BASE_HEIGHT - 22.0)
                .center(fx, fy)
                .circle(1.45)
                .extrude(24.0)
            )

    # Concentric low-friction glide track (R54..64mm, depth 2.0mm) bearing chassis weight off servo shaft
    track_outer = cq.Workplane("XY").workplane(offset=BASE_HEIGHT - 2.0).circle(64.0).extrude(4.0)
    track_inner = cq.Workplane("XY").workplane(offset=BASE_HEIGHT - 2.0).circle(54.0).extrude(4.0)
    base = base.cut(track_outer.cut(track_inner))

    # Hollow underside annular weight-saving & wire-hiding cavity (R35..71mm, z=0..30mm)
    skirt_outer = cq.Workplane("XY").circle(71.0).extrude(30.0)
    skirt_inner = cq.Workplane("XY").circle(35.0).extrude(30.0)
    base = base.cut(skirt_outer.cut(skirt_inner))

    # Internal wire pocket + rear cable exit notch along +Y
    base = base.cut(
        cq.Workplane("XY")
        .workplane(offset=4.0)
        .center(0.0, 26.0)
        .rect(26.0, 72.0)
        .extrude(14.0)
    )
    base = base.cut(
        cq.Workplane("XY")
        .workplane(offset=0.0)
        .center(0.0, BASE_RADIUS - 10.0)
        .rect(18.0, 28.0)
        .extrude(14.0)
    )
    return base


def build_v4_swivel_adapter() -> cq.Workplane:
    """Rotating coupling plate connecting 25T round servo horn (bottom) to V4 chassis (top)."""
    disk = (
        cq.Workplane("XY")
        .workplane(offset=2.8)
        .circle(SWIVEL_RADIUS)
        .extrude(5.2)
        .edges(">Z")
        .chamfer(0.8)
    )

    # Bottom matching glide runner ring (R55.5..62.5mm, z=0..2.8mm) riding inside base track
    ring_outer = cq.Workplane("XY").circle(62.5).extrude(2.8)
    ring_inner = cq.Workplane("XY").circle(55.5).extrude(2.8)
    disk = disk.union(ring_outer.cut(ring_inner))

    # Central boss (D30mm) + bottom recess (D21.2x2.8mm) for standard 25T metal round servo horn
    hub = cq.Workplane("XY").workplane(offset=0.8).circle(15.0).extrude(2.2)
    disk = disk.union(hub)
    disk = disk.cut(cq.Workplane("XY").circle(10.6).extrude(3.2))

    # 4x M2.5 horn bolt holes at R7.0mm pitch circle + center horn screw clearance
    disk = disk.cut(cq.Workplane("XY").circle(3.2).extrude(10.0, both=True))
    for ang_deg in (0, 90, 180, 270):
        rad = math.radians(ang_deg)
        disk = disk.cut(
            cq.Workplane("XY")
            .center(7.0 * math.cos(rad), 7.0 * math.sin(rad))
            .circle(1.35)
            .extrude(10.0, both=True)
        )

    # 4x M3 holes matching v4_console_body bottom (offset Y by -MOUNT_CY relative to chassis origin)
    for mx in (-MOUNT_SPAN / 2, MOUNT_SPAN / 2):
        for my in (-MOUNT_SPAN / 2, MOUNT_SPAN / 2):
            disk = disk.cut(
                cq.Workplane("XY").center(mx, my).circle(1.7).extrude(10.0, both=True)
            )

    return disk


def main():
    base = build_v4_turntable_base()
    swivel = build_v4_swivel_adapter()
    body = build_v4_console_body()
    bezel = v3.build_front_bezel()
    rear_cover = v3.build_rear_service_cover()
    knob = v3.build_encoder_knob()

    # Assemble complete V4 3D STEP model stacked above rotating turntable base
    chassis_z = BASE_HEIGHT + 8.0
    dy = 12.0 - (-v3.CHASSIS_D / 2)
    dz = v3.CHASSIS_H_REAR - v3.CHASSIS_H_FRONT
    slope_deg = math.degrees(math.atan2(dz, dy))

    swivel_pos = swivel.translate((0.0, 0.0, BASE_HEIGHT - 1.8))
    body_pos = body.translate((0.0, -MOUNT_CY, chassis_z))
    bezel_pos = bezel.rotate((0, 0, 0), (1, 0, 0), slope_deg).translate(
        (0.0, (-v3.CHASSIS_D / 2 + 12.0) / 2.0 - 2.0 - MOUNT_CY, chassis_z + (v3.CHASSIS_H_FRONT + v3.CHASSIS_H_REAR) / 2.0)
    )
    rear_pos = rear_cover.rotate((0, 0, 0), (1, 0, 0), 90.0).translate(
        (0.0, v3.CHASSIS_D / 2 + 1.5 - MOUNT_CY, chassis_z + v3.CHASSIS_H_REAR * 0.50)
    )
    knob_pos = knob.rotate((0, 0, 0), (1, 0, 0), slope_deg).translate(
        (62.0, -v3.CHASSIS_D / 2 + 22.0 - MOUNT_CY, chassis_z + v3.CHASSIS_H_FRONT + 8.0)
    )

    asm = cq.Assembly()
    asm.add(base, name="v4_turntable_base", color=cq.Color(0.09, 0.12, 0.18, 1.0))
    asm.add(swivel_pos, name="v4_swivel_adapter", color=cq.Color(0.20, 0.55, 0.85, 1.0))
    asm.add(body_pos, name="v4_console_body", color=cq.Color(0.13, 0.16, 0.21, 1.0))
    asm.add(bezel_pos, name="v4_front_bezel", color=cq.Color(0.22, 0.27, 0.34, 1.0))
    asm.add(rear_pos, name="v4_rear_service_cover", color=cq.Color(0.18, 0.22, 0.28, 1.0))
    asm.add(knob_pos, name="v4_encoder_knob", color=cq.Color(0.90, 0.40, 0.14, 1.0))
    asm.save(str(OUT / "assembly_v4.step"))

    exports = [
        ("v4_turntable_base", base, PRINT_DIR / "v4_turntable_base.stl"),
        ("v4_swivel_adapter", swivel, PRINT_DIR / "v4_swivel_adapter.stl"),
        ("v4_console_body", body, PRINT_DIR / "v4_console_body.stl"),
        ("v4_front_bezel", bezel, PRINT_DIR / "v4_front_bezel.stl"),
        ("v4_rear_service_cover", rear_cover, PRINT_DIR / "v4_rear_service_cover.stl"),
        ("v4_encoder_knob", knob, PRINT_DIR / "v4_encoder_knob.stl"),
    ]
    report = {}
    for name, part, path in exports:
        cq.exporters.export(part, str(path))
        mesh = trimesh.load(str(path))
        report[name] = {
            "watertight": bool(mesh.is_watertight),
            "volume_cm3": round(float(mesh.volume) / 1000.0, 2),
            "bounds_mm": [round(float(x), 2) for x in mesh.extents],
        }

    (OUT / "fit_check_v4.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
