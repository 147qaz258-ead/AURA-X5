"""Parametric 3D CAD generator for AURA-X5 V4 Rotating Turntable Desktop Console (7.0" HDMI + MG996R/DS3218 Base).

Geometrically flush V4 enclosure (slope length = exact 144.0mm = BEZEL_H at 55-deg ergonomic viewing angle):
  1. v4_turntable_base.stl   - Weighted hollowed D156x38mm desktop pedestal with MG996R/DS3218 servo bay
                               (41.2x20.5mm, 49.5x10.0mm M3 flange holes), rear cable channel, and
                               concentric R54..64mm low-friction glide bearing track.
  2. v4_swivel_adapter.stl   - D134mm rotating coupling plate with central 25T metal servo horn pocket,
                               matching R56..62mm glide runner ring, and 80x80mm M3 chassis mount holes.
  3. v4_console_body.stl     - Flush 55-deg sloped chassis (186x148x132mm) whose front face matches the
                               144mm front bezel 1:1 with zero overhang, RDK X5 M2.5 standoffs, Gravity bay,
                               40mm fan exhaust & 80x80mm turntable mounting bores.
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

# Flush V4 Console Geometry (144.0mm front bezel mates 1:1 with 55-deg chassis front slope)
V4_WALL = 2.8
V4_SLOPE_DEG = 55.0
V4_BEZEL_H = v3.BEZEL_H  # 144.0 mm
V4_W = v3.CHASSIS_W      # 186.0 mm
V4_D = 148.0             # Y: -74.0 .. +74.0
V4_Y_FRONT = -V4_D / 2.0
V4_Z_FRONT = 14.0
V4_Y_TOP = V4_Y_FRONT + V4_BEZEL_H * math.cos(math.radians(V4_SLOPE_DEG))
V4_Z_TOP = V4_Z_FRONT + V4_BEZEL_H * math.sin(math.radians(V4_SLOPE_DEG))

# Standard MG996R / DS3218 servo dimensions (mm)
SERVO_BODY_W = 41.2
SERVO_BODY_D = 20.5
SERVO_MOUNT_DX = 49.5
SERVO_MOUNT_DY = 10.0
SERVO_SHAFT_OFFSET_X = 10.0

BASE_RADIUS = 78.0
BASE_HEIGHT = 38.0
SWIVEL_RADIUS = 67.0
MOUNT_SPAN = 80.0
MOUNT_CY = 8.0


def build_v4_console_body() -> cq.Workplane:
    """Ergonomic 55-deg sloped chassis matching BEZEL_H=144mm 1:1 with zero overhang."""
    outer_pts = [
        (V4_Y_FRONT, 0.0),
        (V4_D / 2.0, 0.0),
        (V4_D / 2.0, V4_Z_TOP),
        (V4_Y_TOP, V4_Z_TOP),
        (V4_Y_FRONT, V4_Z_FRONT),
    ]
    outer = (
        cq.Workplane("YZ")
        .polyline(outer_pts)
        .close()
        .extrude(V4_W / 2.0, both=True)
        .edges("|X")
        .fillet(4.0)
    )

    inner_pts = [
        (V4_Y_FRONT + V4_WALL, V4_WALL),
        (V4_D / 2.0 - V4_WALL, V4_WALL),
        (V4_D / 2.0 - V4_WALL, V4_Z_TOP - V4_WALL),
        (V4_Y_TOP + V4_WALL * 0.8, V4_Z_TOP - V4_WALL),
        (V4_Y_FRONT + V4_WALL, V4_Z_FRONT + V4_WALL * 0.4),
    ]
    inner = (
        cq.Workplane("YZ")
        .polyline(inner_pts)
        .close()
        .extrude(V4_W / 2.0 - V4_WALL, both=True)
    )
    body = outer.cut(inner)

    # Cut open the exact front sloped viewport window so screen + chin controls sit unobstructed
    front_cut = (
        cq.Workplane("YZ")
        .polyline([
            (V4_Y_FRONT - 2.0, V4_Z_FRONT - 1.0),
            (V4_Y_TOP + 1.0, V4_Z_TOP + 2.0),
            (V4_Y_TOP - 4.0, V4_Z_TOP - 10.0),
            (V4_Y_FRONT + 8.0, V4_Z_FRONT - 6.0),
        ])
        .close()
        .extrude(V4_W / 2.0 - 11.0, both=True)
    )
    body = body.cut(front_cut)

    # Rear service bay opening (164 x 82 mm cover aligned at rear)
    rear_win_z = V4_Z_TOP * 0.48
    rear_window = (
        cq.Workplane("XZ")
        .workplane(offset=V4_D / 2.0)
        .center(0.0, rear_win_z)
        .rect(V4_W - 28.0, 72.0)
        .extrude(V4_WALL * 4, both=True)
    )
    body = body.cut(rear_window)

    # Side cable slots
    for side_x in (-V4_W / 2.0, V4_W / 2.0):
        slot = (
            cq.Workplane("YZ")
            .workplane(offset=side_x)
            .center(32.0, 28.0)
            .rect(36.0, 18.0)
            .extrude(V4_WALL * 3, both=True)
        )
        body = body.cut(slot)

    # Bottom intake louvers (around center mount area without intersecting 80x80 bolt bosses)
    for i in range(-3, 4):
        louver = (
            cq.Workplane("XY")
            .center(i * 10.0, 8.0)
            .rect(4.5, 58.0)
            .extrude(V4_WALL * 4, both=True)
        )
        body = body.cut(louver)

    # Top-rear 40x40mm cooling fan exhaust
    fan_y = (V4_Y_TOP + V4_D / 2.0) / 2.0 + 4.0
    body = body.cut(
        cq.Workplane("XY").workplane(offset=V4_Z_TOP).center(0.0, fan_y).circle(18.0).extrude(V4_WALL * 4, both=True)
    )
    for fx in (-16.0, 16.0):
        for fy in (fan_y - 16.0, fan_y + 16.0):
            body = body.cut(
                cq.Workplane("XY").workplane(offset=V4_Z_TOP).center(fx, fy).circle(1.65).extrude(V4_WALL * 4, both=True)
            )

    # 4x M2.5 Standoffs for RDK X5 (left bay X=-26, Y=+24)
    rdk_cx, rdk_cy = -26.0, 24.0
    for sx in (-v3.RDK_MOUNT_DX / 2, v3.RDK_MOUNT_DX / 2):
        for sy in (-v3.RDK_MOUNT_DY / 2, v3.RDK_MOUNT_DY / 2):
            post = cq.Workplane("XY").workplane(offset=V4_WALL).center(rdk_cx + sx, rdk_cy + sy).circle(3.6).extrude(7.0)
            bore = cq.Workplane("XY").workplane(offset=V4_WALL).center(rdk_cx + sx, rdk_cy + sy).circle(1.25).extrude(8.0)
            body = body.union(post).cut(bore)

    # 4x M3 Standoffs for DFRobot Gravity / Arduino Hub (right bay X=+52, Y=+24)
    hub_cx, hub_cy = 52.0, 24.0
    for sx in (-20.0, 20.0):
        for sy in (-22.0, 22.0):
            post = cq.Workplane("XY").workplane(offset=V4_WALL).center(hub_cx + sx, hub_cy + sy).circle(3.6).extrude(7.0)
            bore = cq.Workplane("XY").workplane(offset=V4_WALL).center(hub_cx + sx, hub_cy + sy).circle(1.45).extrude(8.0)
            body = body.union(post).cut(bore)

    # 4x M3 mounting bores for V4 Swivel Adapter (80x80mm square centered at Y=MOUNT_CY)
    for mx in (-MOUNT_SPAN / 2, MOUNT_SPAN / 2):
        for my in (MOUNT_CY - MOUNT_SPAN / 2, MOUNT_CY + MOUNT_SPAN / 2):
            body = body.cut(cq.Workplane("XY").center(mx, my).circle(1.7).extrude(V4_WALL * 4, both=True))

    return body


def build_v4_turntable_base() -> cq.Workplane:
    """Stationary weighted hollowed D156mm desk pedestal housing MG996R/DS3218 servo + glide track."""
    base = (
        cq.Workplane("XY")
        .circle(BASE_RADIUS)
        .extrude(BASE_HEIGHT)
        .edges(">Z")
        .chamfer(2.0)
        .edges("<Z")
        .chamfer(1.2)
    )

    sx = -SERVO_SHAFT_OFFSET_X
    base = base.cut(
        cq.Workplane("XY")
        .workplane(offset=BASE_HEIGHT - 31.0)
        .center(sx, 0.0)
        .rect(SERVO_BODY_W, SERVO_BODY_D)
        .extrude(33.0)
    )
    for fx in (sx - SERVO_MOUNT_DX / 2, sx + SERVO_MOUNT_DX / 2):
        for fy in (-SERVO_MOUNT_DY / 2, SERVO_MOUNT_DY / 2):
            base = base.cut(
                cq.Workplane("XY")
                .workplane(offset=BASE_HEIGHT - 22.0)
                .center(fx, fy)
                .circle(1.45)
                .extrude(24.0)
            )

    # Concentric low-friction glide track (R54..64mm, depth 2.0mm)
    track_outer = cq.Workplane("XY").workplane(offset=BASE_HEIGHT - 2.0).circle(64.0).extrude(4.0)
    track_inner = cq.Workplane("XY").workplane(offset=BASE_HEIGHT - 2.0).circle(54.0).extrude(4.0)
    base = base.cut(track_outer.cut(track_inner))

    # Hollow underside annular cavity (R35..71mm, z=0..30mm) for fast print + wire tuck
    skirt_outer = cq.Workplane("XY").circle(71.0).extrude(30.0)
    skirt_inner = cq.Workplane("XY").circle(35.0).extrude(30.0)
    base = base.cut(skirt_outer.cut(skirt_inner))

    # Rear cable exit tunnel along +Y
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
    ring_outer = cq.Workplane("XY").circle(62.5).extrude(2.8)
    ring_inner = cq.Workplane("XY").circle(55.5).extrude(2.8)
    disk = disk.union(ring_outer.cut(ring_inner))

    hub = cq.Workplane("XY").workplane(offset=0.8).circle(15.0).extrude(2.2)
    disk = disk.union(hub)
    disk = disk.cut(cq.Workplane("XY").circle(10.6).extrude(3.2))
    disk = disk.cut(cq.Workplane("XY").circle(3.2).extrude(10.0, both=True))
    for ang_deg in (0, 90, 180, 270):
        rad = math.radians(ang_deg)
        disk = disk.cut(
            cq.Workplane("XY")
            .center(7.0 * math.cos(rad), 7.0 * math.sin(rad))
            .circle(1.35)
            .extrude(10.0, both=True)
        )
    for mx in (-MOUNT_SPAN / 2, MOUNT_SPAN / 2):
        for my in (-MOUNT_SPAN / 2, MOUNT_SPAN / 2):
            disk = disk.cut(
                cq.Workplane("XY").center(mx, my).circle(1.7).extrude(10.0, both=True)
            )
    return disk


def compute_v4_transforms():
    """Return exact assembled translation/rotation dicts used by STEP and WebGL viewer."""
    swivel_z = BASE_HEIGHT - 1.8     # 36.2 mm (glide ring seats inside 36..38mm track)
    chassis_z = swivel_z + 8.0       # 44.2 mm (chassis floor mates flush on swivel top)
    slope_cy = (V4_Y_FRONT + V4_Y_TOP) / 2.0 - MOUNT_CY
    slope_cz = chassis_z + (V4_Z_FRONT + V4_Z_TOP) / 2.0
    # Bezel back face rests flush on outer front slope plane; offset outward along front normal
    nx = 0.0
    ny = -math.sin(math.radians(V4_SLOPE_DEG)) * 0.4
    nz = math.cos(math.radians(V4_SLOPE_DEG)) * 0.4
    return {
        "swivel_z": swivel_z,
        "chassis_z": chassis_z,
        "chassis_y": -MOUNT_CY,
        "slope_deg": V4_SLOPE_DEG,
        "bezel_pos": (nx, slope_cy + ny, slope_cz + nz),
        "rear_pos": (0.0, V4_D / 2.0 - MOUNT_CY - 1.5, chassis_z + V4_Z_TOP * 0.48),
        "knob_pos": (
            62.0,
            slope_cy - 49.0 * math.cos(math.radians(V4_SLOPE_DEG)) - 2.0 * math.sin(math.radians(V4_SLOPE_DEG)),
            slope_cz - 49.0 * math.sin(math.radians(V4_SLOPE_DEG)) + 2.0 * math.cos(math.radians(V4_SLOPE_DEG)),
        ),
    }


def main():
    base = build_v4_turntable_base()
    swivel = build_v4_swivel_adapter()
    body = build_v4_console_body()
    bezel = v3.build_front_bezel()
    rear_cover = v3.build_rear_service_cover()
    knob = v3.build_encoder_knob()
    tf = compute_v4_transforms()

    swivel_pos = swivel.translate((0.0, 0.0, tf["swivel_z"]))
    body_pos = body.translate((0.0, tf["chassis_y"], tf["chassis_z"]))
    bezel_pos = bezel.rotate((0, 0, 0), (1, 0, 0), tf["slope_deg"]).translate(tf["bezel_pos"])
    rear_pos = rear_cover.rotate((0, 0, 0), (1, 0, 0), 90.0).translate(tf["rear_pos"])
    knob_pos = knob.rotate((0, 0, 0), (1, 0, 0), tf["slope_deg"]).translate(tf["knob_pos"])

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
    report = {"transforms": tf}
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
