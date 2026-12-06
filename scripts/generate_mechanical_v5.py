"""Parametric 3D CAD generator for AURA-X5 V5 Serviceable Desktop Console (7.0" HDMI + MG996R Turntable).

Key Mechanical Engineering Upgrades in V5:
  1. Real Mounting Standoffs for EVERY Board (zero floating hardware):
     - Eleduino 7.0" HDMI Screen (165x100mm PCB, 4x M3 at 155x90mm)
     - D-Robotics RDK X5 (85x56mm, 4x M2.5 standoffs at 58x49mm, ports aligned to RIGHT I/O wall)
     - Arduino Uno + Gravity Shield (exact 4-hole M3 Uno coordinates: (14,2.5),(15.3,50.8),(66.1,7.6),(66.1,35.6))
     - Expansion M3 Grid (6x M3 threaded bosses at 20mm pitch for future DFRobot Gravity modules)
     - MG996R / DS3218 Servo (41.2x20.5mm pocket + 4x M3 flange holes at 49.5x10.0mm + 25T metal horn)
  2. Generous Real-World Cable Openings & External-to-Internal Pass-Through:
     - LEFT wall: Large 68x42mm screen port bay (HDMI + Touch + EX POWER) + 38x30mm cable re-entry portal
     - RIGHT wall: Generous 60x24mm RDK X5 USB-A/RJ45 bay + 42x20mm Type-C/HDMI access window
  3. Tool-Free Hinged Magnetic Rear Service Door (v5_rear_door.stl):
     - Bottom integral M3-pin hinge knuckles (swings open 120 deg) + top dual D6x3mm magnet latch pockets
  4. Zero Fake Decorative Parts on Front Bezel:
     - Removed unused decorative EC11 knob & DPDT toggle
     - Front chin houses ONLY real functional hardware: Red Button (Privacy/Reject), DFRobot SEN0202
       3D Gesture Sensor (42x26mm window + 4x M3 holes), and Blue Button (Confirm/Quick Note).
"""
from pathlib import Path
import json
import math
import cadquery as cq
import trimesh

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "mechanical" / "v5"
PRINT_DIR = OUT / "print"
OUT.mkdir(parents=True, exist_ok=True)
PRINT_DIR.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------------------
# V5 Parameterized Dimensions (mm)
# ---------------------------------------------------------------------------
WALL = 3.0
SLOPE_DEG = 55.0

# Eleduino 7.0" HDMI 800x480 Screen (standard 165x100mm PCB; ports along LEFT edge)
LCD_PCB_W = 165.0
LCD_PCB_H = 100.0
LCD_ACTIVE_W = 154.2
LCD_ACTIVE_H = 86.0
LCD_MOUNT_DX = 155.0
LCD_MOUNT_DY = 90.0

# Console Body (200x152x134mm, 1:1 flush with 144mm front bezel at 55 deg)
BEZEL_W = 200.0
BEZEL_H = 144.0
BEZEL_T = 4.5

BODY_W = BEZEL_W
BODY_D = 152.0
Y_FRONT = -BODY_D / 2.0        # -76.0
Z_FRONT = 16.0
Y_TOP = Y_FRONT + BEZEL_H * math.cos(math.radians(SLOPE_DEG))   # +6.60
Z_TOP = Z_FRONT + BEZEL_H * math.sin(math.radians(SLOPE_DEG))   # 133.96

# Turntable Base (MG996R / DS3218 standard)
SERVO_BODY_W = 41.2
SERVO_BODY_D = 20.5
SERVO_MOUNT_DX = 49.5
SERVO_MOUNT_DY = 10.0
SERVO_SHAFT_OFFSET_X = 10.0

BASE_RADIUS = 80.0
BASE_HEIGHT = 38.0
SWIVEL_RADIUS = 68.0
MOUNT_SPAN = 80.0
MOUNT_CY = 8.0


def build_v5_console_body() -> cq.Workplane:
    """55-deg flush chassis with real board standoffs, generous I/O bays & rear hinge knuckles."""
    outer_pts = [
        (Y_FRONT, 0.0),
        (BODY_D / 2.0, 0.0),
        (BODY_D / 2.0, Z_TOP),
        (Y_TOP, Z_TOP),
        (Y_FRONT, Z_FRONT),
    ]
    outer = (
        cq.Workplane("YZ")
        .polyline(outer_pts)
        .close()
        .extrude(BODY_W / 2.0, both=True)
        .edges("|X")
        .fillet(4.0)
    )

    inner_pts = [
        (Y_FRONT + WALL, WALL),
        (BODY_D / 2.0 - WALL, WALL),
        (BODY_D / 2.0 - WALL, Z_TOP - WALL),
        (Y_TOP + WALL * 0.8, Z_TOP - WALL),
        (Y_FRONT + WALL, Z_FRONT + WALL * 0.5),
    ]
    inner = (
        cq.Workplane("YZ")
        .polyline(inner_pts)
        .close()
        .extrude(BODY_W / 2.0 - WALL, both=True)
    )
    body = outer.cut(inner)

    # Front sloped viewport opening (leaves 10mm perimeter flange for front bezel screws)
    front_cut = (
        cq.Workplane("YZ")
        .polyline([
            (Y_FRONT - 2.0, Z_FRONT - 1.0),
            (Y_TOP + 1.0, Z_TOP + 2.0),
            (Y_TOP - 4.0, Z_TOP - 10.0),
            (Y_FRONT + 8.0, Z_FRONT - 6.0),
        ])
        .close()
        .extrude(BODY_W / 2.0 - 11.0, both=True)
    )
    body = body.cut(front_cut)

    # Rear hinged service bay opening (166 x 92 mm, Z = 22..114)
    rear_bay_z = 68.0
    body = body.cut(
        cq.Workplane("XZ")
        .workplane(offset=BODY_D / 2.0)
        .center(0.0, rear_bay_z)
        .rect(166.0, 92.0)
        .extrude(WALL * 4, both=True)
    )

    # LEFT WALL (X = -100):
    # 1) Large Screen Port Access Bay (68 x 42 mm) aligned with Eleduino 7" left HDMI + Touch + EX POWER
    body = body.cut(
        cq.Workplane("YZ")
        .workplane(offset=-BODY_W / 2.0)
        .center(-24.0, 72.0)
        .rect(68.0, 42.0)
        .extrude(WALL * 4, both=True)
    )
    # 2) Generous Cable Re-Entry Portal (38 x 30 mm) so external looped HDMI/USB cables return cleanly inside
    body = body.cut(
        cq.Workplane("YZ")
        .workplane(offset=-BODY_W / 2.0)
        .center(37.0, 29.0)
        .rect(38.0, 30.0)
        .extrude(WALL * 4, both=True)
    )

    # RIGHT WALL (X = +100):
    # 1) RDK X5 4x USB-A + RJ45 Ethernet generous cutout (60 x 24 mm)
    body = body.cut(
        cq.Workplane("YZ")
        .workplane(offset=BODY_W / 2.0)
        .center(24.0, 21.0)
        .rect(60.0, 24.0)
        .extrude(WALL * 4, both=True)
    )
    # 2) RDK X5 Type-C Power + HDMI + MicroUSB Debug access cutout (38 x 20 mm)
    body = body.cut(
        cq.Workplane("YZ")
        .workplane(offset=BODY_W / 2.0)
        .center(-32.0, 20.0)
        .rect(38.0, 20.0)
        .extrude(WALL * 4, both=True)
    )

    # Top-rear 40x40mm cooling fan exhaust (36mm bore + 4x M3 holes at 32x32mm)
    fan_y = (Y_TOP + BODY_D / 2.0) / 2.0 + 4.0
    body = body.cut(
        cq.Workplane("XY").workplane(offset=Z_TOP).center(0.0, fan_y).circle(18.0).extrude(WALL * 4, both=True)
    )
    for fx in (-16.0, 16.0):
        for fy in (fan_y - 16.0, fan_y + 16.0):
            body = body.cut(
                cq.Workplane("XY").workplane(offset=Z_TOP).center(fx, fy).circle(1.65).extrude(WALL * 4, both=True)
            )

    # Bottom intake louvers (avoiding 80x80 turntable mounting bores)
    for i in range(-3, 4):
        body = body.cut(
            cq.Workplane("XY").center(i * 9.5, MOUNT_CY).rect(4.2, 54.0).extrude(WALL * 4, both=True)
        )

    # 1) RDK X5 Standoffs (85x56mm board; 4x M2.5 at 58x49mm, right-aligned near X=+100 I/O bay)
    rdk_cx, rdk_cy = 52.0, 24.0
    for sx in (-29.0, 29.0):
        for sy in (-24.5, 24.5):
            post = cq.Workplane("XY").workplane(offset=WALL).center(rdk_cx + sx, rdk_cy + sy).circle(3.5).extrude(8.0)
            bore = cq.Workplane("XY").workplane(offset=WALL).center(rdk_cx + sx, rdk_cy + sy).circle(1.2).extrude(9.0)
            body = body.union(post).cut(bore)

    # 2) Arduino Uno + Gravity Shield Standoffs (EXACT official Uno 4-hole pattern in left-rear bay)
    uno_ox, uno_oy = -86.0, 6.0
    uno_holes = [(14.0, 2.5), (15.3, 50.8), (66.1, 7.6), (66.1, 35.6)]
    for dx, dy in uno_holes:
        post = cq.Workplane("XY").workplane(offset=WALL).center(uno_ox + dx, uno_oy + dy).circle(3.6).extrude(8.0)
        bore = cq.Workplane("XY").workplane(offset=WALL).center(uno_ox + dx, uno_oy + dy).circle(1.45).extrude(9.0)
        body = body.union(post).cut(bore)

    # 3) Expansion M3 Mounting Grid (6 bosses at 20mm pitch for extra DFRobot Gravity sensors)
    for gx in (-30.0, -10.0, 10.0):
        for gy in (-44.0, -24.0):
            post = cq.Workplane("XY").workplane(offset=WALL).center(gx, gy).circle(3.5).extrude(6.0)
            bore = cq.Workplane("XY").workplane(offset=WALL).center(gx, gy).circle(1.45).extrude(7.0)
            body = body.union(post).cut(bore)

    # 4) 4x M3 Turntable Mounting Bores on floor (80x80mm centered at Y=MOUNT_CY)
    for mx in (-MOUNT_SPAN / 2, MOUNT_SPAN / 2):
        for my in (MOUNT_CY - MOUNT_SPAN / 2, MOUNT_CY + MOUNT_SPAN / 2):
            body = body.cut(cq.Workplane("XY").center(mx, my).circle(1.7).extrude(WALL * 4, both=True))

    # 5) Rear Door Bottom Integral Hinge Knuckles (outer pair at X=-59 and X=+59, Z=22, Y=BODY_D/2+3)
    hinge_y = BODY_D / 2.0 + 3.0
    hinge_z = 22.0
    for hx in (-59.0, 59.0):
        knuckle = (
            cq.Workplane("YZ")
            .workplane(offset=hx - 8.5)
            .center(hinge_y, hinge_z)
            .circle(4.5)
            .extrude(17.0)
        )
        web = (
            cq.Workplane("XY")
            .workplane(offset=hinge_z - 4.5)
            .center(hx, BODY_D / 2.0 + 0.5)
            .rect(17.0, 6.0)
            .extrude(9.0)
        )
        pin_bore = (
            cq.Workplane("YZ")
            .workplane(offset=hx - 9.5)
            .center(hinge_y, hinge_z)
            .circle(1.65)
            .extrude(19.0)
        )
        body = body.union(knuckle).union(web).cut(pin_bore)

    # 6) Rear Door Top Magnetic Latch Pockets (2x D6.2x3.2mm neodymium magnets at X=±55, Z=122)
    for mag_x in (-55.0, 55.0):
        body = body.cut(
            cq.Workplane("XZ")
            .workplane(offset=BODY_D / 2.0)
            .center(mag_x, 122.0)
            .circle(3.1)
            .extrude(3.2)
        )

    return body


def build_v5_front_bezel() -> cq.Workplane:
    """Clean 7.0" faceplate with ONLY real functional hardware (no fake decorative knob)."""
    plate = (
        cq.Workplane("XY")
        .box(BEZEL_W, BEZEL_H, BEZEL_T, centered=(True, True, False))
        .edges("|Z")
        .fillet(5.0)
    )

    # Upper 7.0" screen viewport + backside PCB pocket + 4x M3 mounting bores
    scr_cy = 18.0
    plate = plate.cut(
        cq.Workplane("XY").center(0.0, scr_cy).rect(LCD_ACTIVE_W, LCD_ACTIVE_H).extrude(BEZEL_T * 2, both=True)
    )
    plate = plate.cut(
        cq.Workplane("XY").center(0.0, scr_cy).rect(LCD_PCB_W + 1.5, LCD_PCB_H + 1.5).extrude(2.0)
    )
    for mx in (-LCD_MOUNT_DX / 2, LCD_MOUNT_DX / 2):
        for my in (scr_cy - LCD_MOUNT_DY / 2, scr_cy + LCD_MOUNT_DY / 2):
            plate = plate.cut(cq.Workplane("XY").center(mx, my).circle(1.65).extrude(BEZEL_T * 2, both=True))

    # Front Chin (Y = -49mm): ONLY real functional components
    chin_y = -49.0
    # 1) Red Physical Push Button (Privacy / Reject): D12.2mm panel mount at X = -62mm
    plate = plate.cut(cq.Workplane("XY").center(-62.0, chin_y).circle(6.1).extrude(BEZEL_T * 2, both=True))
    # 2) DFRobot SEN0202 3D Gesture Sensor: 42x26mm clear aperture + 4x M3 mounting holes (48x28mm) at X = 0
    plate = plate.cut(cq.Workplane("XY").center(0.0, chin_y).rect(42.0, 26.0).extrude(BEZEL_T * 2, both=True))
    for gx in (-24.0, 24.0):
        for gy in (chin_y - 14.0, chin_y + 14.0):
            plate = plate.cut(cq.Workplane("XY").center(gx, gy).circle(1.6).extrude(BEZEL_T * 2, both=True))
    # 3) Blue Physical Push Button (Confirm / Quick Note): D12.2mm panel mount at X = +62mm
    plate = plate.cut(cq.Workplane("XY").center(62.0, chin_y).circle(6.1).extrude(BEZEL_T * 2, both=True))

    # 4x M3 corner mounting holes to secure front bezel to chassis perimeter flange
    for fx in (-BEZEL_W / 2 + 6.5, BEZEL_W / 2 - 6.5):
        for fy in (-BEZEL_H / 2 + 6.5, BEZEL_H / 2 - 6.5):
            plate = plate.cut(cq.Workplane("XY").center(fx, fy).circle(1.7).extrude(BEZEL_T * 2, both=True))

    return plate


def build_v5_rear_door() -> cq.Workplane:
    """Tool-free hinged magnetic flip-open service door (prints flat, zero tools to open)."""
    door_w = 176.0
    door_h = 104.0
    door_t = 3.2
    door = (
        cq.Workplane("XY")
        .box(door_w, door_h, door_t, centered=(True, True, False))
        .edges("|Z")
        .fillet(3.5)
    )

    # Cooling louvers
    for row in (-2, -1, 0, 1, 2):
        door = door.cut(
            cq.Workplane("XY").center(0.0, row * 12.0 + 4.0).rect(136.0, 4.5).extrude(8.0, both=True)
        )

    # Large bottom cable exit notch (58 x 20 mm) so power/USB wires exit cleanly even when closed
    door = door.cut(
        cq.Workplane("XY").center(0.0, -door_h / 2.0 + 9.0).rect(58.0, 20.0).extrude(8.0, both=True)
    )

    # Top center finger pull notch (24 x 8 mm)
    door = door.cut(
        cq.Workplane("XY").center(0.0, door_h / 2.0 - 3.0).rect(24.0, 8.0).extrude(8.0, both=True)
    )

    # Top dual magnetic latch pockets (D6.2x2.2mm on inner face z=0..2.2 at X=±55, Y=+44)
    for mag_x in (-55.0, 55.0):
        door = door.cut(
            cq.Workplane("XY").center(mag_x, door_h / 2.0 - 8.0).circle(3.1).extrude(2.2)
        )

    # Bottom inner mating hinge knuckles (X = -41 and X = +41, mating beside chassis X=±59 knuckles)
    for hx in (-41.0, 41.0):
        knuckle = (
            cq.Workplane("YZ")
            .workplane(offset=hx - 8.0)
            .center(-door_h / 2.0 - 1.5, 4.5)
            .circle(4.5)
            .extrude(16.0)
        )
        pin_bore = (
            cq.Workplane("YZ")
            .workplane(offset=hx - 9.0)
            .center(-door_h / 2.0 - 1.5, 4.5)
            .circle(1.65)
            .extrude(18.0)
        )
        door = door.union(knuckle).cut(pin_bore)

    return door


def build_v5_turntable_base() -> cq.Workplane:
    """Weighted hollowed D160x38mm desk pedestal with MG996R/DS3218 bay + glide track."""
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
    track_outer = cq.Workplane("XY").workplane(offset=BASE_HEIGHT - 2.0).circle(65.0).extrude(4.0)
    track_inner = cq.Workplane("XY").workplane(offset=BASE_HEIGHT - 2.0).circle(55.0).extrude(4.0)
    base = base.cut(track_outer.cut(track_inner))

    skirt_outer = cq.Workplane("XY").circle(73.0).extrude(30.0)
    skirt_inner = cq.Workplane("XY").circle(35.0).extrude(30.0)
    base = base.cut(skirt_outer.cut(skirt_inner))

    base = base.cut(
        cq.Workplane("XY").workplane(offset=4.0).center(0.0, 28.0).rect(28.0, 74.0).extrude(14.0)
    )
    base = base.cut(
        cq.Workplane("XY").workplane(offset=0.0).center(0.0, BASE_RADIUS - 10.0).rect(20.0, 28.0).extrude(14.0)
    )
    return base


def build_v5_swivel_adapter() -> cq.Workplane:
    """Rotating coupling plate connecting 25T metal servo horn (bottom) to V5 chassis (top)."""
    disk = (
        cq.Workplane("XY")
        .workplane(offset=2.8)
        .circle(SWIVEL_RADIUS)
        .extrude(5.2)
        .edges(">Z")
        .chamfer(0.8)
    )
    ring_outer = cq.Workplane("XY").circle(63.5).extrude(2.8)
    ring_inner = cq.Workplane("XY").circle(56.5).extrude(2.8)
    disk = disk.union(ring_outer.cut(ring_inner))

    hub = cq.Workplane("XY").workplane(offset=0.8).circle(15.0).extrude(2.2)
    disk = disk.union(hub)
    disk = disk.cut(cq.Workplane("XY").circle(10.6).extrude(3.2))
    disk = disk.cut(cq.Workplane("XY").circle(3.2).extrude(10.0, both=True))
    for ang_deg in (0, 90, 180, 270):
        rad = math.radians(ang_deg)
        disk = disk.cut(
            cq.Workplane("XY").center(7.0 * math.cos(rad), 7.0 * math.sin(rad)).circle(1.35).extrude(10.0, both=True)
        )
    for mx in (-MOUNT_SPAN / 2, MOUNT_SPAN / 2):
        for my in (-MOUNT_SPAN / 2, MOUNT_SPAN / 2):
            disk = disk.cut(cq.Workplane("XY").center(mx, my).circle(1.7).extrude(10.0, both=True))
    return disk


def compute_v5_transforms():
    swivel_z = BASE_HEIGHT - 1.8
    chassis_z = swivel_z + 8.0
    slope_cy = (Y_FRONT + Y_TOP) / 2.0 - MOUNT_CY
    slope_cz = chassis_z + (Z_FRONT + Z_TOP) / 2.0
    ny = -math.sin(math.radians(SLOPE_DEG)) * 0.4
    nz = math.cos(math.radians(SLOPE_DEG)) * 0.4
    return {
        "swivel_z": swivel_z,
        "chassis_z": chassis_z,
        "chassis_y": -MOUNT_CY,
        "slope_deg": SLOPE_DEG,
        "bezel_pos": (0.0, slope_cy + ny, slope_cz + nz),
        "door_hinge_world": (0.0, BODY_D / 2.0 - MOUNT_CY + 3.0, chassis_z + 22.0),
    }


def main():
    base = build_v5_turntable_base()
    swivel = build_v5_swivel_adapter()
    body = build_v5_console_body()
    bezel = build_v5_front_bezel()
    door = build_v5_rear_door()
    tf = compute_v5_transforms()

    swivel_pos = swivel.translate((0.0, 0.0, tf["swivel_z"]))
    body_pos = body.translate((0.0, tf["chassis_y"], tf["chassis_z"]))
    bezel_pos = bezel.rotate((0, 0, 0), (1, 0, 0), tf["slope_deg"]).translate(tf["bezel_pos"])
    door_pos = door.rotate((0, 0, 0), (1, 0, 0), 90.0).translate(
        (0.0, BODY_D / 2.0 - MOUNT_CY + 3.2, tf["chassis_z"] + 74.0)
    )

    asm = cq.Assembly()
    asm.add(base, name="v5_turntable_base", color=cq.Color(0.09, 0.12, 0.18, 1.0))
    asm.add(swivel_pos, name="v5_swivel_adapter", color=cq.Color(0.20, 0.55, 0.85, 1.0))
    asm.add(body_pos, name="v5_console_body", color=cq.Color(0.13, 0.16, 0.21, 1.0))
    asm.add(bezel_pos, name="v5_front_bezel", color=cq.Color(0.22, 0.27, 0.34, 1.0))
    asm.add(door_pos, name="v5_rear_door", color=cq.Color(0.18, 0.24, 0.32, 1.0))
    asm.save(str(OUT / "assembly_v5.step"))

    exports = [
        ("v5_turntable_base", base, PRINT_DIR / "v5_turntable_base.stl"),
        ("v5_swivel_adapter", swivel, PRINT_DIR / "v5_swivel_adapter.stl"),
        ("v5_console_body", body, PRINT_DIR / "v5_console_body.stl"),
        ("v5_front_bezel", bezel, PRINT_DIR / "v5_front_bezel.stl"),
        ("v5_rear_door", door, PRINT_DIR / "v5_rear_door.stl"),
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

    (OUT / "fit_check_v5.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
