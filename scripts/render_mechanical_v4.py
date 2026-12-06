"""Render multi-view 3D preview of AURA-X5 V4 Rotating Turntable Console printable STLs."""
from pathlib import Path
import numpy as np
import trimesh
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from mpl_toolkits.mplot3d.art3d import Poly3DCollection

ROOT = Path(__file__).resolve().parents[1]
V4_DIR = ROOT / "mechanical" / "v4"
PRINT_DIR = V4_DIR / "print"
OUT_IMG = V4_DIR / "cad_v4_preview.png"

parts = [
    ("V4 Turntable Base\n(MG996R Bay D156x38mm)", PRINT_DIR / "v4_turntable_base.stl", (0.12, 0.22, 0.36, 0.92)),
    ("V4 Swivel Adapter\n(25T Horn + Glide Ring)", PRINT_DIR / "v4_swivel_adapter.stl", (0.22, 0.62, 0.90, 0.92)),
    ("V4 Console Body\n(Turntable Mounts)", PRINT_DIR / "v4_console_body.stl", (0.18, 0.24, 0.33, 0.90)),
    ("V4 Front 7.0\" Bezel\n(186x144x4.2mm)", PRINT_DIR / "v4_front_bezel.stl", (0.28, 0.36, 0.46, 0.92)),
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
    ax.view_init(elev=30, azim=-46)
    ax.set_title(title, color="#E2E8F0", fontsize=11, pad=8)
    ax.set_axis_off()

plt.tight_layout()
plt.savefig(str(OUT_IMG), facecolor=fig.get_facecolor(), bbox_inches="tight")
print(f"Saved {OUT_IMG}")
