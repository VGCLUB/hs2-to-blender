"""HS2 (manifest.json) -> Blender -> export statique pret pour Unity.

A executer dans Blender 5.3 (l'add-on HS22Blender doit etre installe et actif,
avec le correctif du masque de sourcils) :

    blender.exe --background --python blender_export_to_unity.py -- \
        --manifest "E:\\mega\\hs2\\UserData\\HS22Blender\\<perso>\\manifest.json" \
        --out "D:\\...\\unity_export"

Sorties dans --out :
  <Nom>_Static.fbx       19 meshes statiques, pieds a Z=0, echelle metres
  baked_albedo/BM_<objet>.png   textures de couleur cuites (alpha conserve)
  mapping.json           objets, materiaux, textures, bornes
  export.log             journal

Ce script ne fait que la partie Blender. La partie Unity (import du FBX,
materiaux URP/Lit, prefab, scene, rig OpenXR) est le script C# du projet
Unity : AgentScripts/BuildHatanoScene.cs.
"""

import argparse
import json
import os
import sys
import time
import traceback

import bpy
import numpy as np
from mathutils import Vector


def parse_args():
    argv = sys.argv
    if "--" in argv:
        argv = argv[argv.index("--") + 1:]
    else:
        argv = []
    p = argparse.ArgumentParser(description="HS2 manifest -> FBX + textures cuites pour Unity")
    p.add_argument("--manifest", required=True, help="chemin du manifest.json exporte par HS22Blender")
    p.add_argument("--out", default=None, help="dossier de sortie (defaut: <dossier du manifest>/unity_export)")
    p.add_argument("--name", default=None, help="nom technique force pour le FBX (sans extension)")
    p.add_argument("--exclude-namida", action="store_true",
                   help="ne pas exporter le masque o_namida (cristaux/larmes), ni sa texture cuite")
    return p.parse_args(argv)


ARGS = parse_args()
MANIFEST = os.path.abspath(ARGS.manifest)
if not os.path.isfile(MANIFEST):
    raise SystemExit("manifest introuvable: " + MANIFEST)
OUT = os.path.abspath(ARGS.out) if ARGS.out else os.path.join(os.path.dirname(MANIFEST), "unity_export")
TEX_DIR = os.path.join(OUT, "baked_albedo")
LOG = os.path.join(OUT, "export.log")


def say(*a):
    s = "[HS2->Unity] " + " ".join(str(x) for x in a)
    print(s, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(s + "\n")


def slug(s):
    keep = []
    for c in s:
        keep.append(c if (c.isalnum() or c in "-_") else "_")
    return "".join(keep).strip("_") or "HS2_Character"


def bake_size(name):
    # Visage/corps en 2048, cheveux et vetements en 1024, petits elements 512/256.
    if name in ("o_head", "o_body_cf"):
        return 2048
    if name.startswith("cf_O_hair"):
        return 1024
    if name.startswith("o_") and any(k in name for k in ("top_", "bra_", "shorts_", "bot_", "shoes_")):
        return 1024
    if name.startswith("o_eye") or name in ("o_namida", "o_eyeshadow"):
        return 512
    if name in ("o_tang", "o_tooth"):
        return 256
    return 1024


def empty_scene():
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


def main():
    os.makedirs(TEX_DIR, exist_ok=True)
    with open(LOG, "w", encoding="utf-8") as f:
        f.write("")
    with open(MANIFEST, "r", encoding="utf-8") as f:
        manifest = json.load(f)
    raw_name = ARGS.name or manifest.get("character_name") or "HS2_Character"
    char_slug = slug(raw_name)
    fbx_name = char_slug + "_Static.fbx"

    say("Blender", bpy.app.version_string)
    say("manifest", MANIFEST)
    say("out", OUT)
    addon_ok = "hs2_to_blender_importer" in bpy.context.preferences.addons
    say("addon HS2 actif:", addon_ok)
    if not addon_ok:
        raise RuntimeError("Active d'abord l'add-on 'HS2 to Blender Importer' dans Blender.")

    empty_scene()
    t = time.time()
    st = bpy.ops.import_scene.hs2_character_bundle(filepath=MANIFEST, import_mode="STATIC_SNAPSHOT")
    say("import STATIC_SNAPSHOT", st, round(time.time() - t, 2), "s")
    all_meshes = [o for o in bpy.data.objects if o.type == "MESH"]
    hidden_meshes = [
        o for o in all_meshes
        if o.hide_viewport or o.hide_render or o.hide_get() or bool(o.get("hs2_shadow_only"))
    ]
    if hidden_meshes:
        say("meshes masques/shadow-only exclus:", ", ".join(sorted(o.name for o in hidden_meshes)))
    meshes = [o for o in all_meshes if o not in hidden_meshes]
    if ARGS.exclude_namida:
        before = len(meshes)
        meshes = [o for o in meshes if o.name != "o_namida"]
        say("o_namida: EXCLU de l'export (objets mailles: %d -> %d)" % (before, len(meshes)))
        stale = os.path.join(TEX_DIR, "BM_o_namida.png")
        if os.path.isfile(stale):
            try:
                os.remove(stale)
            except Exception:
                pass
    else:
        say("o_namida: inclus dans l'export (defaut)")
    say("meshes", len(meshes), "armatures", len([o for o in bpy.data.objects if o.type == "ARMATURE"]))
    if not meshes:
        raise RuntimeError("Aucun mesh importe.")

    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.device = "CPU"
    scene.cycles.samples = 1
    try:
        scene.cycles.use_denoising = False
    except Exception:
        pass

    manifest_dir = os.path.dirname(MANIFEST)
    mats_by_id = {m.get("id"): m for m in manifest.get("materials", []) if isinstance(m, dict)}
    meshes_by_name = {m.get("name"): m for m in manifest.get("meshes", []) if isinstance(m, dict)}

    def _find_manifest_mat(obj_name):
        m_rec = meshes_by_name.get(obj_name)
        if not m_rec:
            return None
        for mid in (m_rec.get("materials") or []):
            if mid in mats_by_id:
                return mats_by_id[mid]
        return None

    def _save_rgba_png(name, w, h, rgba_flat, out_path):
        img = bpy.data.images.new(name, w, h, alpha=True)
        img.colorspace_settings.name = "Non-Color"
        img.pixels.foreach_set(rgba_flat)
        img.filepath_raw = out_path
        img.file_format = "PNG"
        img.save()
        bpy.data.images.remove(img)

    # 1) Extraire la texture de sourcils separee (o_head _Texture3 canal Bleu -> BM_o_head_eyebrows.png)
    #    pour que Unity puisse les afficher en calque UV2 net et reglable sans re-baker.
    eyebrow_meta = None
    head_mat = _find_manifest_mat("o_head")
    if head_mat:
        tex3 = (head_mat.get("textures") or {}).get("_Texture3")
        if tex3 and tex3.get("file"):
            src_eb = os.path.join(manifest_dir, tex3["file"].replace("/", os.sep))
            if os.path.isfile(src_eb):
                try:
                    eb_img = bpy.data.images.load(src_eb, check_existing=False)
                    eb_img.colorspace_settings.name = "Non-Color"
                    w, h = eb_img.size[0], eb_img.size[1]
                    buf = np.empty(w * h * 4, dtype=np.float32)
                    eb_img.pixels.foreach_get(buf)
                    bpy.data.images.remove(eb_img)
                    px = buf.reshape((h, w, 4))
                    out_px = np.ones((h, w, 4), dtype=np.float32)
                    out_px[..., 3] = np.clip(px[..., 2], 0.0, 1.0)  # canal Bleu = masque sourcils HS2
                    eb_out_name = "BM_o_head_eyebrows.png"
                    _save_rgba_png("BM_o_head_eyebrows", w, h, out_px.ravel(), os.path.join(TEX_DIR, eb_out_name))
                    eb_col = (head_mat.get("colors") or {}).get("_Color3") or [0.08, 0.05, 0.04, 0.95]
                    eb_uv = (head_mat.get("vectors") or {}).get("_Texture3UV") or [0.0, 0.0, 1.0, 1.0]
                    eb_rot = float((head_mat.get("floats") or {}).get("_Texture3Rotator", 0.0))
                    eyebrow_meta = {
                        "texture": eb_out_name,
                        "size": [w, h],
                        "color": [float(x) for x in eb_col[:4]],
                        "uv": [float(x) for x in eb_uv[:4]],
                        "rotation": eb_rot,
                        "pivot": [0.5, 0.45],
                    }
                    say("eyebrow layer ->", eb_out_name, f"{w}x{h}", "color=", eyebrow_meta["color"], "uv=", eyebrow_meta["uv"])
                except Exception as ex:
                    say("WARN eyebrow extract failed:", ex)

    # 2) Composer les cils nativement a pleine resolution (2048x1024) depuis _MainTex (canal Rouge)
    #    au lieu d'un bake Cycles 512x512 qui floute et fusionne les brins fins.
    eyelash_meta = None
    lash_mat = _find_manifest_mat("o_eyelashes")
    if lash_mat:
        l_tex = (lash_mat.get("textures") or {}).get("_MainTex")
        if l_tex and l_tex.get("file"):
            src_el = os.path.join(manifest_dir, l_tex["file"].replace("/", os.sep))
            if os.path.isfile(src_el):
                try:
                    el_img = bpy.data.images.load(src_el, check_existing=False)
                    el_img.colorspace_settings.name = "Non-Color"
                    w, h = el_img.size[0], el_img.size[1]
                    buf = np.empty(w * h * 4, dtype=np.float32)
                    el_img.pixels.foreach_get(buf)
                    bpy.data.images.remove(el_img)
                    px = buf.reshape((h, w, 4))
                    el_col = (lash_mat.get("colors") or {}).get("_Color") or [0.15, 0.12, 0.10, 0.85]
                    shader_l = (lash_mat.get("shader") or "").lower()
                    is_ait_lash = ("ait" in shader_l) or ("eyelash" in shader_l)
                    alpha_src = px[..., 0] if is_ait_lash else px[..., 3]
                    out_px = np.empty((h, w, 4), dtype=np.float32)
                    out_px[..., 0] = float(el_col[0])
                    out_px[..., 1] = float(el_col[1])
                    out_px[..., 2] = float(el_col[2])
                    out_px[..., 3] = np.clip(alpha_src, 0.0, 1.0)
                    el_out_name = "BM_o_eyelashes.png"
                    _save_rgba_png("BM_o_eyelashes", w, h, out_px.ravel(), os.path.join(TEX_DIR, el_out_name))
                    eyelash_meta = {
                        "texture": el_out_name,
                        "size": [w, h],
                        "color": [float(x) for x in el_col[:4]],
                        "alpha": float(el_col[3]) if len(el_col) > 3 else 1.0,
                        "native": True,
                    }
                    say("eyelash native ->", el_out_name, f"{w}x{h}", "color=", eyelash_meta["color"])
                except Exception as ex:
                    say("WARN native eyelash compose failed:", ex)

    objects = {}
    for o in sorted(meshes, key=lambda x: x.name):
        if len(o.material_slots) != 1 or o.material_slots[0].material is None:
            say("WARN material slots", o.name, len(o.material_slots))
            continue
        mat = o.material_slots[0].material

        # Si o_eyelashes a deja ete compose en haute resolution native, ne pas l'ecraser par un bake 512px.
        if o.name == "o_eyelashes" and eyelash_meta is not None:
            objects[o.name] = {
                "object": o.name,
                "material_original": mat.name,
                "albedo": eyelash_meta["texture"],
                "size": eyelash_meta["size"][0],
                "native_size": eyelash_meta["size"],
                "alpha": eyelash_meta["alpha"],
                "vertices": len(o.data.vertices),
                "polygons": len(o.data.polygons),
            }
            continue

        # Si les sourcils sont exportes sur un calque separe, les couper pendant le bake de o_head
        # pour garder BM_o_head.png = peau/maquillage pur (pas de double sourcil).
        saved_eb_factors = []
        if o.name == "o_head" and eyebrow_meta is not None and mat.node_tree:
            for n in mat.node_tree.nodes:
                if n.label == "HS2_Eyebrow_Factor" and len(n.inputs) > 1:
                    saved_eb_factors.append((n, n.inputs[1].default_value))
                    n.inputs[1].default_value = 0.0

        sz = bake_size(o.name)
        img_name = "BM_" + "".join(c if c.isalnum() or c == "_" else "_" for c in o.name)
        img = bpy.data.images.new(img_name, sz, sz, alpha=True)
        img.colorspace_settings.name = "sRGB"
        nt = mat.node_tree
        node = nt.nodes.new("ShaderNodeTexImage")
        node.image = img
        node.location = (-2000, 0)
        for n in nt.nodes:
            n.select = False
        node.select = True
        nt.nodes.active = node

        bpy.ops.object.select_all(action="DESELECT")
        o.select_set(True)
        bpy.context.view_layer.objects.active = o
        t0 = time.time()
        bpy.ops.object.bake(type="DIFFUSE", pass_filter={"COLOR"}, margin=16, use_clear=True)
        for n, old_v in saved_eb_factors:
            n.inputs[1].default_value = old_v
        path = os.path.join(TEX_DIR, img_name + ".png")
        img.filepath_raw = path
        img.file_format = "PNG"
        img.save()
        say("bake", o.name, "->", os.path.basename(path), sz, round(time.time() - t0, 1), "s")
        objects[o.name] = {
            "object": o.name,
            "material_original": mat.name,
            "albedo": os.path.basename(path),
            "size": sz,
            "vertices": len(o.data.vertices),
            "polygons": len(o.data.polygons),
        }

    # Pieds a Z=0 en Blender -> Y=0 en Unity.
    deps = bpy.context.evaluated_depsgraph_get()
    minz = 1e9
    for o in meshes:
        eo = o.evaluated_get(deps)
        mn, mx = eo.bound_box[0], eo.bound_box[6]
        minz = min(minz, (eo.matrix_world @ Vector(mn)).z, (eo.matrix_world @ Vector(mx)).z)
    say("min Z avant decalage", round(minz, 5))
    for o in meshes:
        o.location.z -= minz
    bpy.context.view_layer.update()
    for rec in objects.values():
        rec["ground_offset_blender_z"] = round(minz, 5)

    minv = [1e9, 1e9, 1e9]
    maxv = [-1e9, -1e9, -1e9]
    for o in meshes:
        for c in o.bound_box:
            w = o.matrix_world @ Vector(c)
            for i in range(3):
                minv[i] = min(minv[i], w[i])
                maxv[i] = max(maxv[i], w[i])
    say("bornes finales", [round(v, 3) for v in minv], [round(v, 3) for v in maxv])

    bpy.ops.object.select_all(action="DESELECT")
    for o in meshes:
        o.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    FBX = os.path.join(OUT, fbx_name)
    bpy.ops.export_scene.fbx(
        filepath=FBX,
        use_selection=True,
        object_types={"MESH"},
        apply_scale_options="FBX_SCALE_ALL",
        axis_forward="-Z",
        axis_up="Y",
        add_leaf_bones=False,
        bake_anim=False,
        use_mesh_modifiers=True,
        mesh_smooth_type="FACE",
        use_tspace=True,
        path_mode="STRIP",
        embed_textures=False,
    )
    say("FBX", FBX, os.path.getsize(FBX))

    meta = {
        "character": raw_name,
        "source_manifest": MANIFEST,
        "fbx": fbx_name,
        "o_namida_included": not ARGS.exclude_namida,
        "eyebrow": eyebrow_meta,
        "eyelash": eyelash_meta,
        "ground_offset_blender_z": round(minz, 5),
        "bounds_blender": {"min": [round(v, 6) for v in minv], "max": [round(v, 6) for v in maxv]},
        "objects": objects,
    }
    with open(os.path.join(OUT, "mapping.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
    say("DONE", len(objects), "meshes,", fbx_name)


try:
    main()
except Exception:
    traceback.print_exc()
    try:
        say("FAILED", traceback.format_exc())
    except Exception:
        pass
    sys.exit(1)
