"""Batch-import MasterBlocks models into Blender in a labeled grid scene.

Run INSIDE Blender (not regular Python):

  blender --background --python tools/blender_import_grid.py -- \
      /path/to/aj-human-backup/masterblocks/3d --out masterblocks_grid.blend

Options after `--`:
  --format glb|obj       Model format to import (default glb; obj imports .obj using sibling .mtl)
  --out PATH.blend       Save assembled .blend file (optional)
  --render PATH.png      Render a preview image from an overview camera (optional)
  --cols N               Grid columns (default 5)
  --spacing FLOAT        Spacing between grid slots in Blender units (default: auto from max model size)
"""

import os
import sys

try:
    import bpy
    from mathutils import Vector
except ImportError as exc:
    raise SystemExit("This script must be run inside Blender (blender --background --python ...).") from exc


def _parse_args():
    argv = sys.argv
    argv = argv[argv.index("--") + 1:] if "--" in argv else []
    opts = {"format": "glb", "out": None, "render": None, "cols": 5, "spacing": None}
    if not argv:
        raise SystemExit("Pass the masterblocks/3d directory after --")
    opts["dir"] = os.path.abspath(argv[0])
    i = 1
    while i < len(argv):
        flag = argv[i]
        key = flag.lstrip("-")
        if key not in opts:
            raise SystemExit(f"Unknown option: {flag}")
        if i + 1 >= len(argv):
            raise SystemExit(f"Missing value for {flag}")
        val = argv[i + 1]
        if key == "cols":
            val = max(1, int(val))
        elif key == "spacing":
            val = float(val)
        opts[key] = val
        i += 2
    return opts


def _import_one(path, fmt):
    before = set(bpy.data.objects)
    if fmt == "glb":
        bpy.ops.import_scene.gltf(filepath=path)
    elif fmt == "obj":
        if hasattr(bpy.ops.wm, "obj_import"):
            bpy.ops.wm.obj_import(filepath=path)
        else:
            bpy.ops.import_scene.obj(filepath=path)
    else:
        raise SystemExit(f"Unsupported format: {fmt}")
    return [o for o in bpy.data.objects if o not in before]


def _scene_bounds(objs):
    mins = [float("inf")] * 3
    maxs = [float("-inf")] * 3
    for obj in objs:
        if obj.type != "MESH":
            continue
        for corner in obj.bound_box:
            wc = obj.matrix_world @ Vector(corner)
            for i in range(3):
                mins[i] = min(mins[i], wc[i])
                maxs[i] = max(maxs[i], wc[i])
    if mins[0] == float("inf"):
        return Vector((0, 0, 0)), Vector((1, 1, 1))
    return Vector(mins), Vector(maxs)


def _add_label(text_body, location, size):
    curve = bpy.data.curves.new(name="LabelCurve", type="FONT")
    curve.body = text_body
    curve.size = size
    curve.align_x = "CENTER"
    obj = bpy.data.objects.new("Label_" + text_body[:20], curve)
    obj.location = location
    bpy.context.scene.collection.objects.link(obj)
    return obj


def main():
    opts = _parse_args()
    fmt = opts["format"]
    if not os.path.isdir(opts["dir"]):
        raise SystemExit(f"Directory not found: {opts['dir']}")

    ext = ".glb" if fmt == "glb" else ".obj"
    files = sorted(f for f in os.listdir(opts["dir"]) if f.lower().endswith(ext))
    if not files:
        raise SystemExit(f"No {ext} files found in {opts['dir']}")

    # Clean default startup scene objects (Cube, Camera, Light)
    for obj in list(bpy.data.objects):
        if obj.name in ("Cube", "Camera", "Light") and obj.users == 1:
            bpy.data.objects.remove(obj, do_unlink=True)

    groups = []
    max_dim = 0.0
    for fn in files:
        objs = _import_one(os.path.join(opts["dir"], fn), fmt)
        mn, mx = _scene_bounds(objs)
        dim = (mx - mn)
        max_dim = max(max_dim, dim.x, dim.y, dim.z)
        groups.append((fn[: -len(ext)], objs, mn, mx))

    spacing = opts["spacing"] if opts["spacing"] is not None else max(max_dim * 1.35, 1.0)
    cols = opts["cols"]
    rows = (len(groups) + cols - 1) // cols

    # Move each imported model so its bottom-center sits on a grid slot on Z=0
    for idx, (label, objs, mn, mx) in enumerate(groups):
        col = idx % cols
        row = idx // cols
        center_x = mn.x + (mx.x - mn.x) * 0.5
        center_y = mn.y + (mx.y - mn.y) * 0.5
        target_x = col * spacing
        target_y = row * spacing
        dx, dy, dz = target_x - center_x, target_y - center_y, -mn.z

        # Root imported objects = those with no parent among imported set
        obj_set = set(objs)
        roots = [o for o in objs if o.parent not in obj_set]
        for r in roots:
            r.location.x += dx
            r.location.y += dy
            r.location.z += dz

        _add_label(label, (target_x, target_y - max_dim * 0.62, 0.01), size=max(max_dim * 0.09, 0.5))

    # Overview camera + lighting (Blender is Z-up; glTF importer converts Y-up to Z-up)
    cam_data = bpy.data.cameras.new("MB_Overview_Camera")
    cam = bpy.data.objects.new("MB_Overview_Camera", cam_data)
    bpy.context.scene.collection.objects.link(cam)
    span_x = max(1.0, (cols - 1) * spacing)
    span_y = max(1.0, (rows - 1) * spacing)
    cam.location = (span_x * 0.5 - span_x * 0.4, -max(span_x, span_y) * 1.6, max(span_x, span_y) * 1.35)
    look_at = Vector((span_x * 0.5, span_y * 0.5, max_dim * 0.35))
    direction = look_at - cam.location
    cam.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    bpy.context.scene.camera = cam

    light_data = bpy.data.lights.new("MB_Sun", type="SUN")
    light_data.energy = 3.0
    light = bpy.data.objects.new("MB_Sun", light_data)
    light.rotation_euler = (0.7, 0.2, 0.4)
    bpy.context.scene.collection.objects.link(light)

    if opts["out"]:
        bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath(opts["out"]))
    if opts["render"]:
        scene = bpy.context.scene
        try:
            scene.render.engine = "BLENDER_EEVEE_NEXT"
        except Exception:
            try:
                scene.render.engine = "BLENDER_EEVEE"
            except Exception:
                pass
        scene.render.resolution_x = 1600
        scene.render.resolution_y = 1200
        scene.render.filepath = os.path.abspath(opts["render"])
        bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    main()
