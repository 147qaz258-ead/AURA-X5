"""Render multi-view 3D preview of AURA-X5 V5 Serviceable Turntable Console printable STLs."""
from pathlib import Path
import numpy as np
import trimesh
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from mpl_toolkits.mplot3d.art3d import Poly3DCollection

ROOT = Path(__file__).resolve().parents[1]
V5_DIR = ROOT / "mechanical" / "v5"
PRINT_DIR = V5_DIR / "print"
OUT_IMG = V5_DIR / "cad_v5_preview.png"

parts = [
    ("V5 Console Body\n(Left/Right I/O + Standoffs)", PRINT_DIR / "v5_console_body.stl", (0.18, 0.25, 0.35, 0.90), -132),
    ("V5 Front 7.0\" Bezel\n(SEN0202 + Red/Blue Btns)", PRINT_DIR / "v5_front_bezel.stl", (0.28, 0.36, 0.46, 0.92), -46),
    ("V5 Hinged Rear Door\n(M3 Hinge + Dual Magnets)", PRINT_DIR / "v5_rear_door.stl", (0.22, 0.34, 0.48, 0.92), -46),
    ("V5 Turntable Base\n(MG996R Bay D160x38mm)", PRINT_DIR / "v5_turntable_base.stl", (0.12, 0.22, 0.36, 0.92), -46),
    ("V5 Swivel Adapter\n(25T Horn + Glide Ring)", PRINT_DIR / "v5_swivel_adapter.stl", (0.22, 0.62, 0.90, 0.92), -46),
]

fig = plt.figure(figsize=(21, 4.6), dpi=150)
fig.patch.set_facecolor("#0B111E")

for idx, (title, stl_path, color, azim) in enumerate(parts, 1):
    mesh = trimesh.load(str(stl_path))
    ax = fig.add_subplot(1, 5, idx, projection="3d")
    ax.set_facecolor("#0B111E")
    faces = mesh.faces
    if len(faces) > 6500:
        step = max(1, len(faces) // 6500)
        faces = faces[::step]
    tris = mesh.vertices[faces]
    coll = Poly3DCollection(tris, facecolors=color, edgecolors=(0.22, 0.74, 0.97, 0.16), linewidths=0.16)
    ax.add_collection3d(coll)
    bounds = mesh.bounds
    center = (bounds[0] + bounds[1]) / 2.0
    span = float(np.max(bounds[1] - bounds[0])) * 0.62
    ax.set_xlim(center[0] - span, center[0] + span)
    ax.set_ylim(center[1] - span, center[1] + span)
    ax.set_zlim(center[2] - span, center[2] + span)
    ax.view_init(elev=26, azim=azim)
    ax.set_title(title, color="#E2E8F0", fontsize=10.5, pad=8)
    ax.set_axis_off()

plt.tight_layout()
plt.savefig(str(OUT_IMG), facecolor=fig.get_facecolor(), bbox_inches="tight")
print(f"Saved {OUT_IMG}")
