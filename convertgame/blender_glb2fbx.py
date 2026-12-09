"""Run INSIDE Blender (not imported by ConvertGame): batch glTF/GLB → FBX for Unity, with a re-import check.

    blender -b --factory-startup --python blender_glb2fbx.py -- jobs.json result.json

jobs.json: [{"glb": "...model.glb", "fbx": "...model.fbx"}, ...]. For each job: empty scene → import GLB (extras kept as
custom properties) → nested custom properties flattened to JSON strings (FBX only stores scalars) → export FBX with
Unity-friendly settings (textures embedded, -Z forward / Y up, unit scale applied) → re-import the FBX into an empty
scene and count meshes / vertices / materials / images to confirm nothing was lost. result.json gets one row per job.
"""

import json
import sys
import time
import traceback

try:
    import bpy  # only available inside Blender
except ImportError:  # imported by ConvertGame tooling/tests: nothing to do
    bpy = None


def _flatten_props(idblock):
    for k in list(idblock.keys()):
        v = idblock[k]
        if hasattr(v, "to_dict") or hasattr(v, "to_list"):
            try:
                data = v.to_dict() if hasattr(v, "to_dict") else v.to_list()
                idblock[k] = json.dumps(data, ensure_ascii=False)[:60000]
            except Exception:  # noqa: BLE001
                del idblock[k]


def _principled_for_fbx(mat):
    """FBX export reads only a Principled BSDF. glTF unlit materials import as Emission/Mix: add a Principled that
    carries the same base texture/colour (marked cg_unlit) so the texture slot survives in the FBX."""
    if not mat.use_nodes or not mat.node_tree:
        return
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    if any(n.type == "BSDF_PRINCIPLED" for n in nodes):
        return
    out = next((n for n in nodes if n.type == "OUTPUT_MATERIAL"), None) or nodes.new("ShaderNodeOutputMaterial")
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    tex = next((n for n in nodes if n.type == "TEX_IMAGE"), None)
    emis = next((n for n in nodes if n.type == "EMISSION"), None)
    if tex:
        links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
        links.new(tex.outputs["Alpha"], bsdf.inputs["Alpha"])
    elif emis:
        bsdf.inputs["Base Color"].default_value = emis.inputs["Color"].default_value
    links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    mat["cg_unlit"] = 1


def _images_to_disk(folder):
    """Images packed in the GLB have no file path; write them next to the FBX so the exporter can embed/copy them."""
    import os
    os.makedirs(folder, exist_ok=True)
    for img in bpy.data.images:
        if img.users and img.packed_file and not img.filepath:
            ext = ".jpg" if img.file_format == "JPEG" else ".png"
            path = os.path.join(folder, bpy.path.clean_name(img.name) + ext)
            with open(path, "wb") as f:
                f.write(img.packed_file.data)
            img.filepath = path
            img.unpack(method="REMOVE")
            img.filepath = path


def _stats():
    meshes = [o for o in bpy.data.objects if o.type == "MESH"]
    return {"objects": len(bpy.data.objects), "meshes": len(meshes),
            "verts": sum(len(o.data.vertices) for o in meshes), "polys": sum(len(o.data.polygons) for o in meshes),
            "materials": len([m for m in bpy.data.materials if m.users]), "images": len([i for i in bpy.data.images if i.users]),
            "color_attributes": sum(len(o.data.color_attributes) for o in meshes),
            "uv_layers": max((len(o.data.uv_layers) for o in meshes), default=0),
            "lights": len([o for o in bpy.data.objects if o.type == "LIGHT"]),
            "bones": sum(len(o.data.bones) for o in bpy.data.objects if o.type == "ARMATURE"),
            "skinned_meshes": len([o for o in meshes if any(m.type == "ARMATURE" for m in o.modifiers)]),
            "actions": len(bpy.data.actions)}


def convert(job):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=job["glb"], merge_vertices=False, import_scene_extras=True,
                              bone_heuristic="TEMPERANCE", import_shading="NORMALS")
    for coll in (bpy.data.objects, bpy.data.meshes, bpy.data.materials, bpy.data.scenes):
        for idb in coll:
            _flatten_props(idb)
    for m in bpy.data.materials:
        _principled_for_fbx(m)
    import os
    _images_to_disk(os.path.join(os.path.dirname(job["fbx"]), "fbx_textures"))
    before = _stats()
    bpy.ops.export_scene.fbx(filepath=job["fbx"], use_selection=False, object_types={"MESH", "ARMATURE", "EMPTY", "LIGHT"},
                             apply_unit_scale=True, apply_scale_options="FBX_SCALE_ALL", axis_forward="-Z", axis_up="Y",
                             bake_space_transform=False, mesh_smooth_type="FACE", use_mesh_modifiers=True,
                             colors_type="SRGB", prioritize_active_color=False, use_custom_props=True,
                             add_leaf_bones=False, primary_bone_axis="Y", secondary_bone_axis="X",
                             path_mode="COPY", embed_textures=True, bake_anim=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.fbx(filepath=job["fbx"], use_custom_props=True)
    after = _stats()
    lost = [k for k in ("meshes", "verts", "materials", "images", "uv_layers", "color_attributes", "bones", "skinned_meshes")
            if after[k] < before[k]]
    if before["actions"] and not after["actions"]:
        lost.append("actions")
    return {"ok": not lost, "before": before, "after": after, "lost": lost}


def main():
    argv = sys.argv[sys.argv.index("--") + 1:]
    jobs = json.load(open(argv[0], encoding="utf-8"))
    out = []
    for job in jobs:
        t = time.time()
        try:
            row = convert(job)
        except Exception as e:  # noqa: BLE001 - report and continue with the next model
            row = {"ok": False, "error": repr(e)[:400], "trace": traceback.format_exc()[-800:]}
        row.update(glb=job["glb"], fbx=job["fbx"], sec=round(time.time() - t, 2))
        out.append(row)
        print("CG_FBX", json.dumps({"fbx": job["fbx"], "ok": row["ok"]}), flush=True)
    with open(argv[1], "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":  # Blender runs --python scripts as __main__
    main()
