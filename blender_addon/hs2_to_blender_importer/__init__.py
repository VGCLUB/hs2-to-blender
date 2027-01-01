bl_info = {
    "name": "HS2 to Blender Importer (HS22Blender)",
    "author": "HS22Blender",
    "version": (1, 2, 0),
    "blender": (4, 2, 0),
    "location": "File > Import > HS2 Character Bundle (manifest.json) | View3D > Sidebar > HS2 Import",
    "description": "Import Honey Select 2 & StudioNEOV2 characters and play HS2 Practice-Room style VMD dance, facial expressions, camera & music in Blender 5.1",
    "category": "Import-Export",
}

import json
import os
import struct
import time

import bpy
import numpy as np
from bpy.props import (
    BoolProperty,
    EnumProperty,
    FloatProperty,
    IntProperty,
    StringProperty,
)
from bpy_extras.io_utils import ImportHelper
from mathutils import Matrix, Quaternion, Vector

from . import vmd_dance


# ==============================================================================
# Coordinate Conversion: Unity (LH, +Y up, +Z forward) -> Blender (RH, +Z up, -Y forward)
# Orthogonal reflection: (x, y, z)_unity -> (-x, -z, y)_blender
# Determinant = -1 => reverses triangle winding (i0, i1, i2) -> (i0, i2, i1)
# Similarity transform M_b = C @ M_u @ C^T preserves det(M_b) = det(M_u) > 0!
# HS2 uses decimeters (1 unit = 0.1 m), so global_scale=0.1 yields real metric height (~1.5m).
# ==============================================================================

C_MAT = Matrix((
    (-1.0,  0.0,  0.0, 0.0),
    ( 0.0,  0.0, -1.0, 0.0),
    ( 0.0,  1.0,  0.0, 0.0),
    ( 0.0,  0.0,  0.0, 1.0),
))
C_INV = C_MAT.transposed()


def unity_mat_to_blender(flat16, scale=1.0):
    m_u = Matrix((
        (flat16[0],  flat16[1],  flat16[2],  flat16[3]),
        (flat16[4],  flat16[5],  flat16[6],  flat16[7]),
        (flat16[8],  flat16[9],  flat16[10], flat16[11]),
        (flat16[12], flat16[13], flat16[14], flat16[15]),
    ))
    m_b = C_MAT @ m_u @ C_INV
    if abs(scale - 1.0) > 1e-6:
        m_b[0][3] *= scale
        m_b[1][3] *= scale
        m_b[2][3] *= scale
    return m_b


def unity_vecs_to_blender_np(arr_nx3, scale=1.0):
    out = np.empty_like(arr_nx3, dtype=np.float32)
    out[:, 0] = -arr_nx3[:, 0] * scale
    out[:, 1] = -arr_nx3[:, 2] * scale
    out[:, 2] =  arr_nx3[:, 1] * scale
    return out


def orthonormalize_matrix4(mat):
    """Extract a clean right-handed rigid 4x4 (rotation + translation, unit scale) for Blender EditBones."""
    loc = mat.to_translation()
    col0 = Vector((mat[0][0], mat[1][0], mat[2][0]))
    col1 = Vector((mat[0][1], mat[1][1], mat[2][1]))

    if col1.length < 1e-6:
        col1 = Vector((0.0, 0.0, 1.0))
    else:
        col1.normalize()

    if col0.length < 1e-6:
        col0 = Vector((1.0, 0.0, 0.0)) if abs(col1.x) < 0.9 else Vector((0.0, 1.0, 0.0))
    col0 = col0 - col1 * col0.dot(col1)
    if col0.length < 1e-6:
        col0 = Vector((1.0, 0.0, 0.0)) if abs(col1.x) < 0.9 else Vector((0.0, 1.0, 0.0))
        col0 = col0 - col1 * col0.dot(col1)
    col0.normalize()

    col2 = col0.cross(col1)
    if col2.length < 1e-6:
        col2 = Vector((0.0, 0.0, 1.0))
    else:
        col2.normalize()
    col0 = col1.cross(col2).normalized()

    return Matrix((
        (col0.x, col1.x, col2.x, loc.x),
        (col0.y, col1.y, col2.y, loc.y),
        (col0.z, col1.z, col2.z, loc.z),
        (0.0,    0.0,    0.0,    1.0),
    ))


# ==============================================================================
# Binary .h2bm Reader
# ==============================================================================

def read_h2bm(filepath, scale=0.1):
    with open(filepath, "rb") as f:
        data = f.read()

    if data[0:4] != b"H2BM":
        raise ValueError(f"Invalid .h2bm file magic: {data[0:4]!r}")
    version, flags, v_count, sub_count, bs_count = struct.unpack_from("<iIiii", data, 4)
    pos = 24

    has_normals = bool(flags & 1)
    has_uv0 = bool(flags & 2)
    has_uv1 = bool(flags & 4)
    has_colors = bool(flags & 8)
    has_live = bool(flags & 16)
    has_weights = bool(flags & 32)
    has_blendshapes = bool(flags & 64)

    def take_f32(n):
        nonlocal pos
        arr = np.frombuffer(data, dtype="<f4", count=n, offset=pos)
        pos += n * 4
        return arr

    def take_i32(n):
        nonlocal pos
        arr = np.frombuffer(data, dtype="<i4", count=n, offset=pos)
        pos += n * 4
        return arr

    def take_u8(n):
        nonlocal pos
        arr = np.frombuffer(data, dtype=np.uint8, count=n, offset=pos)
        pos += n
        return arr

    bind_verts = unity_vecs_to_blender_np(take_f32(v_count * 3).reshape((v_count, 3)), scale=scale)
    bind_normals = None
    if has_normals:
        bind_normals = unity_vecs_to_blender_np(take_f32(v_count * 3).reshape((v_count, 3)), scale=1.0)

    uv0 = take_f32(v_count * 2).reshape((v_count, 2)).copy() if has_uv0 else None
    uv1 = take_f32(v_count * 2).reshape((v_count, 2)).copy() if has_uv1 else None
    vcols = take_u8(v_count * 4).reshape((v_count, 4)).copy() if has_colors else None

    live_verts = None
    if has_live:
        live_verts = unity_vecs_to_blender_np(take_f32(v_count * 3).reshape((v_count, 3)), scale=scale)

    bone_ids = None
    bone_weights = None
    if has_weights:
        bone_ids = take_i32(v_count * 4).reshape((v_count, 4)).copy()
        bone_weights = take_f32(v_count * 4).reshape((v_count, 4)).copy()

    submeshes = []
    for _ in range(sub_count):
        tri_len = struct.unpack_from("<i", data, pos)[0]
        pos += 4
        tris = take_i32(tri_len).reshape((-1, 3))
        submeshes.append(tris[:, [0, 2, 1]].copy())

    blendshapes = []
    if has_blendshapes:
        for _ in range(bs_count):
            name_len = struct.unpack_from("<i", data, pos)[0]
            pos += 4
            bs_name = data[pos:pos + name_len].decode("utf-8", errors="replace")
            pos += name_len
            weight, nz_count = struct.unpack_from("<fi", data, pos)
            pos += 8
            if nz_count > 0:
                dt = np.dtype([("idx", "<i4"), ("x", "<f4"), ("y", "<f4"), ("z", "<f4")])
                recs = np.frombuffer(data, dtype=dt, count=nz_count, offset=pos)
                pos += nz_count * 16
                indices = recs["idx"].copy()
                deltas_u = np.stack([recs["x"], recs["y"], recs["z"]], axis=1)
                deltas_b = unity_vecs_to_blender_np(deltas_u, scale=scale)
            else:
                indices = np.zeros((0,), dtype=np.int32)
                deltas_b = np.zeros((0, 3), dtype=np.float32)
            blendshapes.append((bs_name, float(weight), indices, deltas_b))

    return {
        "version": version,
        "v_count": v_count,
        "bind_verts": bind_verts,
        "bind_normals": bind_normals,
        "uv0": uv0,
        "uv1": uv1,
        "vcols": vcols,
        "live_verts": live_verts,
        "bone_ids": bone_ids,
        "bone_weights": bone_weights,
        "submeshes": submeshes,
        "blendshapes": blendshapes,
    }


# ==============================================================================
# HS2 Material & PBR Shader Reconstruction (Blender 5.1 Cycles & EEVEE Next)
# ==============================================================================

def _set_render_method(mat, method):
    if hasattr(mat, "surface_render_method"):
        mat.surface_render_method = method
    elif hasattr(mat, "blend_method"):
        mat.blend_method = "BLEND" if method == "BLENDED" else "HASHED"


def _load_image(bundle_dir, rel_path, colorspace="sRGB", img_cache=None):
    """Load PNG texture with CHANNEL_PACKED alpha mode so Unity A=0 never turns RGB black!"""
    if not rel_path:
        return None
    abs_path = os.path.normpath(os.path.join(bundle_dir, rel_path))
    if not os.path.isfile(abs_path):
        return None
    cache_key = (abs_path, colorspace)
    if img_cache is not None and cache_key in img_cache:
        return img_cache[cache_key]
    img = bpy.data.images.load(abs_path, check_existing=True)
    # CRITICAL FOR HS2/UNITY: Unity textures pack masks/gloss in Alpha (often A=0 on skin RT!).
    # Setting alpha_mode='CHANNEL_PACKED' prevents Blender/Cycles from premultiplying RGB by A=0!
    img.alpha_mode = "CHANNEL_PACKED"
    if img.colorspace_settings.name != colorspace:
        try:
            img.colorspace_settings.name = colorspace
        except Exception:
            pass
    if img_cache is not None:
        img_cache[cache_key] = img
    return img


def _add_tex_node(nodes, links, img, label, loc, scale=None, offset=None, tex_coord_out=None, extension="REPEAT"):
    tex = nodes.new("ShaderNodeTexImage")
    tex.image = img
    tex.label = label
    tex.extension = extension
    tex.location = loc
    sx, sy = (scale[0], scale[1]) if scale and len(scale) >= 2 else (1.0, 1.0)
    ox, oy = (offset[0], offset[1]) if offset and len(offset) >= 2 else (0.0, 0.0)
    if (abs(sx - 1.0) > 1e-4 or abs(sy - 1.0) > 1e-4 or abs(ox) > 1e-4 or abs(oy) > 1e-4) and tex_coord_out is not None:
        mp = nodes.new("ShaderNodeMapping")
        mp.location = (loc[0] - 220, loc[1])
        mp.inputs["Location"].default_value = (ox, oy, 0.0)
        mp.inputs["Scale"].default_value = (sx, sy, 1.0)
        links.new(tex_coord_out, mp.inputs["Vector"])
        links.new(mp.outputs["Vector"], tex.inputs["Vector"])
    return tex


def _find_tex(textures_dict, candidates):
    for key in candidates:
        if key in textures_dict and textures_dict[key].get("file"):
            return key, textures_dict[key]
    return None, None


def _srgb_to_linear(v):
    v = max(0.0, float(v))
    if v <= 0.04045:
        return v / 12.92
    return ((v + 0.055) / 1.055) ** 2.4


def _get_color(colors_dict, candidates, default=(1.0, 1.0, 1.0, 1.0), to_linear=True):
    for key in candidates:
        if key in colors_dict and len(colors_dict[key]) >= 3:
            c = colors_dict[key]
            r, g, b = float(c[0]), float(c[1]), float(c[2])
            a = float(c[3]) if len(c) > 3 else 1.0
            if to_linear:
                return (_srgb_to_linear(r), _srgb_to_linear(g), _srgb_to_linear(b), a)
            return (r, g, b, a)
    if to_linear:
        return (_srgb_to_linear(default[0]), _srgb_to_linear(default[1]), _srgb_to_linear(default[2]), float(default[3]))
    return default


def _get_float(floats_dict, candidates, default=0.0):
    for key in candidates:
        if key in floats_dict:
            return float(floats_dict[key])
    return default


def _set_bsdf_input(bsdf, name, value):
    sock = bsdf.inputs.get(name)
    if sock is not None:
        sock.default_value = value


def _ensure_hs2_hair_node_group():
    """Editable HS2 Hair Controls node group handling HS2 hair_07/08 channel-packed MainTex & ColorMask."""
    group_name = "HS2_Hair_Controls"
    if group_name in bpy.data.node_groups:
        return bpy.data.node_groups[group_name]

    ng = bpy.data.node_groups.new(group_name, "ShaderNodeTree")
    iface = ng.interface
    iface.new_socket("Base Color", in_out="INPUT", socket_type="NodeSocketColor").default_value = (0.75, 0.68, 0.59, 1.0)
    iface.new_socket("Top Color", in_out="INPUT", socket_type="NodeSocketColor").default_value = (0.78, 0.77, 0.76, 1.0)
    iface.new_socket("Under Color", in_out="INPUT", socket_type="NodeSocketColor").default_value = (0.92, 0.83, 0.76, 1.0)
    iface.new_socket("ColorMask", in_out="INPUT", socket_type="NodeSocketColor").default_value = (0.0, 0.0, 0.0, 1.0)
    s_cm = iface.new_socket("Use ColorMask", in_out="INPUT", socket_type="NodeSocketFloat")
    s_cm.default_value = 0.0
    s_cm.min_value = 0.0
    s_cm.max_value = 1.0
    s_strand = iface.new_socket("Strand Detail", in_out="INPUT", socket_type="NodeSocketFloat")
    s_strand.default_value = 0.5
    s_strand.min_value = 0.0
    s_strand.max_value = 1.0
    s_ao = iface.new_socket("Occlusion", in_out="INPUT", socket_type="NodeSocketFloat")
    s_ao.default_value = 1.0
    s_ao.min_value = 0.0
    s_ao.max_value = 1.0
    iface.new_socket("Final Color", in_out="OUTPUT", socket_type="NodeSocketColor")

    nodes = ng.nodes
    links = ng.links
    n_in = nodes.new("NodeGroupInput")
    n_in.location = (-780, 0)
    n_out = nodes.new("NodeGroupOutput")
    n_out.location = (680, 0)

    # UV Y fallback gradient (bottom=Under, top=Top)
    tc = nodes.new("ShaderNodeTexCoord")
    tc.location = (-780, -340)
    sep_uv = nodes.new("ShaderNodeSeparateXYZ")
    sep_uv.location = (-580, -340)
    links.new(tc.outputs["UV"], sep_uv.inputs["Vector"])

    mix_uv = nodes.new("ShaderNodeMix")
    mix_uv.data_type = "RGBA"
    mix_uv.location = (-340, -280)
    links.new(sep_uv.outputs["Y"], mix_uv.inputs["Factor"])
    links.new(n_in.outputs["Under Color"], mix_uv.inputs["A"])
    links.new(n_in.outputs["Top Color"], mix_uv.inputs["B"])

    mix_base_uv = nodes.new("ShaderNodeMix")
    mix_base_uv.data_type = "RGBA"
    mix_base_uv.inputs["Factor"].default_value = 0.45
    mix_base_uv.location = (-120, -200)
    links.new(n_in.outputs["Base Color"], mix_base_uv.inputs["A"])
    links.new(mix_uv.outputs["Result"], mix_base_uv.inputs["B"])

    # HS2 hair_07/08 ColorMask: G=Top gradient, B=Under gradient (R is base/full mask ~255)
    sep_mask = nodes.new("ShaderNodeSeparateColor")
    sep_mask.location = (-560, -560)
    links.new(n_in.outputs["ColorMask"], sep_mask.inputs["Color"])

    mix_top = nodes.new("ShaderNodeMix")
    mix_top.data_type = "RGBA"
    mix_top.location = (-280, -480)
    links.new(sep_mask.outputs["Green"], mix_top.inputs["Factor"])
    links.new(n_in.outputs["Base Color"], mix_top.inputs["A"])
    links.new(n_in.outputs["Top Color"], mix_top.inputs["B"])

    mix_under = nodes.new("ShaderNodeMix")
    mix_under.data_type = "RGBA"
    mix_under.location = (-80, -480)
    links.new(sep_mask.outputs["Blue"], mix_under.inputs["Factor"])
    links.new(mix_top.outputs["Result"], mix_under.inputs["A"])
    links.new(n_in.outputs["Under Color"], mix_under.inputs["B"])

    # Select between UV gradient and ColorMask
    mix_sel = nodes.new("ShaderNodeMix")
    mix_sel.data_type = "RGBA"
    mix_sel.location = (120, -200)
    links.new(n_in.outputs["Use ColorMask"], mix_sel.inputs["Factor"])
    links.new(mix_base_uv.outputs["Result"], mix_sel.inputs["A"])
    links.new(mix_under.outputs["Result"], mix_sel.inputs["B"])

    # Subtle grayscale strand brightness variation: 0.68 + 0.37 * StrandDetail
    mr_strand = nodes.new("ShaderNodeMapRange")
    mr_strand.clamp = True
    mr_strand.location = (120, 40)
    mr_strand.inputs["To Min"].default_value = 0.68
    mr_strand.inputs["To Max"].default_value = 1.05
    links.new(n_in.outputs["Strand Detail"], mr_strand.inputs["Value"])

    # Combine strand modulation with soft Occlusion (0.55 + 0.45 * AO)
    mr_ao = nodes.new("ShaderNodeMapRange")
    mr_ao.clamp = True
    mr_ao.location = (120, 260)
    mr_ao.inputs["To Min"].default_value = 0.55
    mr_ao.inputs["To Max"].default_value = 1.0
    links.new(n_in.outputs["Occlusion"], mr_ao.inputs["Value"])

    mul_mod = nodes.new("ShaderNodeMath")
    mul_mod.operation = "MULTIPLY"
    mul_mod.location = (320, 140)
    links.new(mr_strand.outputs["Result"], mul_mod.inputs[0])
    links.new(mr_ao.outputs["Result"], mul_mod.inputs[1])

    mul_col = nodes.new("ShaderNodeMix")
    mul_col.data_type = "RGBA"
    mul_col.blend_type = "MULTIPLY"
    mul_col.inputs["Factor"].default_value = 1.0
    mul_col.location = (490, 0)
    links.new(mix_sel.outputs["Result"], mul_col.inputs["A"])
    links.new(mul_mod.outputs["Value"], mul_col.inputs["B"])
    links.new(mul_col.outputs["Result"], n_out.inputs["Final Color"])

    return ng


def _build_ait_eye_material_legacy(mat, nodes, links, bsdf, uv_out, textures, colors, floats, bundle_dir, img_cache):
    """Exact multi-layer reconstruction of HS2 AIT/Eye Translucency (Sclera + Iris + Pupil + Highlight + AO)."""
    _set_bsdf_input(bsdf, "Metallic", 0.0)
    _set_bsdf_input(bsdf, "Roughness", 0.06)
    _set_bsdf_input(bsdf, "IOR", 1.38)
    _set_bsdf_input(bsdf, "Coat Weight", 0.9)
    _set_bsdf_input(bsdf, "Coat Roughness", 0.02)
    _set_bsdf_input(bsdf, "Sheen Weight", 0.0)

    c_sclera = _get_color(colors, ["_Color"], (0.92, 0.92, 0.92, 1.0))
    c_iris1 = _get_color(colors, ["_Color2"], (0.18, 0.35, 0.25, 1.0))
    c_iris2 = _get_color(colors, ["_Color3"], (0.55, 0.65, 0.45, 1.0))
    c_high = _get_color(colors, ["_Color4"], (1.0, 0.95, 0.85, 0.6))

    # 1. Sclera base (_MainTex * _Color)
    _, t_main = _find_tex(textures, ["_MainTex"])
    sclera_out = None
    if t_main:
        img = _load_image(bundle_dir, t_main["file"], "sRGB", img_cache)
        if img:
            n_main = _add_tex_node(nodes, links, img, "_MainTex (Sclera)", (-960, 420), t_main.get("scale"), t_main.get("offset"), uv_out)
            mul_sc = nodes.new("ShaderNodeMix")
            mul_sc.data_type = "RGBA"
            mul_sc.blend_type = "MULTIPLY"
            mul_sc.inputs["Factor"].default_value = 1.0
            mul_sc.inputs["B"].default_value = c_sclera
            mul_sc.location = (-660, 420)
            links.new(n_main.outputs["Color"], mul_sc.inputs["A"])
            sclera_out = mul_sc.outputs["Result"]

    cur_col = sclera_out

    # 2. Iris (_Texture2): Blue = iris mask/rays, Green = inner ring/stars, Red = outer sclera
    _, t_iris = _find_tex(textures, ["_Texture2"])
    if t_iris:
        img = _load_image(bundle_dir, t_iris["file"], "Non-Color", img_cache)
        if img:
            n_iris = _add_tex_node(nodes, links, img, "_Texture2 (Iris)", (-960, 120), t_iris.get("scale"), t_iris.get("offset"), uv_out, extension="CLIP")
            sep = nodes.new("ShaderNodeSeparateColor")
            sep.location = (-680, 120)
            links.new(n_iris.outputs["Color"], sep.inputs["Color"])

            # Mix inner iris color (_Color2) with star/ring color (_Color3) by Green channel
            iris_col = nodes.new("ShaderNodeMix")
            iris_col.data_type = "RGBA"
            iris_col.location = (-440, 140)
            iris_col.inputs["A"].default_value = c_iris1
            iris_col.inputs["B"].default_value = c_iris2
            links.new(sep.outputs["Green"], iris_col.inputs["Factor"])

            # Composite iris over sclera using Blue channel as mask
            comp_iris = nodes.new("ShaderNodeMix")
            comp_iris.data_type = "RGBA"
            comp_iris.location = (-220, 320)
            if cur_col is not None:
                links.new(cur_col, comp_iris.inputs["A"])
            else:
                comp_iris.inputs["A"].default_value = c_sclera
            links.new(iris_col.outputs["Result"], comp_iris.inputs["B"])
            links.new(sep.outputs["Blue"], comp_iris.inputs["Factor"])
            cur_col = comp_iris.outputs["Result"]

    # 3. Pupil (_Texture3): Alpha masks dark pupil center (respecting UV scale/offset!)
    _, t_pupil = _find_tex(textures, ["_Texture3"])
    if t_pupil:
        img = _load_image(bundle_dir, t_pupil["file"], "Non-Color", img_cache)
        if img:
            n_pup = _add_tex_node(nodes, links, img, "_Texture3 (Pupil)", (-960, -180), t_pupil.get("scale"), t_pupil.get("offset"), uv_out, extension="CLIP")
            comp_pup = nodes.new("ShaderNodeMix")
            comp_pup.data_type = "RGBA"
            comp_pup.location = (-10, 300)
            if cur_col is not None:
                links.new(cur_col, comp_pup.inputs["A"])
            else:
                comp_pup.inputs["A"].default_value = c_iris1
            comp_pup.inputs["B"].default_value = (c_iris1[0] * 0.08, c_iris1[1] * 0.08, c_iris1[2] * 0.08, 1.0)
            links.new(n_pup.outputs["Alpha"], comp_pup.inputs["Factor"])
            cur_col = comp_pup.outputs["Result"]

    # 4. Eye AO (_TextureSample0 / _OcclusionMap)
    _, t_ao = _find_tex(textures, ["_TextureSample0", "_OcclusionMap"])
    if t_ao and cur_col is not None:
        img = _load_image(bundle_dir, t_ao["file"], "Non-Color", img_cache)
        if img:
            n_ao = _add_tex_node(nodes, links, img, "Eye AO", (-540, 620), t_ao.get("scale"), t_ao.get("offset"), uv_out)
            occ_str = _get_float(floats, ["_OcclusionStrength"], 0.65)
            mul_ao = nodes.new("ShaderNodeMix")
            mul_ao.data_type = "RGBA"
            mul_ao.blend_type = "MULTIPLY"
            mul_ao.inputs["Factor"].default_value = max(0.0, min(0.85, occ_str * 0.6))
            mul_ao.location = (180, 360)
            links.new(cur_col, mul_ao.inputs["A"])
            links.new(n_ao.outputs["Color"], mul_ao.inputs["B"])
            cur_col = mul_ao.outputs["Result"]

    # 5. Additive Highlight (_Texture4 * _Color4) -> Base Color + subtle Emission sparkle!
    _, t_hi = _find_tex(textures, ["_Texture4"])
    if t_hi:
        img = _load_image(bundle_dir, t_hi["file"], "sRGB", img_cache)
        if img:
            n_hi = _add_tex_node(nodes, links, img, "_Texture4 (Highlight)", (-960, -460), t_hi.get("scale"), t_hi.get("offset"), uv_out, extension="CLIP")
            mul_hi = nodes.new("ShaderNodeMix")
            mul_hi.data_type = "RGBA"
            mul_hi.blend_type = "MULTIPLY"
            mul_hi.inputs["Factor"].default_value = 1.0
            mul_hi.inputs["B"].default_value = c_high
            mul_hi.location = (-440, -460)
            links.new(n_hi.outputs["Color"], mul_hi.inputs["A"])

            if cur_col is not None:
                add_hi = nodes.new("ShaderNodeMix")
                add_hi.data_type = "RGBA"
                add_hi.blend_type = "ADD"
                add_hi.clamp_result = True
                add_hi.inputs["Factor"].default_value = max(0.35, min(1.0, c_high[3] * 1.4))
                add_hi.location = (260, 140)
                links.new(cur_col, add_hi.inputs["A"])
                links.new(mul_hi.outputs["Result"], add_hi.inputs["B"])
                cur_col = add_hi.outputs["Result"]

            links.new(mul_hi.outputs["Result"], bsdf.inputs["Emission Color"])
            _set_bsdf_input(bsdf, "Emission Strength", 0.55)

    if cur_col is not None:
        links.new(cur_col, bsdf.inputs["Base Color"])
    else:
        _set_bsdf_input(bsdf, "Base Color", c_iris1)

    # Normal map
    _, t_bump = _find_tex(textures, ["_BumpMap"])
    if t_bump:
        img = _load_image(bundle_dir, t_bump["file"], "Non-Color", img_cache)
        if img:
            n_b = _add_tex_node(nodes, links, img, "_BumpMap", (-440, -720), t_bump.get("scale"), t_bump.get("offset"), uv_out)
            nm = nodes.new("ShaderNodeNormalMap")
            nm.inputs["Strength"].default_value = 0.25
            nm.location = (120, -720)
            links.new(n_b.outputs["Color"], nm.inputs["Color"])
            links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])

    mat.use_backface_culling = False


def _build_ait_eye_material(mat, nodes, links, bsdf, uv_out, textures, colors, floats, vectors, bundle_dir, img_cache):
    """Reconstruction fidele du shader HS2 AIT/Eye Translucency :
      1. Sclere (_MainTex * _Color)
      2. Iris (_Texture2 avec _texture2uv, teinte _Color2 modulee par R=fibres et G=lueur, masque B)
      3. Pupille (_Texture3 avec _texture3uv, teinte _Color3, masquee par Alpha * B) PAR-DESSUS l'iris
      4. Occlusion (_TextureSample0 / _OcclusionMap)
      5. Reflets (_Texture4 * _Color4 avec _Texture4UV / _Texture4Rotator) + Emission (_Emission / pupille lumineuse)
    """
    _set_bsdf_input(bsdf, "Metallic", 0.0)
    _set_bsdf_input(bsdf, "Roughness", 0.06)
    _set_bsdf_input(bsdf, "IOR", 1.38)
    _set_bsdf_input(bsdf, "Coat Weight", 0.9)
    _set_bsdf_input(bsdf, "Coat Roughness", 0.02)
    _set_bsdf_input(bsdf, "Sheen Weight", 0.0)

    c_sclera = _get_color(colors, ["_Color"], (0.92, 0.92, 0.92, 1.0))
    c_iris = _get_color(colors, ["_Color2"], (0.18, 0.35, 0.25, 1.0))
    c_pupil = _get_color(colors, ["_Color3"], (0.0, 0.0, 0.0, 1.0))
    c_high = _get_color(colors, ["_Color4"], (1.0, 0.95, 0.85, 0.6))
    eye_emission = max(0.0, _get_float(floats, ["_Emission"], 0.0))

    def _get_vec4(vec_dict, candidates, default):
        if vec_dict:
            for key in candidates:
                v = vec_dict.get(key)
                if v and len(v) >= 2:
                    sx = float(v[0]) if abs(float(v[0])) > 1e-4 else default[0]
                    sy = float(v[1]) if abs(float(v[1])) > 1e-4 else default[1]
                    ox = float(v[2]) if len(v) > 2 else default[2]
                    oy = float(v[3]) if len(v) > 3 else default[3]
                    return (sx, sy, ox, oy)
        return default

    def _centered_uv(base_uv, sx, sy, ox, oy, rot_rad, loc):
        """Transforme les UVs autour du centre (0.5, 0.5) comme AIT/Eye Translucency."""
        if (abs(sx - 1.0) < 1e-4 and abs(sy - 1.0) < 1e-4 and
                abs(ox) < 1e-4 and abs(oy) < 1e-4 and abs(rot_rad) < 1e-4):
            return base_uv
        sub = nodes.new("ShaderNodeVectorMath")
        sub.operation = "SUBTRACT"
        sub.location = (loc[0] - 420, loc[1])
        links.new(base_uv, sub.inputs[0])
        sub.inputs[1].default_value = (0.5, 0.5, 0.0)

        mp = nodes.new("ShaderNodeMapping")
        mp.vector_type = "POINT"
        mp.location = (loc[0] - 240, loc[1])
        mp.inputs["Location"].default_value = (ox, oy, 0.0)
        mp.inputs["Rotation"].default_value = (0.0, 0.0, rot_rad)
        mp.inputs["Scale"].default_value = (sx, sy, 1.0)
        links.new(sub.outputs[0], mp.inputs["Vector"])

        add = nodes.new("ShaderNodeVectorMath")
        add.operation = "ADD"
        add.location = (loc[0] - 40, loc[1])
        links.new(mp.outputs["Vector"], add.inputs[0])
        add.inputs[1].default_value = (0.5, 0.5, 0.0)
        return add.outputs[0]

    def _math(op, loc, a=None, b=None, c=None, clamp=False):
        n = nodes.new("ShaderNodeMath")
        n.operation = op
        n.location = loc
        n.use_clamp = clamp
        for i, val in enumerate((a, b, c)):
            if val is None:
                continue
            if isinstance(val, (int, float)):
                n.inputs[i].default_value = float(val)
            else:
                links.new(val, n.inputs[i])
        return n.outputs[0]

    def _mix_color(blend, loc, factor=1.0, a=None, b=None, clamp=False):
        n = nodes.new("ShaderNodeMix")
        n.data_type = "RGBA"
        n.blend_type = blend
        n.clamp_result = clamp
        n.location = loc
        if isinstance(factor, (int, float)):
            n.inputs[0].default_value = float(factor)
        else:
            links.new(factor, n.inputs[0])
        for idx, val in ((6, a), (7, b)):
            if val is None:
                continue
            if isinstance(val, (tuple, list)):
                n.inputs[idx].default_value = tuple(val)
            else:
                links.new(val, n.inputs[idx])
        return n.outputs[2]

    def _gray(value, loc):
        n = nodes.new("ShaderNodeCombineColor")
        n.location = loc
        for i in range(3):
            links.new(value, n.inputs[i])
        return n.outputs[0]

    # 1. Sclere (_MainTex * _Color)
    _, t_main = _find_tex(textures, ["_MainTex"])
    cur_col = None
    if t_main:
        img = _load_image(bundle_dir, t_main["file"], "sRGB", img_cache)
        if img:
            n_main = _add_tex_node(nodes, links, img, "_MainTex (Sclera)", (-960, 480), t_main.get("scale"), t_main.get("offset"), uv_out)
            cur_col = _mix_color("MULTIPLY", (-660, 480), 1.0, n_main.outputs["Color"], c_sclera)
    if cur_col is None:
        cur_col = c_sclera

    # Parametres UV HS2 (_texture2uv pour l'iris, _texture3uv pour la pupille)
    v2 = _get_vec4(vectors, ["_texture2uv", "_Texture2UV"], (1.0, 1.0, 0.0, 0.0))
    has_v3 = bool(vectors and ("_texture3uv" in vectors or "_Texture3UV" in vectors))
    # Fallback si ancien export sans _texture3uv : 1.15 * 2.75 ~= 3.16 (bonne taille pour fentes et pupilles rondes)
    v3 = _get_vec4(vectors, ["_texture3uv", "_Texture3UV"], (1.15, 1.15, 0.0, 0.0))
    # Dans AIT/Eye Translucency, _Texture3 est applique a l'echelle interne de l'iris (~2.75x).
    # Attention : _texture3uv.z vaut souvent 4.0 dans HS2 (constante interne du shader, PAS un offset X) !
    # Seuls _texture3uv.xy controlent l'echelle de la pupille ; sa position suit _texture2uv.zw.
    PUPIL_BASE_SCALE = 2.75
    uv_iris = _centered_uv(uv_out, v2[0], v2[1], v2[2], v2[3], 0.0, (-1200, 160))
    uv_pupil = _centered_uv(
        uv_out,
        v3[0] * PUPIL_BASE_SCALE,
        v3[1] * PUPIL_BASE_SCALE,
        v2[2],
        v2[3],
        0.0,
        (-1200, -180),
    )

    iris_mask_out = None
    iris_col_out = None
    emissive_acc = None

    # 2. Iris (_Texture2 : R = fibres/motif, G = lueur inferieure, B = masque circulaire de l'iris)
    _, t_iris = _find_tex(textures, ["_Texture2"])
    if t_iris:
        img = _load_image(bundle_dir, t_iris["file"], "Non-Color", img_cache)
        if img:
            n_iris = _add_tex_node(nodes, links, img, "_Texture2 (Iris masks)", (-960, 160), t_iris.get("scale"), t_iris.get("offset"), uv_iris, extension="CLIP")
            if uv_iris is not uv_out:
                links.new(uv_iris, n_iris.inputs["Vector"])
            sep = nodes.new("ShaderNodeSeparateColor")
            sep.location = (-680, 160)
            links.new(n_iris.outputs["Color"], sep.inputs["Color"])
            iris_mask_out = sep.outputs["Blue"]

            # Modulation fidele de _Color2 :
            #   Dans Unity/HS2, _Texture2 est echantillonnee en sRGB (gamma ~2.2) :
            #   - R^2.2 donne le contraste reel des fibres et de l'anneau limbique sombre ;
            #   - G^2.2 ajoute la lueur inferieure/centrale ;
            #   - B reste lineaire pour un masque propre, avec assombrissement limbique (B^2).
            r_pow = _math("POWER", (-480, 280), a=sep.outputs["Red"], b=2.2, clamp=True)
            g_pow = _math("POWER", (-480, 120), a=sep.outputs["Green"], b=2.2, clamp=True)
            b_limbal = _math("POWER", (-480, -20), a=iris_mask_out, b=2.0, clamp=True)
            limbal_fac = _math("MULTIPLY_ADD", (-300, -20), a=b_limbal, b=0.82, c=0.18, clamp=True)

            r_mod = _math("MULTIPLY_ADD", (-300, 260), a=r_pow, b=0.68, c=0.04)
            g_mod = _math("MULTIPLY", (-300, 120), a=g_pow, b=0.55)
            rg_sum = _math("ADD", (-140, 200), a=r_mod, b=g_mod)
            iris_shade = _math("MULTIPLY", (20, 180), a=rg_sum, b=limbal_fac)
            iris_col_out = _mix_color("MULTIPLY", (160, 240), 1.0, c_iris, _gray(iris_shade, (60, 60)))

            # Composite iris par-dessus la sclere via canal B
            cur_col = _mix_color("MIX", (340, 320), iris_mask_out, cur_col, iris_col_out)

            if eye_emission > 1e-4:
                em_iris = _mix_color("MULTIPLY", (160, 80), 1.0, iris_col_out, _gray(_math("MULTIPLY", (-40, 20), a=iris_mask_out, b=eye_emission), (40, 20)))
                emissive_acc = em_iris

    # 3. Pupille (_Texture3 * _Color3) PAR-DESSUS l'iris, masquee par _Texture3.Alpha * _Texture2.B
    _, t_pupil = _find_tex(textures, ["_Texture3"])
    if t_pupil:
        img = _load_image(bundle_dir, t_pupil["file"], "sRGB", img_cache)
        if img:
            n_pup = _add_tex_node(nodes, links, img, "_Texture3 (Pupil)", (-960, -180), t_pupil.get("scale"), t_pupil.get("offset"), uv_pupil, extension="CLIP")
            if uv_pupil is not uv_out:
                links.new(uv_pupil, n_pup.inputs["Vector"])

            pup_mask = n_pup.outputs["Alpha"]
            if iris_mask_out is not None:
                pup_mask = _math("MULTIPLY", (-260, -180), a=pup_mask, b=iris_mask_out, clamp=True)

            pup_col = _mix_color("MULTIPLY", (-60, -140), 1.0, n_pup.outputs["Color"], c_pupil)
            cur_col = _mix_color("MIX", (380, 280), pup_mask, cur_col, pup_col)

            # Si la pupille est claire/coloree (ex. fente jaune lumineuse de Vero), legere emission
            pup_lum = 0.2126 * c_pupil[0] + 0.7152 * c_pupil[1] + 0.0722 * c_pupil[2]
            if pup_lum > 0.08:
                em_pup_str = min(0.85, 0.55 * pup_lum + eye_emission)
                em_pup = _mix_color("MULTIPLY", (380, -120), 1.0, pup_col, _gray(_math("MULTIPLY", (180, -180), a=pup_mask, b=em_pup_str), (280, -180)))
                emissive_acc = _mix_color("ADD", (560, -80), 1.0, emissive_acc, em_pup) if emissive_acc is not None else em_pup

    # 4. Occlusion de l'oeil (_TextureSample0 / _OcclusionMap)
    _, t_ao = _find_tex(textures, ["_TextureSample0", "_OcclusionMap"])
    if t_ao:
        img = _load_image(bundle_dir, t_ao["file"], "Non-Color", img_cache)
        if img:
            n_ao = _add_tex_node(nodes, links, img, "Eye AO", (-540, 720), t_ao.get("scale"), t_ao.get("offset"), uv_out)
            occ_str = _get_float(floats, ["_OcclusionStrength"], 0.65)
            cur_col = _mix_color("MULTIPLY", (600, 320), max(0.0, min(0.85, occ_str * 0.6)), cur_col, n_ao.outputs["Color"])

    # 5. Reflets (_Texture4 * _Color4) avec _Texture4UV / _Texture4Rotator
    _, t_hi = _find_tex(textures, ["_Texture4"])
    if t_hi:
        img = _load_image(bundle_dir, t_hi["file"], "sRGB", img_cache)
        if img:
            v4 = _get_vec4(vectors, ["_Texture4UV", "_texture4uv"], (1.0, 1.0, 0.0, 0.0))
            rot4 = _get_float(floats, ["_Texture4Rotator"], 0.0)
            uv_hi = _centered_uv(uv_out, v4[0], v4[1], v4[2], v4[3], rot4, (-1200, -560))
            n_hi = _add_tex_node(nodes, links, img, "_Texture4 (Highlight)", (-960, -560), t_hi.get("scale"), t_hi.get("offset"), uv_hi, extension="CLIP")
            if uv_hi is not uv_out:
                links.new(uv_hi, n_hi.inputs["Vector"])
            mul_hi = _mix_color("MULTIPLY", (-440, -560), 1.0, n_hi.outputs["Color"], c_high)
            hi_fac = max(0.25, min(1.0, c_high[3] * 1.25))
            cur_col = _mix_color("ADD", (820, 260), hi_fac, cur_col, mul_hi, clamp=True)
            em_hi = _mix_color("MULTIPLY", (560, -340), 1.0, mul_hi, (0.55, 0.55, 0.55, 1.0))
            emissive_acc = _mix_color("ADD", (760, -200), 1.0, emissive_acc, em_hi) if emissive_acc is not None else em_hi

    if cur_col is not None:
        links.new(cur_col, bsdf.inputs["Base Color"])
    else:
        _set_bsdf_input(bsdf, "Base Color", c_iris)

    if emissive_acc is not None:
        links.new(emissive_acc, bsdf.inputs["Emission Color"])
        _set_bsdf_input(bsdf, "Emission Strength", 1.0)

    # Normal map
    _, t_bump = _find_tex(textures, ["_BumpMap"])
    if t_bump:
        img = _load_image(bundle_dir, t_bump["file"], "Non-Color", img_cache)
        if img:
            n_b = _add_tex_node(nodes, links, img, "_BumpMap", (-440, -920), t_bump.get("scale"), t_bump.get("offset"), uv_out)
            nm = nodes.new("ShaderNodeNormalMap")
            nm.inputs["Strength"].default_value = 0.25
            nm.location = (120, -920)
            links.new(n_b.outputs["Color"], nm.inputs["Color"])
            links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])

    mat.use_backface_culling = False


def build_hs2_material(mat_rec, bundle_dir, img_cache, skin_sss_weight=0.45, skin_warmth=0.35):
    name = mat_rec.get("name", "HS2_Material")
    shader = (mat_rec.get("shader") or "").lower()
    cat = (mat_rec.get("category_hint") or "other").lower()
    r_queue = int(mat_rec.get("render_queue", 2000))
    r_type = (mat_rec.get("render_type") or "").lower()
    keywords = set(k.upper() for k in (mat_rec.get("keywords") or []))
    textures = mat_rec.get("textures") or {}
    colors = mat_rec.get("colors") or {}
    floats = mat_rec.get("floats") or {}
    vectors = mat_rec.get("vectors") or {}

    mat = bpy.data.materials.new(name=name)
    mat.use_nodes = True
    nt = mat.node_tree
    nodes = nt.nodes
    links = nt.links
    nodes.clear()

    mat["hs2_shader"] = mat_rec.get("shader", "")
    mat["hs2_category"] = cat
    mat["hs2_render_queue"] = r_queue

    out_node = nodes.new("ShaderNodeOutputMaterial")
    out_node.location = (820, 0)

    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (460, 0)
    links.new(bsdf.outputs["BSDF"], out_node.inputs["Surface"])

    tc = nodes.new("ShaderNodeTexCoord")
    tc.location = (-1200, -100)
    uv_out = tc.outputs["UV"]

    # Classify material type
    is_ait = "ait/" in shader
    is_hair_packed = ("hair_07" in shader) or ("hair_08" in shader) or ("create_hair" in shader)
    is_skin = (cat in ("body", "face") or "skin" in shader) and cat not in ("eye", "eyelash", "eyebrow", "face_overlay", "teeth_tongue")
    is_hair = (cat == "hair" or "hair" in shader)
    is_eye = (cat == "eye" or "eye" in shader) and "eyelash" not in name.lower() and "eyebrow" not in name.lower() and "eyeshadow" not in shader and "eyekage" not in name.lower() and "namida" not in shader
    is_lash_brow = (cat in ("eyelash", "eyebrow") or "eyelash" in shader or "eyebrow" in shader or "matsuge" in name.lower() or "mayuge" in name.lower())
    is_namida = ("namida" in shader) or ("namida" in name.lower()) or ("tear" in name.lower())
    is_eyeshadow = ("eyeshadow" in shader) or ("eyekage" in name.lower())
    is_overlay = (cat == "face_overlay") or is_namida or is_eyeshadow
    is_teeth_tongue = (cat == "teeth_tongue")

    # Dedicated AIT Eye handler
    if is_eye and ("_Texture2" in textures or "ait/eye" in shader):
        _build_ait_eye_material(mat, nodes, links, bsdf, uv_out, textures, colors, floats, vectors, bundle_dir, img_cache)
        return mat

    # Dedicated Tears (namida) handler: Green channel is tear mask!
    if is_namida:
        _set_render_method(mat, "BLENDED")
        mat.use_backface_culling = False
        _set_bsdf_input(bsdf, "Base Color", (0.95, 0.98, 1.0, 1.0))
        _set_bsdf_input(bsdf, "Roughness", 0.04)
        _set_bsdf_input(bsdf, "IOR", 1.33)
        _set_bsdf_input(bsdf, "Coat Weight", 1.0)
        _set_bsdf_input(bsdf, "Sheen Weight", 0.0)
        c1 = _get_color(colors, ["_Color"], (1.0, 1.0, 1.0, 0.2))
        _, t_main = _find_tex(textures, ["_MainTex"])
        if t_main:
            img = _load_image(bundle_dir, t_main["file"], "Non-Color", img_cache)
            if img:
                n_m = _add_tex_node(nodes, links, img, "_MainTex (Tears)", (-500, 100), t_main.get("scale"), t_main.get("offset"), uv_out)
                sep = nodes.new("ShaderNodeSeparateColor")
                sep.location = (-200, 100)
                links.new(n_m.outputs["Color"], sep.inputs["Color"])
                mul_a = nodes.new("ShaderNodeMath")
                mul_a.operation = "MULTIPLY"
                mul_a.use_clamp = True
                mul_a.location = (60, 100)
                mul_a.inputs[1].default_value = max(0.0, min(1.0, c1[3]))
                links.new(sep.outputs["Green"], mul_a.inputs[0])
                links.new(mul_a.outputs["Value"], bsdf.inputs["Alpha"])
        else:
            _set_bsdf_input(bsdf, "Alpha", 0.0)
        return mat

    # Core texture lookup
    main_key, main_tb = _find_tex(textures, ["_MainTex", "_BaseMap"])
    detail_main_key, detail_main_tb = _find_tex(textures, ["_DetailMainTex"])
    tex3_key, tex3_tb = _find_tex(textures, ["_Texture3"])
    mask_key, mask_tb = _find_tex(textures, ["_ColorMask"])
    alpha_key, alpha_tb = _find_tex(textures, ["_AlphaMask"])
    bump1_key, bump1_tb = _find_tex(textures, ["_BumpMap", "_NormalMap"])
    bump2_key, bump2_tb = _find_tex(textures, ["_BumpMap2", "_DetailNormalMap", "_NormalMapDetail"])
    detail_mask_key, detail_mask_tb = _find_tex(textures, ["_DetailMask"])
    gloss_key, gloss_tb = _find_tex(textures, ["_MetallicGlossMap", "_DetailGlossMap", "_GlossMap", "_SpecGlossMap", "_HairGlossMap", "_RoughnessMap"])
    occ_key, occ_tb = _find_tex(textures, ["_OcclusionMap", "_Occlusion"])
    emis_key, emis_tb = _find_tex(textures, ["_EmissionMap"])

    # In hair_07/08, _MainTex is Non-Color channel-packed (R=base, G=strand specular, B=depth, A=alpha)
    main_cs = "Non-Color" if (is_hair and is_hair_packed) else "sRGB"
    main_img = _load_image(bundle_dir, main_tb["file"], main_cs, img_cache) if main_tb else None
    main_is_rt = bool(main_tb.get("is_rt")) if main_tb else False
    main_node = None
    if main_img:
        main_node = _add_tex_node(nodes, links, main_img, main_key, (-720, 340), main_tb.get("scale"), main_tb.get("offset"), uv_out)

    # ------------------------------------------------------------------
    # 1. BASE COLOR CONSTRUCTION
    # ------------------------------------------------------------------
    base_color_socket = None
    c1 = _get_color(colors, ["_Color", "_BaseColor", "_Color1", "_SkinColor"], (1.0, 1.0, 1.0, 1.0))

    if is_hair:
        ng = _ensure_hs2_hair_node_group()
        hgrp = nodes.new("ShaderNodeGroup")
        hgrp.node_tree = ng
        hgrp.location = (60, 260)

        h_base = _get_color(colors, ["_Color", "_HairColor", "_BaseColor"], (0.65, 0.55, 0.48, 1.0))
        h_top = _get_color(colors, ["_TopColor", "_RootColor", "_Color2"], h_base)
        h_under = _get_color(colors, ["_UnderColor", "_TipColor", "_Color3"], h_base)

        # In HS2 Shader Forge/hair_07 & hair_08, _Metallic attenuates diffuse albedo: diffuse = color * (1 - _Metallic).
        # Blonde hair has _Metallic=0 (unchanged), while black/espresso anime hair uses _Color~0.35..0.45 + _Metallic~0.7..0.85!
        hair_metal = max(0.0, min(1.0, _get_float(floats, ["_Metallic"], 0.0)))
        hair_atten = (1.0 - 0.82 * hair_metal) if is_hair_packed else 1.0

        def _attenuate_hair(col):
            return (col[0] * hair_atten, col[1] * hair_atten, col[2] * hair_atten, col[3])

        hgrp.inputs["Base Color"].default_value = _attenuate_hair(h_base)
        hgrp.inputs["Top Color"].default_value = _attenuate_hair(h_top)
        hgrp.inputs["Under Color"].default_value = _attenuate_hair(h_under)

        if main_node:
            if is_hair_packed:
                # hair_07/08: use ONLY Green channel as subtle strand detail (NOT raw red/yellow RGB!)
                sep_h = nodes.new("ShaderNodeSeparateColor")
                sep_h.location = (-360, 340)
                links.new(main_node.outputs["Color"], sep_h.inputs["Color"])
                links.new(sep_h.outputs["Green"], hgrp.inputs["Strand Detail"])
            else:
                # Standard RGB hair texture
                mul_rgb = nodes.new("ShaderNodeMix")
                mul_rgb.data_type = "RGBA"
                mul_rgb.blend_type = "MULTIPLY"
                mul_rgb.inputs["Factor"].default_value = 1.0
                mul_rgb.location = (270, 260)
                links.new(main_node.outputs["Color"], mul_rgb.inputs["A"])
                links.new(hgrp.outputs["Final Color"], mul_rgb.inputs["B"])
                base_color_socket = mul_rgb.outputs["Result"]

        if mask_tb and not main_is_rt:
            m_img = _load_image(bundle_dir, mask_tb["file"], "Non-Color", img_cache)
            if m_img:
                m_node = _add_tex_node(nodes, links, m_img, mask_key, (-720, 20), mask_tb.get("scale"), mask_tb.get("offset"), uv_out)
                links.new(m_node.outputs["Color"], hgrp.inputs["ColorMask"])
                hgrp.inputs["Use ColorMask"].default_value = 1.0

        if occ_tb and not occ_tb.get("is_rt"):
            o_img = _load_image(bundle_dir, occ_tb["file"], "Non-Color", img_cache)
            if o_img:
                o_node = _add_tex_node(nodes, links, o_img, occ_key, (-720, 620), occ_tb.get("scale"), occ_tb.get("offset"), uv_out)
                sep_o = nodes.new("ShaderNodeSeparateColor")
                sep_o.location = (-360, 620)
                links.new(o_node.outputs["Color"], sep_o.inputs["Color"])
                links.new(sep_o.outputs["Green"], hgrp.inputs["Occlusion"])

        if base_color_socket is None:
            base_color_socket = hgrp.outputs["Final Color"]

    elif is_skin:
        if main_node:
            if (not main_is_rt) and (abs(c1[0] - 1.0) > 0.02 or abs(c1[1] - 1.0) > 0.02 or abs(c1[2] - 1.0) > 0.02):
                mul = nodes.new("ShaderNodeMix")
                mul.data_type = "RGBA"
                mul.blend_type = "MULTIPLY"
                mul.inputs["Factor"].default_value = 1.0
                mul.inputs["B"].default_value = c1
                mul.location = (-220, 300)
                links.new(main_node.outputs["Color"], mul.inputs["A"])
                base_color_socket = mul.outputs["Result"]
            else:
                base_color_socket = main_node.outputs["Color"]
        else:
            _set_bsdf_input(bsdf, "Base Color", c1)

        # Natural living skin warmth & rosy blood-tone ("白里透红"):
        # HS2 AIT skin _MainTex is very pale/desaturated because the game relies on Translucency LUTs.
        if base_color_socket is not None and skin_warmth > 0.001:
            hsv = nodes.new("ShaderNodeHueSaturation")
            hsv.label = "Skin Blood Tone"
            hsv.location = (-160, 260)
            hsv.inputs["Hue"].default_value = 0.495
            hsv.inputs["Saturation"].default_value = 1.0 + 0.55 * skin_warmth
            hsv.inputs["Value"].default_value = max(0.75, 1.0 - 0.16 * skin_warmth)
            links.new(base_color_socket, hsv.inputs["Color"])

            warm_mul = nodes.new("ShaderNodeMix")
            warm_mul.label = "Skin Rosy Glaze"
            warm_mul.data_type = "RGBA"
            warm_mul.blend_type = "MULTIPLY"
            warm_mul.inputs["Factor"].default_value = max(0.0, min(1.0, skin_warmth))
            # Soft warm rosy peach glaze (linear space) -> gives pale porcelain skin natural lifelike warmth
            warm_mul.inputs["B"].default_value = (1.0, 0.72, 0.62, 1.0)
            warm_mul.location = (20, 260)
            links.new(hsv.outputs["Color"], warm_mul.inputs["A"])
            base_color_socket = warm_mul.outputs["Result"]

        # HS2 AIT/Skin True Face composites eyebrows via _Texture3 on UVMap_2 tinted by _Color3!
        if cat == "face" and tex3_tb and base_color_socket is not None:
            eb_img = _load_image(bundle_dir, tex3_tb["file"], "Non-Color", img_cache)
            if eb_img:
                uv2_node = nodes.new("ShaderNodeUVMap")
                uv2_node.uv_map = "UVMap_2"
                uv2_node.location = (-1360, 620)
                eb_uv_out = uv2_node.outputs["UV"]

                # Apply HS2 _Texture3UV (offsetX, offsetY, scaleX, scaleY) & _Texture3Rotator (tilt)
                eb_v = vectors.get("_Texture3UV") or vectors.get("_texture3uv")
                eb_rot = _get_float(floats, ["_Texture3Rotator"], 0.0)
                if eb_v and len(eb_v) >= 4:
                    eb_ox, eb_oy = float(eb_v[0]), float(eb_v[1])
                    eb_sx = float(eb_v[2]) if abs(float(eb_v[2])) > 1e-4 else 1.0
                    eb_sy = float(eb_v[3]) if abs(float(eb_v[3])) > 1e-4 else 1.0
                else:
                    eb_ox, eb_oy, eb_sx, eb_sy = 0.0, 0.0, 1.0, 1.0

                if (abs(eb_sx - 1.0) > 1e-4 or abs(eb_sy - 1.0) > 1e-4 or
                        abs(eb_ox) > 1e-4 or abs(eb_oy) > 1e-4 or abs(eb_rot) > 1e-4):
                    eb_sub = nodes.new("ShaderNodeVectorMath")
                    eb_sub.operation = "SUBTRACT"
                    eb_sub.location = (-1180, 620)
                    links.new(eb_uv_out, eb_sub.inputs[0])
                    eb_sub.inputs[1].default_value = (0.5, 0.45, 0.0)

                    eb_mp = nodes.new("ShaderNodeMapping")
                    eb_mp.vector_type = "POINT"
                    eb_mp.location = (-1020, 620)
                    eb_mp.inputs["Location"].default_value = (eb_ox * eb_sx, eb_oy * eb_sy, 0.0)
                    eb_mp.inputs["Rotation"].default_value = (0.0, 0.0, eb_rot)
                    eb_mp.inputs["Scale"].default_value = (eb_sx, eb_sy, 1.0)
                    links.new(eb_sub.outputs[0], eb_mp.inputs["Vector"])

                    eb_add = nodes.new("ShaderNodeVectorMath")
                    eb_add.operation = "ADD"
                    eb_add.location = (-860, 620)
                    links.new(eb_mp.outputs["Vector"], eb_add.inputs[0])
                    eb_add.inputs[1].default_value = (0.5, 0.45, 0.0)
                    eb_uv_out = eb_add.outputs[0]

                eb_node = _add_tex_node(nodes, links, eb_img, "_Texture3 (Eyebrows)", (-720, 620), tex3_tb.get("scale"), tex3_tb.get("offset"), eb_uv_out, extension="CLIP")
                if not eb_node.inputs["Vector"].is_linked:
                    links.new(eb_uv_out, eb_node.inputs["Vector"])

                eb_col = _get_color(colors, ["_Color3", "_EyebrowColor"], (0.08, 0.05, 0.04, 0.95))
                eb_sep = nodes.new("ShaderNodeSeparateColor")
                eb_sep.mode = "RGB"
                eb_sep.location = (-540, 620)
                links.new(eb_node.outputs["Color"], eb_sep.inputs["Color"])

                # Use linear Blue channel mask directly (no POWER 2.2) so delicate wispy eyebrow
                # strands keep their HS2 opacity instead of vanishing on light-colored brows.
                eb_fac = nodes.new("ShaderNodeMath")
                eb_fac.label = "HS2_Eyebrow_Factor"
                eb_fac.operation = "MULTIPLY"
                eb_fac.use_clamp = True
                eb_fac.inputs[1].default_value = max(0.0, min(1.0, eb_col[3]))
                eb_fac.location = (-240, 620)
                links.new(eb_sep.outputs["Blue"], eb_fac.inputs[0])

                eb_mix = nodes.new("ShaderNodeMix")
                eb_mix.label = "HS2_Eyebrow_Mix"
                eb_mix.data_type = "RGBA"
                eb_mix.location = (180, 420)
                eb_mix.inputs["B"].default_value = (eb_col[0], eb_col[1], eb_col[2], 1.0)
                links.new(eb_fac.outputs["Value"], eb_mix.inputs["Factor"])
                links.new(base_color_socket, eb_mix.inputs["A"])
                base_color_socket = eb_mix.outputs["Result"]

    elif is_eyeshadow or is_lash_brow:
        _set_bsdf_input(bsdf, "Base Color", c1)

    else:
        # Clothes, Accessories, Teeth
        if mask_tb and not main_is_rt:
            m_img = _load_image(bundle_dir, mask_tb["file"], "Non-Color", img_cache)
            if m_img:
                m_node = _add_tex_node(nodes, links, m_img, mask_key, (-720, 20), mask_tb.get("scale"), mask_tb.get("offset"), uv_out)
                sep = nodes.new("ShaderNodeSeparateColor")
                sep.location = (-440, 20)
                links.new(m_node.outputs["Color"], sep.inputs["Color"])

                # Universal Illusion HS2 _ColorMask convention:
                # Black (0,0,0) = _Color, Red = _Color2, Green = _Color3, Blue = _Color4
                c_base = _get_color(colors, ["_Color", "_BaseColor"], (1.0, 1.0, 1.0, 1.0))
                c_r = _get_color(colors, ["_Color2", "_Color2_2"], c_base)
                c_g = _get_color(colors, ["_Color3", "_Color3_2"], c_base)
                c_b = _get_color(colors, ["_Color4", "_Color4_2"], c_base)

                mix1 = nodes.new("ShaderNodeMix")
                mix1.data_type = "RGBA"
                mix1.location = (-220, 120)
                mix1.inputs["A"].default_value = c_base
                mix1.inputs["B"].default_value = c_r
                links.new(sep.outputs["Red"], mix1.inputs["Factor"])

                mix2 = nodes.new("ShaderNodeMix")
                mix2.data_type = "RGBA"
                mix2.location = (-50, 120)
                mix2.inputs["B"].default_value = c_g
                links.new(sep.outputs["Green"], mix2.inputs["Factor"])
                links.new(mix1.outputs["Result"], mix2.inputs["A"])

                mix3 = nodes.new("ShaderNodeMix")
                mix3.data_type = "RGBA"
                mix3.location = (120, 120)
                mix3.inputs["B"].default_value = c_b
                links.new(sep.outputs["Blue"], mix3.inputs["Factor"])
                links.new(mix2.outputs["Result"], mix3.inputs["A"])

                if main_node:
                    mul = nodes.new("ShaderNodeMix")
                    mul.data_type = "RGBA"
                    mul.blend_type = "MULTIPLY"
                    mul.inputs["Factor"].default_value = 1.0
                    mul.location = (270, 260)
                    links.new(main_node.outputs["Color"], mul.inputs["A"])
                    links.new(mix3.outputs["Result"], mul.inputs["B"])
                    base_color_socket = mul.outputs["Result"]
                else:
                    base_color_socket = mix3.outputs["Result"]
        elif main_node:
            if (not main_is_rt) and (abs(c1[0] - 1.0) > 0.01 or abs(c1[1] - 1.0) > 0.01 or abs(c1[2] - 1.0) > 0.01):
                mul = nodes.new("ShaderNodeMix")
                mul.data_type = "RGBA"
                mul.blend_type = "MULTIPLY"
                mul.inputs["Factor"].default_value = 1.0
                mul.inputs["B"].default_value = c1
                mul.location = (-160, 280)
                links.new(main_node.outputs["Color"], mul.inputs["A"])
                base_color_socket = mul.outputs["Result"]
            else:
                base_color_socket = main_node.outputs["Color"]
        else:
            _set_bsdf_input(bsdf, "Base Color", c1)

    # Multiply Ambient Occlusion (ONLY GREEN CHANNEL for HS2 AIT channel-packed _OcclusionMap!)
    if base_color_socket is not None and occ_tb and (not is_hair) and (not occ_tb.get("is_rt")):
        occ_img = _load_image(bundle_dir, occ_tb["file"], "Non-Color", img_cache)
        if occ_img:
            occ_node = _add_tex_node(nodes, links, occ_img, occ_key, (-360, 560), occ_tb.get("scale"), occ_tb.get("offset"), uv_out)
            occ_str = _get_float(floats, ["_OcclusionStrength"], 0.65)
            sep_ao = nodes.new("ShaderNodeSeparateColor")
            sep_ao.location = (-80, 560)
            links.new(occ_node.outputs["Color"], sep_ao.inputs["Color"])

            ao_mix = nodes.new("ShaderNodeMix")
            ao_mix.data_type = "RGBA"
            ao_mix.blend_type = "MULTIPLY"
            ao_mix.inputs["Factor"].default_value = max(0.0, min(0.75, occ_str * (0.38 if is_skin else 0.55)))
            ao_mix.location = (220, 340)
            links.new(base_color_socket, ao_mix.inputs["A"])
            # Feed grayscale Green channel into B so B=0 in AIT _OcclusionMap NEVER turns face brown/green!
            links.new(sep_ao.outputs["Green"], ao_mix.inputs["B"])
            base_color_socket = ao_mix.outputs["Result"]

    if base_color_socket is not None:
        links.new(base_color_socket, bsdf.inputs["Base Color"])

    # ------------------------------------------------------------------
    # 2. METALLIC, ROUGHNESS, SPECULAR, COAT & SUBSURFACE
    # ------------------------------------------------------------------
    _set_bsdf_input(bsdf, "Sheen Weight", 0.0)

    m1 = max(0.0, _get_float(floats, ["_Metallic", "_Metallic1"], 0.0))
    m2 = max(0.0, _get_float(floats, ["_Metallic2"], 0.0))
    m3 = max(0.0, _get_float(floats, ["_Metallic3"], 0.0))
    m4 = max(0.0, _get_float(floats, ["_Metallic4"], 0.0))
    gloss_val = max(0.0, min(1.0, _get_float(floats, ["_Glossiness", "_Smoothness", "_Glossiness1", "_SkinGloss", "_HairGloss"], 0.45)))
    wetness = max(0.0, _get_float(floats, ["_Wetness"], 0.0))
    has_ait_detail_pbr = False

    if is_skin:
        _set_bsdf_input(bsdf, "Metallic", 0.0)
        _set_bsdf_input(bsdf, "Specular IOR Level", 0.36)
        _set_bsdf_input(bsdf, "Subsurface Weight", skin_sss_weight)
        _set_bsdf_input(bsdf, "Subsurface Scale", 0.016)
        # Hemoglobin-rich rosy dermal scatter radius (red scatters deepest -> warm living ears, nose, cheeks!)
        _set_bsdf_input(bsdf, "Subsurface Radius", (1.0, 0.24, 0.13))

        # HS2 skin roughness: natural soft porcelain/realistic sheen (0.36 ~ 0.58)
        if gloss_tb and not gloss_tb.get("is_rt"):
            g_img = _load_image(bundle_dir, gloss_tb["file"], "Non-Color", img_cache)
            if g_img:
                g_node = _add_tex_node(nodes, links, g_img, gloss_key, (-720, -240), gloss_tb.get("scale"), gloss_tb.get("offset"), uv_out)
                sep_g = nodes.new("ShaderNodeSeparateColor")
                sep_g.location = (-420, -240)
                links.new(g_node.outputs["Color"], sep_g.inputs["Color"])
                mr = nodes.new("ShaderNodeMapRange")
                mr.clamp = True
                mr.location = (-160, -240)
                mr.inputs["To Min"].default_value = max(0.28, 0.60 - wetness * 0.20)
                mr.inputs["To Max"].default_value = max(0.22, 0.38 - wetness * 0.14)
                links.new(sep_g.outputs["Red"], mr.inputs["Value"])
                links.new(mr.outputs["Result"], bsdf.inputs["Roughness"])
        else:
            _set_bsdf_input(bsdf, "Roughness", max(0.30, min(0.62, 0.54 - gloss_val * 0.18 - wetness * 0.15)))

        if wetness > 0.05:
            _set_bsdf_input(bsdf, "Coat Weight", min(0.85, wetness * 0.75))
            _set_bsdf_input(bsdf, "Coat Roughness", max(0.05, 0.22 - wetness * 0.12))

    elif is_hair:
        _set_bsdf_input(bsdf, "Metallic", 0.0)
        _set_bsdf_input(bsdf, "Specular IOR Level", 0.24)
        _set_bsdf_input(bsdf, "Anisotropic", 0.50)
        _set_bsdf_input(bsdf, "Roughness", 0.46)
        _set_bsdf_input(bsdf, "Coat Weight", 0.0)
        spec_col = _get_color(colors, ["_SpecularColor", "_SpecColor", "_SpecularColor1"], (1.0, 1.0, 1.0, 1.0))
        _set_bsdf_input(bsdf, "Specular Tint", spec_col)

    elif is_lash_brow:
        _set_bsdf_input(bsdf, "Metallic", 0.0)
        _set_bsdf_input(bsdf, "Roughness", 0.68)
        _set_bsdf_input(bsdf, "Specular IOR Level", 0.15)

    elif is_eyeshadow:
        _set_bsdf_input(bsdf, "Metallic", 0.0)
        _set_bsdf_input(bsdf, "Roughness", 0.90)
        _set_bsdf_input(bsdf, "Specular IOR Level", 0.0)

    elif is_teeth_tongue:
        _set_bsdf_input(bsdf, "Metallic", 0.0)
        _set_bsdf_input(bsdf, "Roughness", 0.24)
        _set_bsdf_input(bsdf, "Coat Weight", 0.45)
        _set_bsdf_input(bsdf, "Coat Roughness", 0.08)
        _set_bsdf_input(bsdf, "Subsurface Weight", 0.12)
        _set_bsdf_input(bsdf, "Subsurface Scale", 0.006)

    else:
        # Clothing & Accessories (AIT / Alloy / Standard / ASE)
        # HS2 AIT/Clothes True & AIT/Clothes Alpha True bake per-pixel Smoothness (R) & Metallic (B) into _DetailMainTex RT!
        has_ait_detail_pbr = is_ait and ("true" in shader) and (detail_main_tb is not None) and bool(detail_main_tb.get("is_rt"))

        if has_ait_detail_pbr:
            dm_img = _load_image(bundle_dir, detail_main_tb["file"], "Non-Color", img_cache)
            if dm_img:
                dm_node = _add_tex_node(nodes, links, dm_img, "_DetailMainTex (AIT PBR)", (-720, -280), detail_main_tb.get("scale"), detail_main_tb.get("offset"), uv_out)
                sep_dm = nodes.new("ShaderNodeSeparateColor")
                sep_dm.location = (-440, -280)
                links.new(dm_node.outputs["Color"], sep_dm.inputs["Color"])

                # Blue channel = Per-pixel Metallic (gold pauldrons, waist armor, trim vs matte silk!)
                mr_m = nodes.new("ShaderNodeMapRange")
                mr_m.clamp = True
                mr_m.location = (-120, -180)
                mr_m.inputs["From Min"].default_value = 0.0
                mr_m.inputs["From Max"].default_value = 0.78
                mr_m.inputs["To Min"].default_value = 0.0
                mr_m.inputs["To Max"].default_value = 0.96
                links.new(sep_dm.outputs["Blue"], mr_m.inputs["Value"])
                links.new(mr_m.outputs["Result"], bsdf.inputs["Metallic"])

                # Red channel = Per-pixel Smoothness -> Roughness (power 1.5 keeps silk plush matte ~0.72 while gold gleams ~0.18!)
                pow_r = nodes.new("ShaderNodeMath")
                pow_r.operation = "POWER"
                pow_r.use_clamp = True
                pow_r.location = (-280, -380)
                pow_r.inputs[1].default_value = 1.5
                links.new(sep_dm.outputs["Red"], pow_r.inputs[0])

                mr_r = nodes.new("ShaderNodeMapRange")
                mr_r.clamp = True
                mr_r.location = (-100, -380)
                mr_r.inputs["From Min"].default_value = 0.0
                mr_r.inputs["From Max"].default_value = 1.0
                mr_r.inputs["To Min"].default_value = 0.90
                mr_r.inputs["To Max"].default_value = 0.16
                links.new(pow_r.outputs["Value"], mr_r.inputs["Value"])
                links.new(mr_r.outputs["Result"], bsdf.inputs["Roughness"])

                # Subtle velvet/silk sheen on fabric
                _set_bsdf_input(bsdf, "Sheen Weight", 0.18)
                _set_bsdf_input(bsdf, "Sheen Roughness", 0.60)
        else:
            # Never turn matte fabric into chrome: respect per-channel _Metallic/_Metallic2/3/4!
            # Universal HS2 _ColorMask: Black=m1, R=m2, G=m3, B=m4
            m1_c, m2_c, m3_c, m4_c = min(1.0, m1), min(1.0, m2), min(1.0, m3), min(1.0, m4)
            max_m = max(m1_c, m2_c, m3_c, m4_c)
            if mask_tb and max_m > 0.05 and (abs(m1_c - m2_c) > 0.05 or abs(m1_c - m3_c) > 0.05 or abs(m1_c - m4_c) > 0.05):
                m_img = _load_image(bundle_dir, mask_tb["file"], "Non-Color", img_cache)
                if m_img:
                    m_node = _add_tex_node(nodes, links, m_img, "MetallicMask", (-720, -180), mask_tb.get("scale"), mask_tb.get("offset"), uv_out)
                    sep_mm = nodes.new("ShaderNodeSeparateColor")
                    sep_mm.location = (-440, -180)
                    links.new(m_node.outputs["Color"], sep_mm.inputs["Color"])

                    mm1 = nodes.new("ShaderNodeMix"); mm1.data_type = "FLOAT"; mm1.location = (-220, -140)
                    mm1.inputs["A"].default_value = m1_c; mm1.inputs["B"].default_value = m2_c
                    links.new(sep_mm.outputs["Red"], mm1.inputs["Factor"])

                    mm2 = nodes.new("ShaderNodeMix"); mm2.data_type = "FLOAT"; mm2.location = (-40, -160)
                    mm2.inputs["B"].default_value = m3_c
                    links.new(sep_mm.outputs["Green"], mm2.inputs["Factor"])
                    links.new(mm1.outputs["Result"], mm2.inputs["A"])

                    mm3 = nodes.new("ShaderNodeMix"); mm3.data_type = "FLOAT"; mm3.location = (140, -180)
                    mm3.inputs["B"].default_value = m4_c
                    links.new(sep_mm.outputs["Blue"], mm3.inputs["Factor"])
                    links.new(mm2.outputs["Result"], mm3.inputs["A"])
                    links.new(mm3.outputs["Result"], bsdf.inputs["Metallic"])
            else:
                _set_bsdf_input(bsdf, "Metallic", m1_c)

            if gloss_tb and not gloss_tb.get("is_rt"):
                g_img = _load_image(bundle_dir, gloss_tb["file"], "Non-Color", img_cache)
                if g_img:
                    g_node = _add_tex_node(nodes, links, g_img, gloss_key, (-720, -440), gloss_tb.get("scale"), gloss_tb.get("offset"), uv_out)
                    if gloss_key == "_RoughnessMap":
                        links.new(g_node.outputs["Color"], bsdf.inputs["Roughness"])
                    else:
                        mr_r = nodes.new("ShaderNodeMapRange")
                        mr_r.clamp = True
                        mr_r.location = (80, -440)
                        mr_r.inputs["To Min"].default_value = 0.88
                        mr_r.inputs["To Max"].default_value = 0.20 if max_m > 0.3 else 0.50
                        src_g = g_node.outputs["Alpha"] if gloss_key in ("_MetallicGlossMap", "_SpecGlossMap") else g_node.outputs["Color"]
                        links.new(src_g, mr_r.inputs["Value"])
                        links.new(mr_r.outputs["Result"], bsdf.inputs["Roughness"])
            else:
                _set_bsdf_input(bsdf, "Roughness", max(0.32, min(0.90, 0.82 - gloss_val * 0.45)))

    # ------------------------------------------------------------------
    # 3. NORMAL MAPS (PRIMARY + DETAIL NORMAL BLENDING)
    # ------------------------------------------------------------------
    norm_out = None
    if bump1_tb and not bump1_tb.get("is_rt"):
        n1_img = _load_image(bundle_dir, bump1_tb["file"], "Non-Color", img_cache)
        if n1_img:
            n1_tex = _add_tex_node(nodes, links, n1_img, bump1_key, (-720, -720), bump1_tb.get("scale"), bump1_tb.get("offset"), uv_out)
            default_n1 = 0.50 if is_skin else (0.28 if is_hair else 0.45)
            n1_str = _get_float(floats, ["_BumpScale", "_NormalStrength"], default_n1)
            # Keep fabric/hair bump refined and never harshly over-embossed
            if is_hair:
                n1_str = min(n1_str, 0.32)
            elif is_skin:
                n1_str = min(n1_str, 0.55)
            elif not has_ait_detail_pbr:
                n1_str = min(n1_str, 0.65)
            else:
                n1_str = min(n1_str, 0.48)
            n1_map = nodes.new("ShaderNodeNormalMap")
            n1_map.location = (-200, -720)
            n1_map.inputs["Strength"].default_value = max(0.0, n1_str)
            links.new(n1_tex.outputs["Color"], n1_map.inputs["Color"])
            norm_out = n1_map.outputs["Normal"]

    if bump2_tb and not bump2_tb.get("is_rt"):
        n2_img = _load_image(bundle_dir, bump2_tb["file"], "Non-Color", img_cache)
        if n2_img:
            n2_tex = _add_tex_node(nodes, links, n2_img, bump2_key, (-720, -980), bump2_tb.get("scale"), bump2_tb.get("offset"), uv_out)
            n2_str = _get_float(floats, ["_BumpScale2", "_DetailNormalMapScale"], 0.25)
            n2_map = nodes.new("ShaderNodeNormalMap")
            n2_map.location = (-200, -980)
            n2_map.inputs["Strength"].default_value = max(0.0, min(0.6, n2_str))
            links.new(n2_tex.outputs["Color"], n2_map.inputs["Color"])
            if norm_out is not None:
                mix_n = nodes.new("ShaderNodeMix")
                mix_n.data_type = "VECTOR"
                mix_n.location = (120, -800)
                mix_n.inputs["Factor"].default_value = 0.25
                if detail_mask_tb and not detail_mask_tb.get("is_rt"):
                    dm_img = _load_image(bundle_dir, detail_mask_tb["file"], "Non-Color", img_cache)
                    if dm_img:
                        dm_node = _add_tex_node(nodes, links, dm_img, detail_mask_key, (-720, -1220), detail_mask_tb.get("scale"), detail_mask_tb.get("offset"), uv_out)
                        links.new(dm_node.outputs["Color"], mix_n.inputs["Factor"])
                links.new(norm_out, mix_n.inputs["A"])
                links.new(n2_map.outputs["Normal"], mix_n.inputs["B"])
                norm_out = mix_n.outputs["Result"]
            else:
                norm_out = n2_map.outputs["Normal"]

    if norm_out is not None:
        links.new(norm_out, bsdf.inputs["Normal"])

    # ------------------------------------------------------------------
    # 4. EMISSION
    # ------------------------------------------------------------------
    emis_col = _get_color(colors, ["_EmissionColor"], (0.0, 0.0, 0.0, 1.0))
    if emis_tb and not emis_tb.get("is_rt"):
        e_img = _load_image(bundle_dir, emis_tb["file"], "sRGB", img_cache)
        if e_img:
            e_node = _add_tex_node(nodes, links, e_img, emis_key, (-320, -1220), emis_tb.get("scale"), emis_tb.get("offset"), uv_out)
            links.new(e_node.outputs["Color"], bsdf.inputs["Emission Color"])
            _set_bsdf_input(bsdf, "Emission Strength", 0.8)
    elif "_EMISSION" in keywords and (emis_col[0] > 0.02 or emis_col[1] > 0.02 or emis_col[2] > 0.02):
        _set_bsdf_input(bsdf, "Emission Color", emis_col)
        _set_bsdf_input(bsdf, "Emission Strength", 0.6)

    # ------------------------------------------------------------------
    # 5. ALPHA / TRANSPARENCY / CUTOUT
    # ------------------------------------------------------------------
    has_real_alpha_mask = (alpha_tb is not None) and (not alpha_tb.get("is_rt"))
    # Skin is ALWAYS opaque unless body explicitly activates _alpha_a > 0.5 with a real _AlphaMask
    body_mask_active = is_skin and has_real_alpha_mask and (_get_float(floats, ["_alpha_a"], 0.0) > 0.5)

    is_transparent = (
        body_mask_active
        or is_hair
        or is_lash_brow
        or is_eyeshadow
        or (
            (not is_skin)
            and (
                ("transparent" in r_type)
                or (r_queue >= 2450)
                or ("_ALPHATEST_ON" in keywords)
                or ("_ALPHABLEND_ON" in keywords)
                or ("_ALPHAPREMULTIPLY_ON" in keywords)
                or has_real_alpha_mask
                or ("alpha" in shader)
                or ("cutout" in shader)
            )
        )
    )

    mat.use_backface_culling = False
    if is_transparent:
        if is_eyeshadow or "_ALPHABLEND_ON" in keywords or (r_queue >= 3000 and not is_hair):
            _set_render_method(mat, "BLENDED")
        else:
            _set_render_method(mat, "DITHERED")

        if is_eyeshadow and main_node:
            mul_es = nodes.new("ShaderNodeMath")
            mul_es.operation = "MULTIPLY"
            mul_es.use_clamp = True
            mul_es.inputs[1].default_value = 0.30
            mul_es.location = (160, 560)
            links.new(main_node.outputs["Alpha"], mul_es.inputs[0])
            links.new(mul_es.outputs["Value"], bsdf.inputs["Alpha"])
        elif body_mask_active:
            a_img = _load_image(bundle_dir, alpha_tb["file"], "Non-Color", img_cache)
            if a_img:
                a_node = _add_tex_node(nodes, links, a_img, alpha_key, (-360, 740), alpha_tb.get("scale"), alpha_tb.get("offset"), uv_out)
                sep_a = nodes.new("ShaderNodeSeparateColor")
                sep_a.location = (-80, 740)
                links.new(a_node.outputs["Color"], sep_a.inputs["Color"])
                links.new(sep_a.outputs["Red"], bsdf.inputs["Alpha"])
        elif has_real_alpha_mask and not is_hair and not is_skin:
            a_img = _load_image(bundle_dir, alpha_tb["file"], "Non-Color", img_cache)
            if a_img:
                a_node = _add_tex_node(nodes, links, a_img, alpha_key, (-360, 740), alpha_tb.get("scale"), alpha_tb.get("offset"), uv_out)
                if main_node:
                    a_mul = nodes.new("ShaderNodeMath")
                    a_mul.operation = "MULTIPLY"
                    a_mul.location = (140, 620)
                    links.new(main_node.outputs["Alpha"], a_mul.inputs[0])
                    links.new(a_node.outputs["Color"], a_mul.inputs[1])
                    links.new(a_mul.outputs["Value"], bsdf.inputs["Alpha"])
                else:
                    links.new(a_node.outputs["Color"], bsdf.inputs["Alpha"])
        elif is_lash_brow and main_node:
            # HS2 AIT/eyelashes packs delicate eyelash strand cutout in RED channel (Alpha is 255 everywhere!)
            # Multiply by _Color.a so semi-transparent HS2 lashes keep their soft opacity.
            if is_ait or "eyelash" in shader:
                sep_el = nodes.new("ShaderNodeSeparateColor")
                sep_el.location = (60, 560)
                links.new(main_node.outputs["Color"], sep_el.inputs["Color"])
                el_alpha = max(0.0, min(1.0, float(c1[3])))
                if el_alpha < 0.999:
                    mul_el = nodes.new("ShaderNodeMath")
                    mul_el.operation = "MULTIPLY"
                    mul_el.use_clamp = True
                    mul_el.inputs[1].default_value = el_alpha
                    mul_el.location = (220, 560)
                    links.new(sep_el.outputs["Red"], mul_el.inputs[0])
                    links.new(mul_el.outputs["Value"], bsdf.inputs["Alpha"])
                else:
                    links.new(sep_el.outputs["Red"], bsdf.inputs["Alpha"])
            else:
                links.new(main_node.outputs["Alpha"], bsdf.inputs["Alpha"])
        elif main_node and not is_skin:
            links.new(main_node.outputs["Alpha"], bsdf.inputs["Alpha"])
        elif is_lash_brow:
            # Missing eyelash/eyebrow mod texture -> hide instead of solid black quad boxes!
            _set_bsdf_input(bsdf, "Alpha", 0.0)

    return mat


# ==============================================================================
# Core Character Importer
# ==============================================================================

def _get_or_create_collection(name, parent):
    col = bpy.data.collections.new(name)
    parent.children.link(col)
    return col


def _set_color_management_neutral(scene):
    try:
        scene.view_settings.view_transform = "Khronos PBR Neutral"
        scene.view_settings.look = "None"
        scene.view_settings.exposure = 0.0
    except Exception:
        try:
            scene.view_settings.view_transform = "Standard"
        except Exception:
            pass


def _build_armature(chara_name, bones_data, apply_live_pose, parent_col, scale=0.1):
    arm_data = bpy.data.armatures.new(f"{chara_name}_Armature")
    arm_data.display_type = "STICK"
    arm_obj = bpy.data.objects.new(f"{chara_name}_Rig", arm_data)
    parent_col.objects.link(arm_obj)

    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")

    n_bones = len(bones_data)
    bind_mats_b = [unity_mat_to_blender(b["bind_matrix"], scale=scale) for b in bones_data]
    live_mats_b = [unity_mat_to_blender(b["live_matrix"], scale=scale) for b in bones_data]
    rest_mats_b = [orthonormalize_matrix4(m) for m in bind_mats_b]

    children_map = {i: [] for i in range(n_bones)}
    for i, b in enumerate(bones_data):
        p = b.get("parent", -1)
        if 0 <= p < n_bones:
            children_map[p].append(i)

    edit_bones = []
    bone_names = []
    used_names = {}

    for i, b in enumerate(bones_data):
        raw_name = b.get("name") or f"Bone_{i:03d}"
        if raw_name in used_names:
            used_names[raw_name] += 1
            bname = f"{raw_name}.{used_names[raw_name]:03d}"
        else:
            used_names[raw_name] = 0
            bname = raw_name
        bone_names.append(bname)

        eb = arm_data.edit_bones.new(bname)
        head = rest_mats_b[i].to_translation()

        bone_len = 0.04 * (scale / 0.1)
        ch_list = children_map[i]
        if ch_list:
            dists = [(rest_mats_b[c].to_translation() - head).length for c in ch_list]
            valid = [d for d in dists if d > 0.002 * (scale / 0.1)]
            if valid:
                bone_len = min(max(min(valid), 0.012 * (scale / 0.1)), 0.22 * (scale / 0.1))

        eb.head = head
        eb.tail = head + Vector((0.0, bone_len, 0.0))
        eb.matrix = rest_mats_b[i]
        eb.length = bone_len
        edit_bones.append(eb)

    for i, b in enumerate(bones_data):
        p = b.get("parent", -1)
        if 0 <= p < n_bones and p != i:
            edit_bones[i].parent = edit_bones[p]
            edit_bones[i].use_connect = False

    bpy.ops.object.mode_set(mode="OBJECT")

    p_live_list = []
    for i in range(n_bones):
        try:
            b_inv = bind_mats_b[i].inverted()
        except ValueError:
            b_inv = rest_mats_b[i].inverted()
        p_live_list.append(live_mats_b[i] @ b_inv @ rest_mats_b[i])

    basis_cache = {}
    for i, b in enumerate(bones_data):
        p = b.get("parent", -1)
        r_inv = rest_mats_b[i].inverted()
        if 0 <= p < n_bones and p != i:
            try:
                p_live_inv = p_live_list[p].inverted()
            except ValueError:
                p_live_inv = Matrix.Identity(4)
            m_basis = r_inv @ rest_mats_b[p] @ p_live_inv @ p_live_list[i]
        else:
            m_basis = r_inv @ p_live_list[i]

        # Center eye gaze bones (cf_J_eye_rs_L / cf_J_eye_rs_R) so eyes look straight ahead
        # instead of keeping whatever sideways camera-tracking rotation HS2 had at export time.
        if bone_names[i] in ("cf_J_eye_rs_L", "cf_J_eye_rs_R"):
            loc_v, _, sca_v = m_basis.decompose()
            m_basis = Matrix.LocRotScale(loc_v, Quaternion(), sca_v)

        basis_cache[bone_names[i]] = [float(v) for row in m_basis for v in row]
        if apply_live_pose:
            pb = arm_obj.pose.bones[bone_names[i]]
            pb.matrix_basis = m_basis

    arm_obj["hs2_pose_basis_json"] = json.dumps(basis_cache)
    arm_obj["hs2_character_name"] = chara_name

    return arm_obj, bone_names


def _create_mesh_object(
    m_rec,
    mesh_data,
    materials_list,
    bone_names,
    arm_obj,
    import_mode,
    import_blendshapes,
    add_live_shapekey,
    hide_shadow_only,
    target_col,
):
    obj_name = m_rec.get("name") or m_rec.get("id") or "HS2_Mesh"
    me = bpy.data.meshes.new(obj_name)

    use_static_live = (import_mode == "STATIC_SNAPSHOT") and (mesh_data["live_verts"] is not None)
    verts_np = mesh_data["live_verts"] if use_static_live else mesh_data["bind_verts"]
    v_count = mesh_data["v_count"]

    submeshes = mesh_data["submeshes"]
    all_tris_list = []
    poly_mats_list = []
    for sub_idx, tris in enumerate(submeshes):
        if len(tris) == 0:
            continue
        all_tris_list.append(tris)
        poly_mats_list.append(np.full((len(tris),), sub_idx, dtype=np.int32))

    if not all_tris_list:
        bpy.data.meshes.remove(me)
        return None

    all_tris = np.concatenate(all_tris_list, axis=0)
    poly_mats = np.concatenate(poly_mats_list, axis=0)
    t_count = len(all_tris)

    me.vertices.add(v_count)
    me.vertices.foreach_set("co", verts_np.ravel())

    me.loops.add(t_count * 3)
    me.loops.foreach_set("vertex_index", all_tris.ravel())

    me.polygons.add(t_count)
    me.polygons.foreach_set("loop_start", np.arange(0, t_count * 3, 3, dtype=np.int32))
    me.polygons.foreach_set("loop_total", np.full((t_count,), 3, dtype=np.int32))
    me.polygons.foreach_set("material_index", poly_mats)
    me.polygons.foreach_set("use_smooth", np.ones((t_count,), dtype=bool))

    if mesh_data["uv0"] is not None:
        uv_layer = me.uv_layers.new(name="UVMap")
        uv_layer.data.foreach_set("uv", mesh_data["uv0"][all_tris.ravel()].ravel())

    if mesh_data["uv1"] is not None:
        uv2_layer = me.uv_layers.new(name="UVMap_2")
        uv2_layer.data.foreach_set("uv", mesh_data["uv1"][all_tris.ravel()].ravel())

    if mesh_data["vcols"] is not None:
        ca = me.color_attributes.new(name="Col", type="BYTE_COLOR", domain="CORNER")
        ca.data.foreach_set("color", (mesh_data["vcols"][all_tris.ravel()].astype(np.float32) / 255.0).ravel())

    for mat_id in m_rec.get("materials", []):
        if 0 <= mat_id < len(materials_list) and materials_list[mat_id] is not None:
            me.materials.append(materials_list[mat_id])
        else:
            me.materials.append(None)

    me.update(calc_edges=True)

    if (not use_static_live) and mesh_data["bind_normals"] is not None:
        try:
            n_arr = mesh_data["bind_normals"]
            norms = np.linalg.norm(n_arr, axis=1, keepdims=True)
            norms = np.where(norms > 1e-6, norms, 1.0)
            me.normals_split_custom_set_from_vertices((n_arr / norms).tolist())
        except Exception:
            pass

    obj = bpy.data.objects.new(obj_name, me)
    target_col.objects.link(obj)

    r_state = m_rec.get("renderer_state") or {}
    obj["hs2_category"] = m_rec.get("category", "other")
    obj["hs2_sub_category"] = m_rec.get("sub_category", "")
    obj["hs2_shadow_casting_mode"] = r_state.get("shadow_casting_mode", "On")
    is_shadow_only = bool(r_state.get("is_shadow_only", False))

    if is_shadow_only and hide_shadow_only:
        obj.hide_viewport = True
        obj.hide_render = True

    if m_rec.get("category") in ("face_overlay", "eyelash") or r_state.get("shadow_casting_mode") == "Off":
        try:
            obj.visible_shadow = False
        except Exception:
            pass

    if arm_obj is not None and import_mode != "STATIC_SNAPSHOT":
        b_ids = mesh_data["bone_ids"]
        b_wts = mesh_data["bone_weights"]
        if b_ids is not None and b_wts is not None:
            vg_cache = {}
            valid_mask = (b_ids >= 0) & (b_ids < len(bone_names)) & (b_wts > 1e-5)
            v_indices, slot_indices = np.nonzero(valid_mask)
            if len(v_indices) > 0:
                g_ids = b_ids[v_indices, slot_indices]
                g_wts = b_wts[v_indices, slot_indices]
                for v_i, g_i, w_i in zip(v_indices.tolist(), g_ids.tolist(), g_wts.tolist()):
                    vg = vg_cache.get(g_i)
                    if vg is None:
                        vg = obj.vertex_groups.new(name=bone_names[g_i])
                        vg_cache[g_i] = vg
                    vg.add((v_i,), w_i, "ADD")

            obj.parent = arm_obj
            mod = obj.modifiers.new(name="HS2_Armature", type="ARMATURE")
            mod.object = arm_obj
            mod.use_vertex_groups = True

    bs_list = mesh_data["blendshapes"] if (import_blendshapes and not use_static_live) else []
    want_live_sk = (
        add_live_shapekey
        and (import_mode == "BIND_POSE")
        and (mesh_data["live_verts"] is not None)
    )
    if bs_list or want_live_sk:
        obj.shape_key_add(name="Basis", from_mix=False)
        base_co = verts_np
        for bs_name, bs_weight, indices, deltas in bs_list:
            sk = obj.shape_key_add(name=bs_name, from_mix=False)
            co = base_co.copy()
            if len(indices) > 0:
                valid = (indices >= 0) & (indices < v_count)
                co[indices[valid]] += deltas[valid]
            sk.data.foreach_set("co", co.ravel())
            sk.value = max(0.0, min(1.0, bs_weight / 100.0))

        if want_live_sk:
            sk = obj.shape_key_add(name="HS2_LivePose", from_mix=False)
            sk.data.foreach_set("co", mesh_data["live_verts"].ravel())
            sk.value = 0.0

    return obj


def import_hs2_bundle(
    context,
    manifest_path,
    import_mode="RIG_POSED",
    global_scale=0.1,
    import_blendshapes=True,
    add_live_shapekey=False,
    hide_shadow_only=True,
    organize_collections=True,
    match_color_management=True,
    skin_sss_weight=0.45,
    skin_warmth=0.35,
):
    t0 = time.perf_counter()
    bundle_dir = os.path.dirname(os.path.abspath(manifest_path))
    with open(manifest_path, "r", encoding="utf-8") as f:
        manifest = json.load(f)

    if manifest.get("format") != "HS22Blender":
        raise ValueError("Selected manifest.json is not a valid HS22Blender bundle.")

    chara_name = manifest.get("character_name") or "HS2_Character"
    bones_data = manifest.get("bones") or []
    mats_data = manifest.get("materials") or []
    meshes_data = manifest.get("meshes") or []

    scene = context.scene
    if match_color_management:
        _set_color_management_neutral(scene)

    root_col = _get_or_create_collection(f"HS2_{chara_name}", scene.collection)
    if organize_collections:
        col_rig = _get_or_create_collection("Rig", root_col)
        col_body = _get_or_create_collection("Body & Face", root_col)
        col_hair = _get_or_create_collection("Hair", root_col)
        col_clothes = _get_or_create_collection("Clothing", root_col)
        col_acc = _get_or_create_collection("Accessories", root_col)
    else:
        col_rig = col_body = col_hair = col_clothes = col_acc = root_col

    img_cache = {}
    materials_list = [
        build_hs2_material(
            m_rec,
            bundle_dir,
            img_cache,
            skin_sss_weight=skin_sss_weight,
            skin_warmth=skin_warmth,
        )
        for m_rec in mats_data
    ]

    arm_obj = None
    bone_names = []
    if bones_data and import_mode != "STATIC_SNAPSHOT":
        arm_obj, bone_names = _build_armature(
            chara_name,
            bones_data,
            apply_live_pose=(import_mode == "RIG_POSED"),
            parent_col=col_rig,
            scale=global_scale,
        )

    created_meshes = 0
    created_objs = []
    for m_rec in meshes_data:
        rel_file = m_rec.get("file")
        if not rel_file:
            continue
        abs_file = os.path.normpath(os.path.join(bundle_dir, rel_file))
        if not os.path.isfile(abs_file):
            continue

        mesh_bin = read_h2bm(abs_file, scale=global_scale)
        cat = m_rec.get("category", "other")
        if cat in ("body", "face", "eye", "eyelash", "eyebrow", "face_overlay", "teeth_tongue"):
            t_col = col_body
        elif cat == "hair":
            t_col = col_hair
        elif cat == "clothing":
            t_col = col_clothes
        elif cat == "accessory":
            t_col = col_acc
        else:
            t_col = col_body

        obj = _create_mesh_object(
            m_rec=m_rec,
            mesh_data=mesh_bin,
            materials_list=materials_list,
            bone_names=bone_names,
            arm_obj=arm_obj,
            import_mode=import_mode,
            import_blendshapes=import_blendshapes,
            add_live_shapekey=add_live_shapekey,
            hide_shadow_only=hide_shadow_only,
            target_col=t_col,
        )
        if obj is not None:
            created_meshes += 1
            created_objs.append(obj)

    # Link o_eyelashes & o_namida Shape Keys to o_head Shape Keys via Blender Drivers
    # so dragging ONE blink/expression slider on o_head moves eyelids + eyelashes + tears in 100% sync!
    if import_blendshapes and import_mode != "STATIC_SNAPSHOT":
        _setup_facial_sync_drivers(created_objs)

    elapsed = time.perf_counter() - t0
    return {
        "character_name": chara_name,
        "meshes": created_meshes,
        "bones": len(bone_names),
        "materials": len(materials_list),
        "textures": len(img_cache),
        "elapsed": elapsed,
        "armature": arm_obj,
    }


def _setup_facial_sync_drivers(objs):
    """Auto-wire o_eyelashes and o_namida blendshapes to follow o_head blendshapes by matching suffix."""
    head_obj = None
    for o in objs:
        if o.type == "MESH" and o.get("hs2_category") == "face" and o.data.shape_keys:
            head_obj = o
            break
    if head_obj is None:
        return

    head_sk = head_obj.data.shape_keys
    # Map suffix after '.' (e.g. 'e01_close') -> full head key name (e.g. 'head.e01_close')
    head_suffix_map = {}
    for kb in head_sk.key_blocks:
        if kb.name == "Basis":
            continue
        suffix = kb.name.split(".", 1)[-1]
        head_suffix_map[suffix] = kb.name

    for o in objs:
        if o is head_obj or o.type != "MESH" or not o.data.shape_keys:
            continue
        if o.get("hs2_category") not in ("eyelash", "face_overlay"):
            continue
        for kb in o.data.shape_keys.key_blocks:
            if kb.name == "Basis":
                continue
            suffix = kb.name.split(".", 1)[-1]
            target_name = head_suffix_map.get(suffix)
            if not target_name:
                continue
            try:
                fcurve = kb.driver_add("value")
                drv = fcurve.driver
                drv.type = "AVERAGE"
                var = drv.variables.new()
                var.name = "v"
                var.type = "SINGLE_PROP"
                tgt = var.targets[0]
                tgt.id_type = "KEY"
                tgt.id = head_sk
                tgt.data_path = f'key_blocks["{target_name}"].value'
            except Exception:
                pass


# ==============================================================================
# Blender Operators & UI Panel (Sidebar > HS2 Import)
# ==============================================================================

class IMPORT_OT_hs2_character(bpy.types.Operator, ImportHelper):
    """Import Honey Select 2 / StudioNEOV2 character bundle (manifest.json)"""
    bl_idname = "import_scene.hs2_character_bundle"
    bl_label = "Import HS2 Character Bundle"
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".json"
    filter_glob: StringProperty(default="manifest.json;*.json", options={"HIDDEN"})

    import_mode: EnumProperty(
        name="导入模式 (Rig / Pose)",
        items=[
            ("RIG_POSED", "完整骨架 + 还原 HS2 姿势与身材比例", "保留完整骨架与蒙皮，同时还原 HS2 捏脸/身材比例及当前姿势"),
            ("BIND_POSE", "初始绑定姿态 (Bind / T-Pose)", "仅导入原始绑定姿态与完整骨架，方便重新绑骨或导出"),
            ("STATIC_SNAPSHOT", "静态实时姿势快照", "直接导入烘焙后的实时模型网格，不生成骨架"),
        ],
        default="RIG_POSED",
    )

    global_scale: FloatProperty(
        name="全局缩放 (HS2 分米→米)",
        description="HS2 默认 1 单位 = 0.1 米，保持 0.1 即可得到约 1.5~1.7 米的真实物理身高",
        default=0.1,
        min=0.001,
        max=10.0,
    )

    import_blendshapes: BoolProperty(
        name="导入表情形态键 (BlendShapes)",
        description="导入 HS2 脸部表情、眨眼、口型等全部 BlendShapes 为 Blender 形态键",
        default=True,
    )

    add_live_shapekey: BoolProperty(
        name="在绑定姿态下附加实时姿势形态键",
        description="仅在初始绑定姿态模式下，额外创建 HS2_LivePose 形态键方便对比",
        default=False,
    )

    hide_shadow_only: BoolProperty(
        name="自动隐藏 ShadowsOnly 仅投影网格",
        description="保留 HS2 仅投影网格但自动隐藏视口与渲染，防止遮挡皮肤或眼睛",
        default=True,
    )

    organize_collections: BoolProperty(
        name="自动按分类整理集合",
        description="在大纲视图中自动创建 Rig / Body & Face / Hair / Clothing / Accessories 集合",
        default=True,
    )

    match_color_management: BoolProperty(
        name="还原 HS2 色彩管理 (Khronos PBR Neutral)",
        description="切换色彩管理为 Khronos PBR Neutral，避免 AgX 导致肤色发灰、唇色偏橘",
        default=True,
    )

    skin_sss_weight: FloatProperty(
        name="皮肤次表面散射 (SSS 血色透光)",
        description="皮肤红润次表面散射强度（推荐 0.35 ~ 0.55，模拟真实血液透光感）",
        default=0.45,
        min=0.0,
        max=1.0,
    )

    skin_warmth: FloatProperty(
        name="皮肤红润血色补偿",
        description="弥补 HS2 原生贴图偏惨白的问题，赋予皮肤自然白里透红的血色质感（推荐 0.25 ~ 0.45）",
        default=0.35,
        min=0.0,
        max=1.0,
    )

    def execute(self, context):
        try:
            res = import_hs2_bundle(
                context=context,
                manifest_path=self.filepath,
                import_mode=self.import_mode,
                global_scale=self.global_scale,
                import_blendshapes=self.import_blendshapes,
                add_live_shapekey=self.add_live_shapekey,
                hide_shadow_only=self.hide_shadow_only,
                organize_collections=self.organize_collections,
                match_color_management=self.match_color_management,
                skin_sss_weight=self.skin_sss_weight,
                skin_warmth=self.skin_warmth,
            )
            self.report(
                {"INFO"},
                f"HS2 导入完成 ({res['elapsed']:.2f}s): {res['character_name']} | "
                f"{res['meshes']} 网格, {res['bones']} 骨骼, {res['materials']} 材质, {res['textures']} 贴图",
            )
            return {"FINISHED"}
        except Exception as e:
            self.report({"ERROR"}, f"HS2 导入失败: {e}")
            return {"CANCELLED"}


def _find_active_hs2_armature(context):
    obj = context.active_object
    if obj is not None:
        if obj.type == "ARMATURE" and "hs2_pose_basis_json" in obj:
            return obj
        if obj.parent and obj.parent.type == "ARMATURE" and "hs2_pose_basis_json" in obj.parent:
            return obj.parent
    for o in context.scene.objects:
        if o.type == "ARMATURE" and "hs2_pose_basis_json" in o:
            return o
    return None


class HS2_OT_restore_export_pose(bpy.types.Operator):
    """恢复 HS2 导出时的完整姿势、捏脸与身材比例"""
    bl_idname = "hs2_importer.restore_export_pose"
    bl_label = "恢复 HS2 导出姿势"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        arm = _find_active_hs2_armature(context)
        if arm is None:
            self.report({"WARNING"}, "未找到 HS2 角色骨架")
            return {"CANCELLED"}
        data = json.loads(arm.get("hs2_pose_basis_json", "{}"))
        for bname, flat16 in data.items():
            pb = arm.pose.bones.get(bname)
            if pb is not None:
                pb.matrix_basis = Matrix((
                    flat16[0:4], flat16[4:8], flat16[8:12], flat16[12:16]
                ))
        self.report({"INFO"}, f"已恢复 {arm.name} 的 HS2 导出姿势")
        return {"FINISHED"}


class HS2_OT_reset_pose_keep_proportions(bpy.types.Operator):
    """重置动作旋转为 T-Pose，同时保留 HS2 身材比例与捏脸骨骼缩放"""
    bl_idname = "hs2_importer.reset_pose_keep_proportions"
    bl_label = "重置动作 (保留身材比例)"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        arm = _find_active_hs2_armature(context)
        if arm is None:
            self.report({"WARNING"}, "未找到 HS2 角色骨架")
            return {"CANCELLED"}
        data = json.loads(arm.get("hs2_pose_basis_json", "{}"))
        for bname, flat16 in data.items():
            pb = arm.pose.bones.get(bname)
            if pb is None:
                continue
            m = Matrix((flat16[0:4], flat16[4:8], flat16[8:12], flat16[12:16]))
            loc, _rot, scale = m.decompose()
            low = bname.lower()
            keep_loc = ("_s_" in low) or low.endswith("_s") or ("head" in low) or ("eye" in low) or ("look" in low) or ("face" in low) or ("nose" in low) or ("mouth" in low) or ("ear" in low) or ("cheek" in low) or ("chin" in low)
            pb.matrix_basis = Matrix.LocRotScale(loc if keep_loc else Vector((0.0, 0.0, 0.0)), Matrix.Identity(3).to_quaternion(), scale)
        self.report({"INFO"}, f"已重置 {arm.name} 动作并保留 HS2 身材/捏脸比例")
        return {"FINISHED"}


class HS2_OT_reset_full_bind_pose(bpy.types.Operator):
    """完全清空所有骨骼位移、旋转与缩放，回到纯绑定姿态"""
    bl_idname = "hs2_importer.reset_full_bind_pose"
    bl_label = "完全重置为初始绑定姿态"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        arm = _find_active_hs2_armature(context)
        if arm is None:
            self.report({"WARNING"}, "未找到 HS2 角色骨架")
            return {"CANCELLED"}
        for pb in arm.pose.bones:
            pb.matrix_basis = Matrix.Identity(4)
        self.report({"INFO"}, f"已重置 {arm.name} 为初始绑定姿态")
        return {"FINISHED"}


class HS2_OT_optimize_render_settings(bpy.types.Operator):
    """一键优化 Blender 5.1 EEVEE Next / Cycles 色彩与透明材质设置"""
    bl_idname = "hs2_importer.optimize_render_settings"
    bl_label = "一键优化渲染与色彩设置"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        scene = context.scene
        _set_color_management_neutral(scene)
        if hasattr(scene, "cycles"):
            scene.cycles.transparent_max_bounces = max(scene.cycles.transparent_max_bounces, 24)
            scene.cycles.max_bounces = max(scene.cycles.max_bounces, 12)
        if hasattr(scene, "eevee"):
            if hasattr(scene.eevee, "use_raytracing"):
                scene.eevee.use_raytracing = True
        self.report({"INFO"}, "已切换为 Khronos PBR Neutral 并提高透明光程上限")
        return {"FINISHED"}


def _find_active_hs2_head(context, arm=None):
    if arm is not None:
        for o in context.scene.objects:
            if o.type == "MESH" and o.parent == arm and o.get("hs2_category") == "face" and o.data.shape_keys:
                return o
    for o in context.scene.objects:
        if o.type == "MESH" and o.get("hs2_category") == "face" and o.data.shape_keys:
            return o
    return None


class HS2_OT_insert_natural_blink(bpy.types.Operator):
    """在当前帧一键插入自然眨眼动画关键帧（眼皮+睫毛自动同步）"""
    bl_idname = "hs2_importer.insert_natural_blink"
    bl_label = "一键插入自然眨眼关键帧"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        arm = _find_active_hs2_armature(context)
        head = _find_active_hs2_head(context, arm)
        if head is None or not head.data.shape_keys:
            self.report({"WARNING"}, "未找到含表情形态键的 HS2 头部模型")
            return {"CANCELLED"}
        kb = head.data.shape_keys.key_blocks.get("head.e01_close")
        if kb is None:
            for k in head.data.shape_keys.key_blocks:
                if "close" in k.name.lower() and "_l" not in k.name.lower() and "_r" not in k.name.lower():
                    kb = k
                    break
        if kb is None:
            self.report({"WARNING"}, "头部模型中未找到闭眼形态键")
            return {"CANCELLED"}
        f = context.scene.frame_current
        # Natural blink timing (24/30fps): 0 -> 1 in 3 frames, hold 1 frame, open in 5 frames
        for offset, val in ((0, 0.0), (3, 1.0), (4, 1.0), (9, 0.0)):
            kb.value = val
            kb.keyframe_insert(data_path="value", frame=f + offset)
        self.report({"INFO"}, f"已在第 {f}~{f+9} 帧插入自然眨眼关键帧 ({kb.name})")
        return {"FINISHED"}


class HS2_OT_setup_cinema_lighting(bpy.types.Operator):
    """一键搭建极致电影级人像影棚（程序化珠宝级反射HDRI + 4点肖像布光 + 柔光辉光后期 + 模型细分）"""
    bl_idname = "hs2_importer.setup_cinema_lighting"
    bl_label = "一键搭建电影级影棚灯光"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        import math
        scene = context.scene
        _set_color_management_neutral(scene)
        scene.view_settings.exposure = -0.25
        try:
            scene.view_settings.look = "Medium Contrast"
        except Exception:
            pass

        # Clean up previous HS2_Studio lights
        for o in list(scene.objects):
            if o.type == "LIGHT" and (o.name.startswith("HS2_Studio_") or o.name in ("Light", "KeyLight", "FillLight", "RimLight")):
                bpy.data.objects.remove(o, do_unlink=True)

        # Compute character bounding box & apply Subdivision Level 1 to smooth head/body/crown/cloth silhouettes
        deps = context.evaluated_depsgraph_get()
        min_v = Vector((1e9, 1e9, 1e9))
        max_v = Vector((-1e9, -1e9, -1e9))
        found = False
        for o in scene.objects:
            if o.type == "MESH" and not o.hide_viewport and not o.hide_render and "hs2_category" in o:
                cat = o.get("hs2_category", "")
                if cat in ("body", "face", "clothing", "accessory") and not any(m.type == "SUBSURF" for m in o.modifiers):
                    # Keep viewport fast (level 0) and render silky-smooth (level 1)
                    if len(o.data.polygons) < 40000:
                        sub = o.modifiers.new(name="HS2_RenderSmooth", type="SUBSURF")
                        sub.levels = 0
                        sub.render_levels = 1
                        sub.uv_smooth = "PRESERVE_BOUNDARIES"
                eo = o.evaluated_get(deps)
                for c in eo.bound_box:
                    w = eo.matrix_world @ Vector(c)
                    for i in range(3):
                        if w[i] < min_v[i]: min_v[i] = w[i]
                        if w[i] > max_v[i]: max_v[i] = w[i]
                    found = True
        if not found:
            min_v, max_v = Vector((-0.3, -0.2, 0.0)), Vector((0.3, 0.2, 1.65))

        cx = 0.5 * (min_v.x + max_v.x)
        cy = 0.5 * (min_v.y + max_v.y)
        h = max(0.5, max_v.z - min_v.z)
        z0 = min_v.z

        # Procedural Luxury Jewelry-Studio HDRI World (rich complex reflections for gold & eyes,
        # while camera sees a smooth dark moody radial gradient backdrop!)
        if scene.world is None:
            scene.world = bpy.data.worlds.new("HS2_Cinema_World")
        scene.world.use_nodes = True
        wnt = scene.world.node_tree
        wn = wnt.nodes
        wl = wnt.links
        wn.clear()

        w_out = wn.new("ShaderNodeOutputWorld"); w_out.location = (700, 0)
        lp = wn.new("ShaderNodeLightPath"); lp.location = (180, 260)
        mix_s = wn.new("ShaderNodeMixShader"); mix_s.location = (480, 0)
        wl.new(lp.outputs["Is Camera Ray"], mix_s.inputs["Fac"])
        wl.new(mix_s.outputs["Shader"], w_out.inputs["Surface"])

        # Camera-visible backdrop: deep warm-indigo moody dark vignette
        bg_cam = wn.new("ShaderNodeBackground"); bg_cam.location = (180, -140)
        tc_w = wn.new("ShaderNodeTexCoord"); tc_w.location = (-720, 0)
        sep_w = wn.new("ShaderNodeSeparateXYZ"); sep_w.location = (-500, -140)
        wl.new(tc_w.outputs["Generated"], sep_w.inputs["Vector"])
        ramp_cam = wn.new("ShaderNodeValToRGB"); ramp_cam.location = (-220, -160)
        ramp_cam.color_ramp.elements[0].position = 0.0
        ramp_cam.color_ramp.elements[0].color = (0.012, 0.010, 0.018, 1.0)
        ramp_cam.color_ramp.elements[1].position = 0.65
        ramp_cam.color_ramp.elements[1].color = (0.032, 0.022, 0.034, 1.0)
        e_top = ramp_cam.color_ramp.elements.new(1.0)
        e_top.color = (0.010, 0.012, 0.022, 1.0)
        wl.new(sep_w.outputs["Z"], ramp_cam.inputs["Fac"])
        wl.new(ramp_cam.outputs["Color"], bg_cam.inputs["Color"])
        bg_cam.inputs["Strength"].default_value = 0.55

        # Environment lighting & reflections (seen by gold crown, eyes, silk, hair!):
        # Multi-band studio softbox environment using Wave/Gradient texture
        bg_env = wn.new("ShaderNodeBackground"); bg_env.location = (180, 80)
        wave = wn.new("ShaderNodeTexWave"); wave.location = (-460, 120)
        wave.wave_type = "BANDS"
        wave.bands_direction = "X"
        wave.inputs["Scale"].default_value = 2.2
        wave.inputs["Distortion"].default_value = 1.2
        wl.new(tc_w.outputs["Generated"], wave.inputs["Vector"])

        ramp_env = wn.new("ShaderNodeValToRGB"); ramp_env.location = (-180, 120)
        ramp_env.color_ramp.elements[0].position = 0.25
        ramp_env.color_ramp.elements[0].color = (0.04, 0.035, 0.05, 1.0)
        e_mid = ramp_env.color_ramp.elements.new(0.72)
        e_mid.color = (0.45, 0.34, 0.28, 1.0)
        ramp_env.color_ramp.elements[1].position = 0.94
        ramp_env.color_ramp.elements[1].color = (1.8, 1.45, 1.15, 1.0)
        wl.new(wave.outputs["Fac"], ramp_env.inputs["Fac"])
        wl.new(ramp_env.outputs["Color"], bg_env.inputs["Color"])
        bg_env.inputs["Strength"].default_value = 0.45

        wl.new(bg_env.outputs["Background"], mix_s.inputs[1])
        wl.new(bg_cam.outputs["Background"], mix_s.inputs[2])

        studio_col = bpy.data.collections.get("HS2_Cinema_Lighting")
        if studio_col is None:
            studio_col = bpy.data.collections.new("HS2_Cinema_Lighting")
            scene.collection.children.link(studio_col)

        def _aim_light(name, loc, target, energy, size, color, spread_deg=80, shape="RECTANGLE"):
            ld = bpy.data.lights.new(name, type="AREA")
            ld.shape = shape
            ld.size = size[0]
            if shape == "RECTANGLE":
                ld.size_y = size[1]
            ld.energy = energy
            ld.color = color
            if hasattr(ld, "spread"):
                ld.spread = math.radians(spread_deg)
            lo = bpy.data.objects.new(name, ld)
            lo.location = Vector(loc)
            lo.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
            studio_col.objects.link(lo)
            return lo

        head_z = z0 + h * 0.88
        chest_z = z0 + h * 0.72
        sfac = (h / 1.6) ** 2

        # 1. Rembrandt 50° Beauty Dish Key Light (warm creamy skin tone, crisp sculptural cheekbone & nose shadow!)
        _aim_light("HS2_Studio_Key", (cx + h * 1.10, cy - h * 0.88, z0 + h * 1.22), (cx, cy, chest_z + 0.08),
                   energy=52 * sfac, size=(0.95, 1.35), color=(1.0, 0.92, 0.85), spread_deg=65)
        # 2. Soft Warm-Rose Shadow Fill (keeps shadow side alive with rosy blood tone, 1:4 ratio)
        _aim_light("HS2_Studio_Fill", (cx - h * 1.25, cy - h * 0.80, z0 + h * 0.76), (cx, cy, chest_z),
                   energy=15 * sfac, size=(1.9, 2.0), color=(1.0, 0.84, 0.82), spread_deg=110)
        # 3. Warm Golden Hair & Ear Back Rim Light (lights up translucent rosy ears & obsidian hair silhouette!)
        _aim_light("HS2_Studio_Rim_L", (cx - h * 0.78, cy + h * 0.86, z0 + h * 1.18), (cx, cy, head_z - 0.04),
                   energy=115 * sfac, size=(0.55, 1.15), color=(1.0, 0.78, 0.56), spread_deg=52)
        # 4. Crisp Champagne Edge Rim (right shoulder & hair accent)
        _aim_light("HS2_Studio_Rim_R", (cx + h * 0.82, cy + h * 0.82, z0 + h * 0.96), (cx, cy, chest_z),
                   energy=45 * sfac, size=(0.45, 1.25), color=(1.0, 0.86, 0.76), spread_deg=55)
        # 5. Subtle Lower Warm Silk Bounce (softly fills under-chin & gives luminous eye catchlight!)
        _aim_light("HS2_Studio_Bounce", (cx + h * 0.12, cy - h * 0.75, z0 + h * 0.42), (cx, cy, head_z),
                   energy=8 * sfac, size=(0.6, 0.6), color=(1.0, 0.82, 0.78), spread_deg=85, shape="DISK")

        # Cycles quality settings
        if hasattr(scene, "cycles"):
            scene.cycles.transparent_max_bounces = max(scene.cycles.transparent_max_bounces, 28)
            scene.cycles.max_bounces = max(scene.cycles.max_bounces, 12)
            scene.cycles.glossy_bounces = max(scene.cycles.glossy_bounces, 6)
            scene.cycles.transmission_bounces = max(scene.cycles.transmission_bounces, 8)
            scene.cycles.use_denoising = True

        # Subtle Cinema Bloom (Glare Fog Glow) in Compositor (Blender 5.1 safe)
        try:
            scene.use_nodes = True
            cnt = scene.compositing_node_group if hasattr(scene, "compositing_node_group") and scene.compositing_node_group else getattr(scene, "node_tree", None)
            if cnt is None and hasattr(bpy.data, "node_groups"):
                # Blender 5.1 compositing node group API
                if hasattr(scene, "compositing_node_group"):
                    cnt = bpy.data.node_groups.new("HS2_Cinema_Compositor", "CompositorNodeTree")
                    scene.compositing_node_group = cnt
            if cnt is not None:
                cn = cnt.nodes
                cl = cnt.links
                cn.clear()
                rl = cn.new("CompositorNodeRLayers"); rl.location = (-300, 0)
                gl = cn.new("CompositorNodeGlare"); gl.location = (40, 0)
                gl.glare_type = "FOG_GLOW"
                gl.quality = "HIGH"
                if hasattr(gl, "threshold"):
                    gl.threshold = 1.15
                elif "Threshold" in gl.inputs:
                    gl.inputs["Threshold"].default_value = 1.15
                if hasattr(gl, "mix"):
                    gl.mix = -0.82
                elif "Mix" in gl.inputs:
                    gl.inputs["Mix"].default_value = -0.82
                if hasattr(gl, "size"):
                    gl.size = 7
                elif "Size" in gl.inputs:
                    gl.inputs["Size"].default_value = 7

                out_c = cn.new("CompositorNodeComposite") if "CompositorNodeComposite" in dir(bpy.types) else cn.new("NodeGroupOutput")
                out_c.location = (380, 0)
                if out_c.type == "GROUP_OUTPUT" and hasattr(cnt, "interface"):
                    cnt.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
                cl.new(rl.outputs["Image"], gl.inputs["Image"])
                cl.new(gl.outputs["Image"], out_c.inputs[0])
        except Exception:
            pass

        self.report({"INFO"}, "已搭建极致电影级影棚（珠宝级反射HDRI + 5点肖像布光 + 渲染细分 + 柔光辉光）")
        return {"FINISHED"}


class HS2_OT_load_vmd_dance(bpy.types.Operator, ImportHelper):
    """加载 HS2 练习室 / MMD 一体化舞蹈 VMD（同时导入动作骨骼与内置自然表情口型）"""
    bl_idname = "hs2_importer.load_vmd_dance"
    bl_label = "加载舞蹈 VMD (动作+表情)"
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".vmd"
    filter_glob: StringProperty(default="*.vmd", options={"HIDDEN"})

    motion_scale: FloatProperty(
        name="动作缩放 (0 = 自动适配身高)",
        description="MMD 单位转米缩放；保持 0 时自动按 HS2 练习室比例适配",
        default=0.0,
        min=0.0,
        max=1.0,
        precision=4,
    )
    arm_apose_deg: FloatProperty(
        name="大臂 A-Pose 补偿 (°)",
        description="按 HS2 vmdlib 标准右乘补偿大臂下垂角度（默认 32°）",
        default=32.0,
        min=0.0,
        max=60.0,
    )
    shoulder_apose_deg: FloatProperty(
        name="肩膀 A-Pose 补偿 (°)",
        description="按 HS2 vmdlib 标准补偿肩膀下垂角度（默认 10°）",
        default=10.0,
        min=0.0,
        max=25.0,
    )
    expression_strength: FloatProperty(
        name="表情/口型柔和度",
        description="柔化 MMD 夸张嘴型与眉毛幅度，让 HS2 3D 脸部保持自然甜美（推荐 0.45~0.60，眨眼始终保持清晰闭合）",
        default=0.52,
        min=0.0,
        max=1.0,
    )
    floor_offset_z: FloatProperty(
        name="地板高度微调 Z (米)",
        description="微调角色脚底相对练习室地板的高度",
        default=0.0,
        min=-0.5,
        max=0.5,
    )
    frame_offset: IntProperty(
        name="起始帧偏移",
        description="VMD 第 0 帧映射到 Blender 时间轴的帧号（默认第 1 帧）",
        default=1,
        min=0,
        max=100000,
    )
    import_morphs: BoolProperty(
        name="同时导入内置表情与口型",
        description="自动解析同一 VMD 里的眨眼、微笑、口型，并柔化映射到 HS2 面部形态键",
        default=True,
    )

    def execute(self, context):
        arm = _find_active_hs2_armature(context)
        if arm is None:
            self.report({"WARNING"}, "未找到 HS2 角色骨架，请先导入 HS2 人物")
            return {"CANCELLED"}
        try:
            res = vmd_dance.load_vmd_dance(
                context=context,
                hs2_arm=arm,
                vmd_path=self.filepath,
                motion_scale=self.motion_scale,
                arm_apose_deg=self.arm_apose_deg,
                shoulder_apose_deg=self.shoulder_apose_deg,
                expression_strength=self.expression_strength,
                floor_offset_z=self.floor_offset_z,
                frame_offset=self.frame_offset,
                import_morphs=self.import_morphs,
                set_timeline=True,
            )
            self.report(
                {"INFO"},
                f"VMD 舞蹈加载完成 ({res['elapsed']:.2f}s): 映射 {res['mapped_bones']} 骨骼 / "
                f"{res['bone_keys']} 关键帧 / {res['matched_morphs']} 自然表情 | 共 {res['max_frame']} 帧 (30fps)",
            )
            return {"FINISHED"}
        except Exception as e:
            self.report({"ERROR"}, f"VMD 舞蹈加载失败: {e}")
            return {"CANCELLED"}


class HS2_OT_load_vmd_morphs(bpy.types.Operator, ImportHelper):
    """仅当表情与动作拆成两个 VMD 时使用，叠加独立表情/口型 VMD"""
    bl_idname = "hs2_importer.load_vmd_morphs"
    bl_label = "叠加独立表情 VMD"
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".vmd"
    filter_glob: StringProperty(default="*.vmd", options={"HIDDEN"})

    frame_offset: IntProperty(name="起始帧偏移", default=1, min=0, max=100000)
    expression_strength: FloatProperty(name="表情/口型柔和度", default=0.52, min=0.0, max=1.0)
    replace_existing: BoolProperty(name="替换已有表情轨道", default=True)

    def execute(self, context):
        arm = _find_active_hs2_armature(context)
        if arm is None:
            self.report({"WARNING"}, "未找到 HS2 角色骨架")
            return {"CANCELLED"}
        try:
            res = vmd_dance.load_vmd_morphs_only(
                context=context,
                hs2_arm=arm,
                vmd_path=self.filepath,
                frame_offset=self.frame_offset,
                replace_existing=self.replace_existing,
                expression_strength=self.expression_strength,
            )
            self.report({"INFO"}, f"独立表情 VMD 加载完成 ({res['elapsed']:.2f}s): 匹配 {res['matched_morphs']} 个表情通道")
            return {"FINISHED"}
        except Exception as e:
            self.report({"ERROR"}, f"表情 VMD 加载失败: {e}")
            return {"CANCELLED"}


class HS2_OT_setup_dance_stage(bpy.types.Operator):
    """一键搭建明亮舞蹈练习室舞台与环绕人像柔光（解决跳舞转身时面部偏暗/发黑）"""
    bl_idname = "hs2_importer.setup_dance_stage"
    bl_label = "一键搭建练习室舞台灯光"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        vmd_dance.setup_dance_practice_room(context)
        self.report({"INFO"}, "已搭建明亮练习室（原木地板 + 镜面背墙 + 全向面部柔光，跳舞转身面部依然通透红润）")
        return {"FINISHED"}


class HS2_OT_load_vmd_camera(bpy.types.Operator, ImportHelper):
    """加载 MMD / HS2 运镜镜头 VMD（含焦段、运镜曲线与 1 帧硬切）"""
    bl_idname = "hs2_importer.load_vmd_camera"
    bl_label = "加载 VMD 运镜镜头 (.vmd)"
    bl_options = {"REGISTER", "UNDO"}

    filename_ext = ".vmd"
    filter_glob: StringProperty(default="*.vmd", options={"HIDDEN"})

    camera_scale: FloatProperty(
        name="镜头缩放 (0 = 跟随角色比例)",
        description="0 时自动跟随已加载舞蹈的缩放比例，确保镜头构图与角色高度精准对齐",
        default=0.0,
        min=0.0,
        max=1.0,
        precision=4,
    )
    height_offset: FloatProperty(
        name="镜头高度微调 Z (米)",
        description="若角色偏高或偏矮，可微调镜头整体上下偏移",
        default=0.0,
        min=-1.0,
        max=1.0,
    )
    frame_offset: IntProperty(name="起始帧偏移", default=1, min=0, max=100000)
    set_active_camera: BoolProperty(name="自动设为当前渲染相机", default=True)

    def execute(self, context):
        arm = _find_active_hs2_armature(context)
        try:
            res = vmd_dance.load_vmd_camera(
                context=context,
                vmd_path=self.filepath,
                camera_scale=self.camera_scale,
                height_offset=self.height_offset,
                frame_offset=self.frame_offset,
                set_active_camera=self.set_active_camera,
                hs2_arm=arm,
            )
            self.report(
                {"INFO"},
                f"VMD 运镜加载完成 ({res['elapsed']:.2f}s): {res['cam_keys']} 个镜头关键帧, 共 {res['max_frame']} 帧",
            )
            return {"FINISHED"}
        except Exception as e:
            self.report({"ERROR"}, f"VMD 运镜加载失败: {e}")
            return {"CANCELLED"}


class HS2_OT_load_vmd_audio(bpy.types.Operator, ImportHelper):
    """加载舞蹈伴奏音乐到时间轴（自动开启音频同步播放）"""
    bl_idname = "hs2_importer.load_vmd_audio"
    bl_label = "加载伴奏音乐 (.mp3/.wav)"
    bl_options = {"REGISTER", "UNDO"}

    filter_glob: StringProperty(default="*.mp3;*.wav;*.ogg;*.flac;*.m4a", options={"HIDDEN"})
    frame_start: IntProperty(name="音乐起始帧", default=1, min=1, max=100000)

    def execute(self, context):
        try:
            res = vmd_dance.load_vmd_audio(context, self.filepath, frame_start=self.frame_start)
            self.report({"INFO"}, f"已加载舞蹈音乐至时间轴（音频同步已开启，约 {res['duration_frames']} 帧）")
            return {"FINISHED"}
        except Exception as e:
            self.report({"ERROR"}, f"音乐加载失败: {e}")
            return {"CANCELLED"}


class HS2_OT_view_vmd_camera(bpy.types.Operator):
    """一键切换 3D 视口到 VMD 运镜相机视角"""
    bl_idname = "hs2_importer.view_vmd_camera"
    bl_label = "切换至运镜相机视角"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        cam = bpy.data.objects.get("HS2_VMD_Camera")
        if cam is None:
            self.report({"WARNING"}, "尚未加载 VMD 运镜相机")
            return {"CANCELLED"}
        context.scene.camera = cam
        for area in context.screen.areas:
            if area.type == "VIEW_3D":
                for sp in area.spaces:
                    if sp.type == "VIEW_3D":
                        sp.region_3d.view_perspective = "CAMERA"
        self.report({"INFO"}, "已切换至 HS2_VMD_Camera 运镜视角（按空格即可播放跳舞！）")
        return {"FINISHED"}


class HS2_OT_clear_vmd_dance(bpy.types.Operator):
    """清除当前 VMD 舞蹈绑定，并一键恢复 HS2 导出姿势"""
    bl_idname = "hs2_importer.clear_vmd_dance"
    bl_label = "清除舞蹈并恢复 HS2 姿势"
    bl_options = {"REGISTER", "UNDO"}

    remove_camera: BoolProperty(name="同时删除运镜相机", default=False)

    def execute(self, context):
        arm = _find_active_hs2_armature(context)
        if arm is None:
            self.report({"WARNING"}, "未找到 HS2 角色骨架")
            return {"CANCELLED"}
        vmd_dance.clear_vmd_dance(context, arm, remove_camera=self.remove_camera)
        self.report({"INFO"}, f"已清除 {arm.name} 的 VMD 舞蹈绑定并恢复 HS2 姿势")
        return {"FINISHED"}


class VIEW3D_PT_hs2_importer(bpy.types.Panel):
    bl_label = "HS22Blender 导入工具"
    bl_idname = "VIEW3D_PT_hs2_importer"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "HS2 Import"

    def draw(self, context):
        layout = self.layout
        box = layout.box()
        box.label(text="一键导入 HS2 / StudioNEOV2 人物", icon="IMPORT")
        box.operator(IMPORT_OT_hs2_character.bl_idname, text="选择 manifest.json 导入人物", icon="FILE_FOLDER")

        arm = _find_active_hs2_armature(context)

        # VMD Dance & Camera Section (HS2 Practice Room Parity!)
        dbox = layout.box()
        dbox.label(text="VMD 舞蹈与运镜 (HS2 练习室同款)", icon="ACTION")
        dcol = dbox.column(align=True)
        dcol.enabled = arm is not None
        dcol.operator(HS2_OT_load_vmd_dance.bl_idname, text="1. 加载舞蹈 VMD (动作+表情)", icon="POSE_HLT")
        dbox.operator(HS2_OT_load_vmd_camera.bl_idname, text="2. 加载运镜 VMD (镜头)", icon="CAMERA_DATA")
        dbox.operator(HS2_OT_load_vmd_audio.bl_idname, text="3. 加载伴奏音乐 (.mp3/.wav)", icon="SOUND")
        dbox.operator(HS2_OT_setup_dance_stage.bl_idname, text="一键搭建练习室舞台灯光", icon="LIGHT_SUN")
        row_cam = dbox.row(align=True)
        row_cam.operator(HS2_OT_view_vmd_camera.bl_idname, text="运镜视角", icon="VIEW_CAMERA")
        sub_clr = row_cam.row(align=True)
        sub_clr.enabled = arm is not None
        sub_clr.operator(HS2_OT_clear_vmd_dance.bl_idname, text="清除舞蹈", icon="TRASH")
        sub_opt = dbox.row(align=True)
        sub_opt.enabled = arm is not None
        sub_opt.operator(HS2_OT_load_vmd_morphs.bl_idname, text="叠加独立表情 VMD (分轨可选)", icon="SHAPEKEY_DATA")

        pbox = layout.box()
        pbox.label(text="姿态与比例控制", icon="ARMATURE_DATA")
        col = pbox.column(align=True)
        col.enabled = arm is not None
        col.operator(HS2_OT_restore_export_pose.bl_idname, icon="LOOP_BACK")
        col.operator(HS2_OT_reset_pose_keep_proportions.bl_idname, icon="POSE_HLT")
        col.operator(HS2_OT_reset_full_bind_pose.bl_idname, icon="OUTLINER_OB_ARMATURE")

        head = _find_active_hs2_head(context, arm)
        if head is not None and head.data.shape_keys:
            fbox = layout.box()
            fbox.label(text="眨眼与常用表情 (眼皮+睫毛同步)", icon="HIDE_OFF")
            kbs = head.data.shape_keys.key_blocks
            quick_keys = [
                ("head.e01_close", "双眼眨眼 (Blink)"),
                ("head.e03_close_L", "左眼闭合"),
                ("head.e02_close_R", "右眼闭合"),
                ("head.e04_warai", "笑眼 (Smile Eyes)"),
                ("head.e12_wink_half", "半眯眼"),
                ("head.k01_warai1", "微笑嘴型"),
                ("head.k09_open1", "张嘴 (Open)"),
            ]
            for kname, label in quick_keys:
                kb = kbs.get(kname)
                if kb is not None:
                    fbox.prop(kb, "value", text=label, slider=True)
            fbox.operator(HS2_OT_insert_natural_blink.bl_idname, icon="KEY_HLT")

        rbox = layout.box()
        rbox.label(text="渲染优化 (Blender 5.1)", icon="SHADING_RENDERED")
        rbox.operator(HS2_OT_setup_cinema_lighting.bl_idname, icon="LIGHT_AREA")
        rbox.operator(HS2_OT_optimize_render_settings.bl_idname, icon="COLOR")


def _menu_func_import(self, context):
    self.layout.operator(IMPORT_OT_hs2_character.bl_idname, text="HS2 Character Bundle (manifest.json)")


CLASSES = (
    IMPORT_OT_hs2_character,
    HS2_OT_load_vmd_dance,
    HS2_OT_load_vmd_morphs,
    HS2_OT_load_vmd_camera,
    HS2_OT_load_vmd_audio,
    HS2_OT_setup_dance_stage,
    HS2_OT_view_vmd_camera,
    HS2_OT_clear_vmd_dance,
    HS2_OT_restore_export_pose,
    HS2_OT_reset_pose_keep_proportions,
    HS2_OT_reset_full_bind_pose,
    HS2_OT_optimize_render_settings,
    HS2_OT_insert_natural_blink,
    HS2_OT_setup_cinema_lighting,
    VIEW3D_PT_hs2_importer,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.TOPBAR_MT_file_import.append(_menu_func_import)


def unregister():
    bpy.types.TOPBAR_MT_file_import.remove(_menu_func_import)
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
