"""Export rigged HS2 character (armature + skinned meshes) to FBX for Unity.

Usage:
  blender --background --python blender_export_rigged_to_unity.py -- \
      --manifest <manifest.json> --out <dir> [--name Vero_Rigged] [--exclude-namida]

It mirrors the current Miwa pipeline: import RIG_POSED, drop blend shapes, remove
hidden/shadow-only meshes (flag hs2_shadow_only), then export armature + visible meshes.
No animation is baked: the Idle comes from the Humanoid animation pack in Unity.
Baked albedo textures are produced separately by blender_export_to_unity.py (static bake).
"""
import argparse
import os
import sys
import time
import traceback

import bpy
from mathutils import Vector


def parse_args():
    argv = sys.argv
    if "--" in argv:
        argv = argv[argv.index("--") + 1:]
    else:
        argv = []
    p = argparse.ArgumentParser(description="HS2 manifest -> FBX rigge pour Unity")
    p.add_argument("--manifest", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--name", default=None, help="nom du FBX sans extension (defaut: <personnage>_Rigged)")
    p.add_argument("--exclude-namida", action="store_true", help="retirer o_namida de l'export")
    p.add_argument("--no-blendshapes", action="store_true", help="ne pas importer/exporter les BlendShapes faciaux")
    p.add_argument("--keep-unused-bones", "--keep-unused-skirt-bones", dest="keep_unused_bones", action="store_true",
                   help="conserver tous les os meme sans poids (par defaut les os inutilises sont elagues)")
    return p.parse_args(argv)


ARGS = parse_args()
MANIFEST = os.path.abspath(ARGS.manifest)
OUT = os.path.abspath(ARGS.out)
os.makedirs(OUT, exist_ok=True)
LOG = os.path.join(OUT, "export_rigged.log")


def say(*a):
    s = "[RIG] " + " ".join(str(x) for x in a)
    print(s, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(s + "\n")


def run():
    open(LOG, "w").close()
    for ob in list(bpy.data.objects):
        bpy.data.objects.remove(ob, do_unlink=True)
    for c in list(bpy.data.collections):
        bpy.data.collections.remove(c)
    for me in list(bpy.data.meshes):
        bpy.data.meshes.remove(me)
    for mat in list(bpy.data.materials):
        bpy.data.materials.remove(mat)
    for cam in list(bpy.data.cameras):
        bpy.data.cameras.remove(cam)
    for ld in list(bpy.data.lights):
        bpy.data.lights.remove(ld)

    want_bs = not ARGS.no_blendshapes
    t = time.time()
    st = bpy.ops.import_scene.hs2_character_bundle(
        filepath=MANIFEST, import_mode="RIG_POSED", import_blendshapes=want_bs,
        add_live_shapekey=False, match_color_management=False)
    say("import RIG_POSED (blendshapes=%s)" % want_bs, st, round(time.time() - t, 2), "s")
    arms = [o for o in bpy.data.objects if o.type == "ARMATURE"]
    all_meshes = [o for o in bpy.data.objects if o.type == "MESH"]
    hidden = [o for o in all_meshes if o.hide_viewport or o.hide_render or o.hide_get() or bool(o.get("hs2_shadow_only"))]
    if hidden:
        say("meshes masques/shadow-only exclus:", ", ".join(sorted(o.name for o in hidden)))
    meshes = [o for o in all_meshes if o not in hidden]
    if ARGS.exclude_namida:
        before = len(meshes)
        meshes = [o for o in meshes if o.name != "o_namida"]
        say("o_namida: EXCLU (%d -> %d meshes)" % (before, len(meshes)))
    else:
        say("o_namida: inclus (defaut)")
    say("meshes", len(meshes), "armatures", len(arms), "bones", len(arms[0].data.bones) if arms else 0)
    say("shape keys total", sum(len(o.data.shape_keys.key_blocks) for o in meshes if o.data.shape_keys))
    if not arms:
        raise RuntimeError("Aucune armature importee")
    arm = arms[0]
    say("armature", arm.name, "loc/rot/scale", tuple(round(v, 4) for v in arm.location),
        tuple(round(v, 4) for v in arm.rotation_euler), tuple(round(v, 4) for v in arm.scale))

    # Bornes evaluatees de la pose importee (information seulement).
    deps = bpy.context.evaluated_depsgraph_get()
    mn = Vector((1e9, 1e9, 1e9)); mx = Vector((-1e9, -1e9, -1e9))
    for o in meshes:
        eo = o.evaluated_get(deps); me = eo.to_mesh()
        for v in me.vertices:
            w = eo.matrix_world @ v.co
            for i in range(3):
                mn[i] = min(mn[i], w[i]); mx[i] = max(mx[i], w[i])
        eo.to_mesh_clear()
    say("posed bounds", [round(v, 3) for v in mn], [round(v, 3) for v in mx])

    for o in meshes:
        for m in list(o.modifiers):
            if m.type == "ARMATURE":
                m.show_viewport = True; m.show_render = True

    # Elaguer automatiquement tous les os inutilises (vetements, jupes, shorts, hauts, accessoires,
    # dummies HS2 sans poids) tout en protegeant 100% du rig Humanoid Unity + tous les os ponderes
    # + 1 os pointe direct sur les chaines de tissu/cheveux pour Magica Cloth 2.
    if not ARGS.keep_unused_bones:
        weighted_bones = set()
        for o in meshes:
            vg_names = {g.index: g.name for g in o.vertex_groups}
            for v in o.data.vertices:
                for g in v.groups:
                    if g.weight > 0.005 and g.group in vg_names:
                        weighted_bones.add(vg_names[g.group])

        humanoid_required = {
            "cf_J_Hips", "cf_J_Spine01", "cf_J_Spine02", "cf_J_Spine03",
            "cf_J_Neck", "cf_J_Head",
            "cf_J_Shoulder_L", "cf_J_Shoulder_R",
            "cf_J_ArmUp00_L", "cf_J_ArmUp00_R",
            "cf_J_ArmLow01_L", "cf_J_ArmLow01_R",
            "cf_J_Hand_L", "cf_J_Hand_R",
            "cf_J_LegUp00_L", "cf_J_LegUp00_R",
            "cf_J_LegLow01_L", "cf_J_LegLow01_R",
            "cf_J_Foot01_L", "cf_J_Foot01_R",
            "cf_J_Toes01_L", "cf_J_Toes01_R",
            "cf_J_eye_rs_L", "cf_J_eye_rs_R",
        }
        for side in ("L", "R"):
            for finger in ("Thumb", "Index", "Middle", "Ring", "Little"):
                for idx in (1, 2, 3):
                    humanoid_required.add(f"cf_J_Hand_{finger}0{idx}_{side}")

        def _is_physics_chain_bone(bname):
            low = bname.lower()
            return (low.startswith("cf_j_sk_") or low.startswith("cf_j_legsk_")
                    or "hair" in low or "cloth" in low or "ribbon" in low or "tie" in low)

        keep_bones = set()
        for b in arm.data.bones:
            if b.name in weighted_bones or b.name in humanoid_required:
                keep_bones.add(b.name)
                p = b.parent
                while p is not None:
                    keep_bones.add(p.name)
                    p = p.parent
                # Garder 1 seul os enfant pointe pour que Magica Cloth 2 puisse plier le dernier os pondere
                if b.name in weighted_bones and _is_physics_chain_bone(b.name):
                    for ch in b.children:
                        if _is_physics_chain_bone(ch.name):
                            keep_bones.add(ch.name)

        to_prune = [b.name for b in arm.data.bones if b.name not in keep_bones]
        if to_prune:
            bpy.ops.object.select_all(action="DESELECT")
            arm.select_set(True)
            bpy.context.view_layer.objects.active = arm
            bpy.ops.object.mode_set(mode="EDIT")
            ebones = arm.data.edit_bones
            removed = 0
            for bname in to_prune:
                eb = ebones.get(bname)
                if eb is not None:
                    ebones.remove(eb)
                    removed += 1
            bpy.ops.object.mode_set(mode="OBJECT")
            say(f"bone prune (all clothing/unused): {removed} os inutiles supprimes ({len(arm.data.bones)} conserves)")

    char_name = ARGS.name or ((bpy.path.clean_name(arm.name).replace("_Rig", "")) + "_Rigged")
    fbx_name = char_name if char_name.endswith(".fbx") else char_name + ".fbx"
    bpy.ops.object.select_all(action="DESELECT")
    arm.select_set(True)
    for o in meshes:
        o.select_set(True)
    bpy.context.view_layer.objects.active = arm

    FBX = os.path.join(OUT, fbx_name)
    bpy.ops.export_scene.fbx(
        filepath=FBX,
        use_selection=True,
        object_types={"ARMATURE", "MESH"},
        apply_scale_options="FBX_SCALE_ALL",
        axis_forward="-Z", axis_up="Y",
        add_leaf_bones=False,
        primary_bone_axis="Y", secondary_bone_axis="X",
        bake_anim=False,
        use_mesh_modifiers=False,
        mesh_smooth_type="FACE",
        use_tspace=True,
        path_mode="STRIP",
        embed_textures=False,
        use_armature_deform_only=False,
    )
    say("FBX", FBX, os.path.getsize(FBX))
    say("DONE", len(meshes), "meshes,", os.path.basename(FBX))


try:
    run()
except Exception:
    say("FAILED", traceback.format_exc())
    raise
