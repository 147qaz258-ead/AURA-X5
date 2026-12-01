"""Render multi-view 3D preview of AURA-X5 V3 (7.0" HDMI + Gravity Bay) printable STL parts."""
from pathlib import Path
import numpy as np
import trimesh
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from mpl_toolkits.mplot3d.art3d import Poly3DCollection

ROOT = Path(__file__).resolve().parents[1]
V3_DIR = ROOT / "mechanical" / "v3"
PRINT_DIR = V3_DIR / "print"
OUT_IMG = V3_DIR / "cad_v3_preview.png"

parts = [
    ("V3 Console Body\n(186x124x102mm)", PRINT_DIR / "v3_console_body.stl", (0.18, 0.24, 0.33, 0.90)),
    ("V3 Front 7.0\" Bezel\n(186x144x4.2mm)", PRINT_DIR / "v3_front_bezel.stl", (0.28, 0.36, 0.46, 0.92)),
    ("V3 Rear Service Cover\n(164x82x3mm)", PRINT_DIR / "v3_rear_service_cover.stl", (0.22, 0.30, 0.39, 0.92)),
    ("V3 EC11 Knob\n(D28x15mm)", PRINT_DIR / "v3_encoder_knob.stl", (0.90, 0.40, 0.14, 0.95)),
]

fig = plt.figure(figsize=(18, 4.8), dpi=150)
fig.patch.set_facecolor("#0B111E")

for idx, (title, stl_path, color) in enumerate(parts, 1):
    mesh = trimesh.load(str(stl_path))
    ax = fig.add_subplot(1, 4, idx, projection="3d")
    ax.set_facecolor("#0B111E")
    faces = mesh.faces
    if len(faces) > 7000:
        step = max(1, len(faces) // 7000)
        faces = faces[::step]
    tris = mesh.vertices[faces]
    coll = Poly3DCollection(tris, facecolors=color, edgecolors=(0.22, 0.74, 0.97, 0.18), linewidths=0.18)
    ax.add_collection3d(coll)
    bounds = mesh.bounds
    center = (bounds[0] + bounds[1]) / 2.0
    span = float(np.max(bounds[1] - bounds[0])) * 0.62
    ax.set_xlim(center[0] - span, center[0] + span)
    ax.set_ylim(center[1] - span, center[1] + span)
    ax.set_zlim(center[2] - span, center[2] + span)
    ax.view_init(elev=28, azim=-46)
    ax.set_title(title, color="#E2E8F0", fontsize=11, pad=8)
    ax.set_axis_off()

plt.tight_layout()
plt.savefig(str(OUT_IMG), facecolor=fig.get_facecolor(), bbox_inches="tight")
print(f"Saved {OUT_IMG}")
