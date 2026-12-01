"""Parametric 3D CAD generator for AURA-X5 V3 Flagship Desktop Console (7.0-inch 800x480 HDMI + DFRobot Gravity Sensor Bay).

Designed to fit standard 220x220mm+ 3D printer beds (e.g. Bambu Lab) with zero-support flat bezel printing:
  1. v3_console_body.stl       - 22-deg tilted desktop chassis with internal RDK X5 M2.5 standoffs,
                                 Gravity sensor bay, bottom intake louvers, rear I/O & 40mm fan exhaust.
  2. v3_front_bezel.stl        - Flat-printable front faceplate for 7.0" eleduino HDMI Touch Display
                                 + chin bar for DPDT privacy switch, Kill-Switch, Gravity presence/gesture window & EC11.
  3. v3_rear_service_cover.stl - Ventilated rear access cover with cable relief notch.
  4. v3_encoder_knob.stl       - Ergonomic D28x15mm chamfered rotary encoder knob.

Uses CadQuery 2.8.0 + trimesh (watertight & manifold verification -> fit_check_v3.json).
"""
from pathlib import Path
import json
import math
import cadquery as cq
import trimesh

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "mechanical" / "v3"
PRINT_DIR = OUT / "print"
OUT.mkdir(parents=True, exist_ok=True)
PRINT_DIR.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------------------
# Parameterized Hardware Dimensions (mm) - adjust to match exact ruler check
# ---------------------------------------------------------------------------
WALL = 2.8

# Eleduino 7.0" HDMI 800x480 Capacitive Touch Display (standard 165x100mm PCB)
LCD_PCB_W = 165.0
LCD_PCB_H = 100.0
LCD_ACTIVE_W = 154.2
LCD_ACTIVE_H = 86.0
LCD_MOUNT_DX = 155.0   # 4 corner M3 hole spacing X
LCD_MOUNT_DY = 90.0    # 4 corner M3 hole spacing Y

# Console Enclosure Overall Footprint (fits 220x220mm print bed comfortably)
CHASSIS_W = 186.0      # X width
CHASSIS_D = 124.0      # Y depth
CHASSIS_H_FRONT = 28.0 # Z front lip
CHASSIS_H_REAR = 102.0 # Z rear height

# Front Bezel Faceplate (screen + lower chin for physical controls & sensors)
BEZEL_W = CHASSIS_W
BEZEL_H = 144.0        # 100mm screen + 44mm control/sensor chin
BEZEL_T = 4.2

# RDK X5 (85x56mm, 58x49mm M2.5 mounting holes)
RDK_MOUNT_DX = 58.0
RDK_MOUNT_DY = 49.0


def build_console_body() -> cq.Workplane:
    """22-deg sloped hollow chassis with louvers, RDK X5 standoffs, Gravity bay & fan exhaust."""
    # Side profile in YZ plane (Y: -CHASSIS_D/2 .. +CHASSIS_D/2)
    outer_pts = [
        (-CHASSIS_D / 2, 0.0),
        (CHASSIS_D / 2, 0.0),
        (CHASSIS_D / 2, CHASSIS_H_REAR),
        (12.0, CHASSIS_H_REAR),
        (-CHASSIS_D / 2, CHASSIS_H_FRONT),
    ]
    outer = (
        cq.Workplane("YZ")
        .polyline(outer_pts)
        .close()
        .extrude(CHASSIS_W / 2, both=True)
        .edges("|X")
        .fillet(4.0)
    )

    inner_pts = [
        (-CHASSIS_D / 2 + WALL, WALL),
        (CHASSIS_D / 2 - WALL, WALL),
        (CHASSIS_D / 2 - WALL, CHASSIS_H_REAR - WALL),
        (12.0 + WALL * 0.5, CHASSIS_H_REAR - WALL),
        (-CHASSIS_D / 2 + WALL, CHASSIS_H_FRONT + WALL * 0.2),
    ]
    inner = (
        cq.Workplane("YZ")
        .polyline(inner_pts)
        .close()
        .extrude(CHASSIS_W / 2 - WALL, both=True)
    )
    body = outer.cut(inner)

    # Open the entire sloped front face so the front bezel + 7" screen seat flush
    front_cut = (
        cq.Workplane("YZ")
        .polyline([
            (-CHASSIS_D / 2 - 2.0, CHASSIS_H_FRONT - 2.0),
            (12.0, CHASSIS_H_REAR + 2.0),
            (6.0, CHASSIS_H_REAR - 10.0),
            (-CHASSIS_D / 2 + 8.0, CHASSIS_H_FRONT - 8.0),
        ])
        .close()
        .extrude(CHASSIS_W / 2 - 8.0, both=True)
    )
    body = body.cut(front_cut)

    # Open large rear service bay (covered by v3_rear_service_cover.stl)
    rear_window = (
        cq.Workplane("XZ")
        .workplane(offset=CHASSIS_D / 2)
        .center(0.0, CHASSIS_H_REAR * 0.50)
        .rect(CHASSIS_W - 28.0, CHASSIS_H_REAR - 26.0)
        .extrude(WALL * 4, both=True)
    )
    body = body.cut(rear_window)

    # Side cable pass-through slots (left & right for HDMI / USB-C / MicroUSB)
    for side_x in (-CHASSIS_W / 2, CHASSIS_W / 2):
        slot = (
            cq.Workplane("YZ")
            .workplane(offset=side_x)
            .center(28.0, 26.0)
            .rect(34.0, 16.0)
            .extrude(WALL * 3, both=True)
        )
        body = body.cut(slot)

    # Bottom cooling intake louvers (9 slots)
    for i in range(-4, 5):
        louver = (
            cq.Workplane("XY")
            .center(i * 14.0, 6.0)
            .rect(5.5, 64.0)
            .extrude(WALL * 3, both=True)
        )
        body = body.cut(louver)

    # Top-rear 40x40mm cooling fan exhaust (36mm circular aperture + 32x32mm M3 pattern)
    fan_y = 38.0
    body = body.cut(
        cq.Workplane("XY").workplane(offset=CHASSIS_H_REAR).center(0.0, fan_y).circle(18.0).extrude(WALL * 4, both=True)
    )
    for fx in (-16.0, 16.0):
        for fy in (fan_y - 16.0, fan_y + 16.0):
            body = body.cut(
                cq.Workplane("XY").workplane(offset=CHASSIS_H_REAR).center(fx, fy).circle(1.65).extrude(WALL * 4, both=True)
            )

    # 4x M2.5 Standoffs for D-Robotics RDK X5 (centered at X=-24, Y=+24)
    rdk_cx, rdk_cy = -24.0, 24.0
    for sx in (-RDK_MOUNT_DX / 2, RDK_MOUNT_DX / 2):
        for sy in (-RDK_MOUNT_DY / 2, RDK_MOUNT_DY / 2):
            post = cq.Workplane("XY").workplane(offset=WALL).center(rdk_cx + sx, rdk_cy + sy).circle(3.6).extrude(7.0)
            bore = cq.Workplane("XY").workplane(offset=WALL).center(rdk_cx + sx, rdk_cy + sy).circle(1.25).extrude(8.0)
            body = body.union(post).cut(bore)

    # 4x M3 Standoffs for DFRobot Gravity / Arduino I2C Sensor Hub (right bay X=+52, Y=+24)
    hub_cx, hub_cy = 52.0, 24.0
    for sx in (-20.0, 20.0):
        for sy in (-22.0, 22.0):
            post = cq.Workplane("XY").workplane(offset=WALL).center(hub_cx + sx, hub_cy + sy).circle(3.6).extrude(7.0)
            bore = cq.Workplane("XY").workplane(offset=WALL).center(hub_cx + sx, hub_cy + sy).circle(1.45).extrude(8.0)
            body = body.union(post).cut(bore)

    # 4x M3 Corner Bosses for Front Bezel & 4x M3 Bosses on Rear Frame for Service Cover
    for bx in (-CHASSIS_W / 2 + 8.0, CHASSIS_W / 2 - 8.0):
        for by, bz in [(-CHASSIS_D / 2 + 8.0, CHASSIS_H_FRONT + 2.0), (4.0, CHASSIS_H_REAR - 8.0)]:
            boss = cq.Workplane("XY").workplane(offset=bz - 7.0).center(bx, by).circle(4.0).extrude(7.0)
            hole = cq.Workplane("XY").workplane(offset=bz - 7.0).center(bx, by).circle(1.5).extrude(8.0)
            body = body.union(boss).cut(hole)

    return body


def build_front_bezel() -> cq.Workplane:
    """Flat-printable faceplate housing the 7.0" eleduino HDMI screen + lower physical controls."""
    plate = (
        cq.Workplane("XY")
        .box(BEZEL_W, BEZEL_H, BEZEL_T, centered=(True, True, False))
        .edges("|Z")
        .fillet(5.0)
    )

    # Upper zone (Y = +18mm): 7.0" active viewport (154.2 x 86.0 mm) + backside PCB pocket
    scr_cy = 18.0
    plate = plate.cut(
        cq.Workplane("XY").center(0.0, scr_cy).rect(LCD_ACTIVE_W, LCD_ACTIVE_H).extrude(BEZEL_T * 2, both=True)
    )
    plate = plate.cut(
        cq.Workplane("XY").center(0.0, scr_cy).rect(LCD_PCB_W + 1.2, LCD_PCB_H + 1.2).extrude(1.8)
    )
    # 4x M3 rear mounting blind/through holes for eleduino 7" screen tabs
    for mx in (-LCD_MOUNT_DX / 2, LCD_MOUNT_DX / 2):
        for my in (scr_cy - LCD_MOUNT_DY / 2, scr_cy + LCD_MOUNT_DY / 2):
            plate = plate.cut(cq.Workplane("XY").center(mx, my).circle(1.65).extrude(BEZEL_T * 2, both=True))

    # Lower control & sensor chin bar (Y = -49mm)
    chin_y = -49.0
    # 1) DPDT Hardware Privacy Switch (left, X = -64mm)
    plate = plate.cut(cq.Workplane("XY").center(-64.0, chin_y).rect(7.0, 13.0).extrude(BEZEL_T * 2, both=True))
    # 2) Hardware Privacy Red LED (X = -50mm)
    plate = plate.cut(cq.Workplane("XY").center(-50.0, chin_y).circle(1.65).extrude(BEZEL_T * 2, both=True))
    # 3) Emergency Kill-Switch 12mm Button (X = -32mm)
    plate = plate.cut(cq.Workplane("XY").center(-32.0, chin_y).circle(6.15).extrude(BEZEL_T * 2, both=True))
    # 4) DFRobot Gravity Sensor Window (SEN0192 Microwave / SEN0202 3D Gesture, X = +10mm, 34x22mm)
    plate = plate.cut(cq.Workplane("XY").center(10.0, chin_y).rect(34.0, 22.0).extrude(BEZEL_T * 2, both=True))
    for sx in (-12.0, 32.0):
        plate = plate.cut(cq.Workplane("XY").center(sx, chin_y).circle(1.6).extrude(BEZEL_T * 2, both=True))
    # 5) EC11 Rotary Encoder (right, X = +62mm)
    plate = plate.cut(cq.Workplane("XY").center(62.0, chin_y).circle(3.65).extrude(BEZEL_T * 2, both=True))

    # 4x M3 bezel-to-chassis mounting holes
    for fx in (-BEZEL_W / 2 + 8.0, BEZEL_W / 2 - 8.0):
        for fy in (-BEZEL_H / 2 + 8.0, BEZEL_H / 2 - 8.0):
            plate = plate.cut(cq.Workplane("XY").center(fx, fy).circle(1.7).extrude(BEZEL_T * 2, both=True))

    return plate


def build_rear_service_cover() -> cq.Workplane:
    """Slotted ventilated rear service door with bottom USB-C / power cable notch."""
    cover_w = CHASSIS_W - 22.0
    cover_h = CHASSIS_H_REAR - 20.0
    cover = (
        cq.Workplane("XY")
        .box(cover_w, cover_h, 3.0, centered=(True, True, False))
        .edges("|Z")
        .fillet(3.0)
    )
    # Horizontal ventilation louvers
    for row in range(-2, 3):
        cover = cover.cut(cq.Workplane("XY").center(0.0, row * 12.0 + 4.0).rect(cover_w - 36.0, 4.5).extrude(8.0, both=True))
    # Bottom cable exit notch
    cover = cover.cut(cq.Workplane("XY").center(0.0, -cover_h / 2 + 4.0).rect(46.0, 12.0).extrude(8.0, both=True))
    # 4x M3 mounting holes
    for cx in (-cover_w / 2 + 6.0, cover_w / 2 - 6.0):
        for cy in (-cover_h / 2 + 6.0, cover_h / 2 - 6.0):
            cover = cover.cut(cq.Workplane("XY").center(cx, cy).circle(1.65).extrude(8.0, both=True))
    return cover


def build_encoder_knob() -> cq.Workplane:
    """Ergonomic D28x15mm chamfered rotary encoder knob with 6.1mm D-shaft pocket."""
    knob = cq.Workplane("XY").circle(14.0).extrude(15.0).faces(">Z").chamfer(1.5)
    knob = knob.cut(cq.Workplane("XY").circle(3.05).extrude(11.0))
    return knob


def main():
    body = build_console_body()
    bezel = build_front_bezel()
    rear_cover = build_rear_service_cover()
    knob = build_encoder_knob()

    # Assemble 3D STEP model cleanly aligned at front tilt angle
    dy = 12.0 - (-CHASSIS_D / 2)
    dz = CHASSIS_H_REAR - CHASSIS_H_FRONT
    slope_deg = math.degrees(math.atan2(dz, dy))
    bezel_pos = bezel.rotate((0, 0, 0), (1, 0, 0), slope_deg).translate(
        (0.0, (-CHASSIS_D / 2 + 12.0) / 2.0 - 2.0, (CHASSIS_H_FRONT + CHASSIS_H_REAR) / 2.0)
    )
    rear_pos = rear_cover.rotate((0, 0, 0), (1, 0, 0), 90.0).translate(
        (0.0, CHASSIS_D / 2 + 1.5, CHASSIS_H_REAR * 0.50)
    )
    knob_pos = knob.rotate((0, 0, 0), (1, 0, 0), slope_deg).translate(
        (62.0, -CHASSIS_D / 2 + 22.0, CHASSIS_H_FRONT + 8.0)
    )

    asm = cq.Assembly()
    asm.add(body, name="v3_console_body", color=cq.Color(0.13, 0.16, 0.21, 1.0))
    asm.add(bezel_pos, name="v3_front_bezel", color=cq.Color(0.22, 0.27, 0.34, 1.0))
    asm.add(rear_pos, name="v3_rear_service_cover", color=cq.Color(0.18, 0.22, 0.28, 1.0))
    asm.add(knob_pos, name="v3_encoder_knob", color=cq.Color(0.90, 0.40, 0.14, 1.0))
    asm.save(str(OUT / "assembly_v3.step"))

    exports = [
        ("v3_console_body", body, PRINT_DIR / "v3_console_body.stl"),
        ("v3_front_bezel", bezel, PRINT_DIR / "v3_front_bezel.stl"),
        ("v3_rear_service_cover", rear_cover, PRINT_DIR / "v3_rear_service_cover.stl"),
        ("v3_encoder_knob", knob, PRINT_DIR / "v3_encoder_knob.stl"),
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

    (OUT / "fit_check_v3.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
