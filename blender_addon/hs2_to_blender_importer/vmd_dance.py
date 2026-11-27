"""
HS22Blender VMD Dance, Camera, Facial Morph, Practice Room & Audio Engine (v1.2)
================================================================================
Brings HS2 Studio (VMDPlayPlugin / 练习室) workflow directly into Blender 4.2 / 5.1+:
  - Exact vmdlib.py right-multiplied A-Pose calibration (q_final = q_vmd @ q_apose)
    so upper arms, elbows, wrists & fingers move in pure MMD axes with zero tilt!
  - Exact quaternion inverse cancellation for 腰キャンセル & 肩C
  - Native Blender Foot & Toe IK with knee hinge limits + ankle roll tracking
  - Natural, sweet facial expression & lip-sync mapping (with per-frame mouth clamping,
    softness factor, eye-gaze clamping, and e00_defo inverse driver so eyelashes never detach!)
  - Full MMD Camera (.vmd) rig with vertical FOV, Bezier curves & razor-sharp 1-frame cuts
  - One-click bright Dance Practice Room (练习室) stage & wrap-around beauty lighting
    so the dancer's face stays radiant and evenly lit from every angle!
"""

import json
import math
import os
import struct
import time

import bpy
from mathutils import Euler, Matrix, Quaternion, Vector


# ==============================================================================
# 1. Pure-Python VMD Binary Parser
# ==============================================================================

def _decode_sjis(raw_bytes):
    idx = raw_bytes.find(b"\x00")
    if idx >= 0:
        raw_bytes = raw_bytes[:idx]
    for enc in ("cp932", "shift_jis"):
        try:
            return raw_bytes.decode(enc)
        except Exception:
            pass
    return raw_bytes.decode("shift_jis", errors="replace")


def parse_vmd(filepath):
    """Parse Vocaloid Motion Data (.vmd) binary file (v1 & v2)."""
    with open(filepath, "rb") as f:
        data = f.read()

    if len(data) < 44 or not data[:20].startswith(b"Vocaloid Motion Data"):
        raise ValueError("不是有效的 VMD 文件（缺少 Vocaloid Motion Data 文件头）。")

    header = data[:30].split(b"\x00", 1)[0].decode("ascii", errors="ignore")
    if "0002" in header:
        model_name = _decode_sjis(data[30:50])
        off = 50
    else:
        model_name = _decode_sjis(data[30:40])
        off = 40

    max_frame = 0
    bone_frames = {}
    morph_frames = {}
    camera_frames = []
    ik_frames = []

    # 1) Bone keyframes (111 bytes each)
    if off + 4 <= len(data):
        bone_cnt, = struct.unpack_from("<I", data, off)
        off += 4
        for _ in range(bone_cnt):
            if off + 111 > len(data):
                break
            bname = _decode_sjis(data[off : off + 15])
            frame, px, py, pz, qx, qy, qz, qw = struct.unpack_from("<Ifffffff", data, off + 15)
            interp = data[off + 47 : off + 111]
            off += 111
            if frame > max_frame:
                max_frame = frame
            bone_frames.setdefault(bname, []).append((frame, (px, py, pz), (qx, qy, qz, qw), interp))

    for bname, flist in bone_frames.items():
        flist.sort(key=lambda x: x[0])
        dedup = []
        for item in flist:
            if dedup and dedup[-1][0] == item[0]:
                dedup[-1] = item
            else:
                dedup.append(item)
        bone_frames[bname] = dedup

    # 2) Morph / Facial keyframes (23 bytes each)
    if off + 4 <= len(data):
        morph_cnt, = struct.unpack_from("<I", data, off)
        off += 4
        for _ in range(morph_cnt):
            if off + 23 > len(data):
                break
            mname = _decode_sjis(data[off : off + 15])
            frame, weight = struct.unpack_from("<If", data, off + 15)
            off += 23
            if frame > max_frame:
                max_frame = frame
            morph_frames.setdefault(mname, []).append((frame, weight))

    for mname, flist in morph_frames.items():
        flist.sort(key=lambda x: x[0])
        dedup = []
        for item in flist:
            if dedup and dedup[-1][0] == item[0]:
                dedup[-1] = item
            else:
                dedup.append(item)
        morph_frames[mname] = dedup

    # 3) Camera keyframes (61 bytes each)
    if off + 4 <= len(data):
        cam_cnt, = struct.unpack_from("<I", data, off)
        off += 4
        for _ in range(cam_cnt):
            if off + 61 > len(data):
                break
            frame, dist, px, py, pz, rx, ry, rz = struct.unpack_from("<Ifffffff", data, off)
            interp = data[off + 32 : off + 56]
            fov, ortho = struct.unpack_from("<IB", data, off + 56)
            off += 61
            if frame > max_frame:
                max_frame = frame
            camera_frames.append((frame, dist, (px, py, pz), (rx, ry, rz), interp, float(fov), bool(ortho)))

    camera_frames.sort(key=lambda x: x[0])
    if camera_frames:
        dedup_cam = []
        for item in camera_frames:
            if dedup_cam and dedup_cam[-1][0] == item[0]:
                dedup_cam[-1] = item
            else:
                dedup_cam.append(item)
        camera_frames = dedup_cam

    # 4) Light & Self-shadow — skip
    if off + 4 <= len(data):
        light_cnt, = struct.unpack_from("<I", data, off)
        off += 4 + light_cnt * 28
    if off + 4 <= len(data):
        shadow_cnt, = struct.unpack_from("<I", data, off)
        off += 4 + shadow_cnt * 9

    # 5) Show / IK keyframes
    if off + 4 <= len(data):
        ik_cnt, = struct.unpack_from("<I", data, off)
        off += 4
        for _ in range(ik_cnt):
            if off + 9 > len(data):
                break
            frame, visible, n_ik = struct.unpack_from("<IBI", data, off)
            off += 9
            ik_map = {}
            for _ in range(n_ik):
                if off + 21 > len(data):
                    break
                ik_name = _decode_sjis(data[off : off + 20])
                ik_on = bool(data[off + 20])
                off += 21
                ik_map[ik_name] = ik_on
            if frame > max_frame:
                max_frame = frame
            ik_frames.append((frame, bool(visible), ik_map))
    ik_frames.sort(key=lambda x: x[0])

    return {
        "model_name": model_name,
        "bone_frames": bone_frames,
        "morph_frames": morph_frames,
        "camera_frames": camera_frames,
        "ik_frames": ik_frames,
        "max_frame": max_frame,
    }


# ==============================================================================
# 2. Blender 4.2 / 5.1 Universal Action & F-Curve Writer
# ==============================================================================

def _get_action_fcurves(id_data, action_name, replace=True):
    ad = id_data.animation_data
    if ad is None:
        ad = id_data.animation_data_create()

    if not replace and ad.action is not None:
        action = ad.action
    else:
        action = bpy.data.actions.new(name=action_name)
        ad.action = action

    if hasattr(action, "layers"):
        id_type = getattr(id_data, "id_type", "OBJECT")
        slot = ad.action_slot
        if slot is None or slot.id_data != action:
            slot = None
            for s in action.slots:
                if s.target_id_type == id_type:
                    slot = s
                    break
            if slot is None:
                slot = action.slots.new(id_type=id_type, name=id_data.name)
            ad.action_slot = slot

        layer = action.layers.new(name="VMD_Layer") if len(action.layers) == 0 else action.layers[0]
        strip = layer.strips.new(type="KEYFRAME") if len(layer.strips) == 0 else layer.strips[0]
        cb = strip.channelbag(slot, ensure=True)
        return action, cb.fcurves

    return action, action.fcurves


def _find_or_new_fcurve(fcurves, data_path, index=0):
    fc = fcurves.find(data_path, index=index)
    if fc is not None:
        fcurves.remove(fc)
    return fcurves.new(data_path=data_path, index=index)


def _write_fcurve(fcurves, data_path, index, frames, values, bezier_list=None, constant_on_1frame=False):
    n = len(frames)
    if n == 0:
        return None
    fc = _find_or_new_fcurve(fcurves, data_path, index=index)
    fc.keyframe_points.add(n)
    co = [0.0] * (2 * n)
    for i in range(n):
        co[2 * i] = float(frames[i])
        co[2 * i + 1] = float(values[i])
    fc.keyframe_points.foreach_set("co", co)

    kps = fc.keyframe_points
    if bezier_list is None:
        for i in range(n):
            kps[i].interpolation = "LINEAR"
        fc.update()
        return fc

    for i in range(n):
        kp = kps[i]
        kp.interpolation = "BEZIER"
        kp.handle_left_type = "FREE"
        kp.handle_right_type = "FREE"

    for i in range(n - 1):
        f0 = float(frames[i])
        f1 = float(frames[i + 1])
        v0 = float(values[i])
        v1 = float(values[i + 1])
        df = f1 - f0
        dv = v1 - v0

        if constant_on_1frame and df <= 1.0001:
            kps[i].interpolation = "CONSTANT"
            continue

        x1, y1, x2, y2 = bezier_list[i + 1]
        kps[i].handle_right = (f0 + df * x1, v0 + dv * y1)
        kps[i + 1].handle_left = (f0 + df * x2, v0 + dv * y2)

    if n >= 1:
        kps[0].handle_left = (float(frames[0]) - 1.0, float(values[0]))
        kps[-1].handle_right = (float(frames[-1]) + 1.0, float(values[-1]))

    fc.update()
    return fc


def _bone_bezier_tuple(interp64, ch_idx):
    if not interp64 or len(interp64) < 16:
        return (0.157, 0.157, 0.843, 0.843)
    x1 = interp64[ch_idx] / 127.0
    y1 = interp64[ch_idx + 4] / 127.0
    x2 = interp64[ch_idx + 8] / 127.0
    y2 = interp64[ch_idx + 12] / 127.0
    if x1 == 0.0 and y1 == 0.0 and x2 == 0.0 and y2 == 0.0:
        return (0.157, 0.157, 0.843, 0.843)
    return (x1, y1, x2, y2)


def _cam_bezier_tuple(interp24, ch_idx):
    if not interp24 or len(interp24) < 24:
        return (0.157, 0.157, 0.843, 0.843)
    base = ch_idx * 4
    x1 = interp24[base] / 127.0
    x2 = interp24[base + 1] / 127.0
    y1 = interp24[base + 2] / 127.0
    y2 = interp24[base + 3] / 127.0
    if x1 == 0.0 and y1 == 0.0 and x2 == 0.0 and y2 == 0.0:
        return (0.157, 0.157, 0.843, 0.843)
    return (x1, y1, x2, y2)


# ==============================================================================
# 3. Coordinate Conversion (MMD LH -> HS2 Blender RH)
# ==============================================================================

def vmd_pos_to_blender(pos3, scale):
    return Vector((pos3[0] * scale, pos3[2] * scale, pos3[1] * scale))


def vmd_quat_to_blender(q4):
    qx, qy, qz, qw = q4
    q = Quaternion((qw, -qx, -qz, -qy))
    if q.magnitude < 1e-6:
        return Quaternion((1.0, 0.0, 0.0, 0.0))
    return q.normalized()


def _scale_and_clamp_quat(q, scale_fac=1.0, max_deg=180.0):
    axis, angle = q.to_axis_angle()
    if angle > math.pi:
        angle -= 2.0 * math.pi
    angle *= scale_fac
    lim = math.radians(max_deg)
    angle = max(-lim, min(lim, angle))
    return Quaternion(axis, angle).normalized()


# ==============================================================================
# 4. Natural HS2 <-> MMD/VMD Morph Mapping (Sweet & Natural, Zero Horror Face!)
# ==============================================================================
# Format: mmd_name -> (category, [(mesh_hint, sk_suffix, base_weight), ...])
# Categories:
#   "eye_blink": kept crisp (0.95) for clean natural blinking & wink
#   "eye_expr":  gentle smiling / half-lid (0.65)
#   "eye_wide":  capped softly (0.22) so eyes never stare creepily wide!
#   "mouth":     scaled by expression_strength (default 0.50) & per-frame total clamped <= 0.55!
#   "brow":      scaled by expression_strength * 0.85 for subtle natural brows

VMD_MORPH_TO_HS2 = {
    # Eyebrows (眉)
    "真面目": ("brow", [("head", "g03_ikari1", 0.55)]),
    "困る": ("brow", [("head", "g06_kanasimi2", 0.55)]),
    "怒り": ("brow", [("head", "g04_ikari2", 0.50)]),
    "にこり": ("brow", [("head", "g02_warai2", 0.65)]),
    "上": ("brow", [("head", "g08_up", 0.50)]),
    "下": ("brow", [("head", "g07_damage", 0.45)]),
    # Eyes (目) — crisp blinking, sweet smile eyes, soft cap on wide-eye
    "まばたき": ("eye_blink", [("head", "e01_close", 0.96)]),
    "ウィンク": ("eye_blink", [("head", "e03_close_L", 0.95)]),
    "ウィンク右": ("eye_blink", [("head", "e02_close_R", 0.95)]),
    "ウィンク２": ("eye_blink", [("head", "e10_wink_L", 0.85)]),
    "ｳｨﾝｸ２右": ("eye_blink", [("head", "e09_wink_R", 0.85)]),
    "ウィンク２右": ("eye_blink", [("head", "e09_wink_R", 0.85)]),
    "まば左": ("eye_blink", [("head", "e03_close_L", 0.95)]),
    "まば右": ("eye_blink", [("head", "e02_close_R", 0.95)]),
    "笑い": ("eye_expr", [("head", "e04_warai", 0.68)]),
    "笑い目": ("eye_expr", [("head", "e11_wink_cl", 0.62)]),
    "なごみ": ("eye_expr", [("head", "e04_warai", 0.55)]),
    "じと目": ("eye_expr", [("head", "e12_wink_half", 0.55)]),
    "ｷﾘｯ": ("eye_expr", [("head", "e13_ikari", 0.45)]),
    "びっくり": ("eye_wide", [("head", "e08_odoroki", 0.22)]),
    "驚き": ("eye_wide", [("head", "e08_odoroki", 0.22)]),
    "見開き": ("eye_wide", [("head", "e08_odoroki", 0.20)]),
    # Mouth (口) — natural singing & gentle smile (no wide screaming jaw!)
    "あ": ("mouth", [("head", "k18_a", 0.85), ("tooth", "k02_open1", 0.45), ("tang", "k02_open1", 0.30)]),
    "あ２": ("mouth", [("head", "k18_a", 0.90), ("tooth", "k02_open1", 0.50), ("tang", "k02_open1", 0.35)]),
    "ああ": ("mouth", [("head", "k18_a", 0.90), ("tooth", "k02_open1", 0.50), ("tang", "k02_open1", 0.35)]),
    "い": ("mouth", [("head", "k19_i", 0.75)]),
    "いい": ("mouth", [("head", "k19_i", 0.70), ("head", "k01_warai1", 0.40)]),
    "う": ("mouth", [("head", "k20_u", 0.75)]),
    "え": ("mouth", [("head", "k21_e", 0.75), ("tooth", "k02_open1", 0.30)]),
    "お": ("mouth", [("head", "k22_o", 0.75), ("tooth", "k01_open0", 0.45)]),
    "わ": ("mouth", [("head", "k01_warai1_op", 0.72), ("tooth", "k02_open1", 0.45)]),
    "ワ": ("mouth", [("head", "k01_warai1_op", 0.72), ("tooth", "k02_open1", 0.45)]),
    "ん": ("mouth", [("head", "k03_kanasimi", 0.45)]),
    "にやり": ("mouth", [("head", "k01_warai1", 0.78)]),
    "にやり２": ("mouth", [("head", "k01_warai1", 0.70), ("head", "k08_leftup", 0.45)]),
    "にっこり": ("mouth", [("head", "k01_warai1", 0.82), ("head", "k07_rightup", 0.40), ("head", "k08_leftup", 0.40)]),
    "口わらい": ("mouth", [("head", "k01_warai1_op", 0.68), ("tooth", "k02_open1", 0.25)]),
    "口わらい2": ("mouth", [("head", "k01_warai1_op", 0.75), ("tooth", "k02_open1", 0.40)]),
    "口角上げ": ("mouth", [("head", "k07_rightup", 0.55), ("head", "k08_leftup", 0.55)]),
    "口角下げ": ("mouth", [("head", "k04_ikari", 0.45)]),
    "ω": ("mouth", [("head", "k05_fukure", 0.45)]),
    "▲": ("mouth", [("head", "k09_open1", 0.55)]),
    "∧": ("mouth", [("head", "k04_ikari", 0.40)]),
}

_EYE_MORPH_SUFFIXES = (
    "e01_close", "e02_close_R", "e03_close_L", "e04_warai", "e04_warai_cl",
    "e05_damage", "e06_damage_R", "e07_damage_L", "e08_odoroki",
    "e09_wink_R", "e10_wink_L", "e11_wink_cl", "e12_wink_half", "e13_ikari", "e14_ikari_cl",
)


# ==============================================================================
# 5. HS2 VMD Control Armature Builder + Exact vmdlib Right-Multiplied A-Pose
# ==============================================================================

VMD_CONSTRAINT_PREFIX = "HS2_VMD_"

VMD_TO_HS2_BONE_MAP = [
    ("体の重心", "cf_J_Hips"),
    ("下半身", "cf_J_Kosi01"),
    ("上半身", "cf_J_Spine01"),
    ("上半身2", "cf_J_Spine02"),
    ("上半身3", "cf_J_Spine03"),
    ("首", "cf_J_Neck"),
    ("頭", "cf_J_Head"),
    # Left Arm
    ("左肩", "cf_J_Shoulder_L"),
    ("左腕捩", "cf_J_ArmUp00_L"),
    ("左手捩", "cf_J_ArmLow01_L"),
    ("左手首", "cf_J_Hand_L"),
    # Right Arm
    ("右肩", "cf_J_Shoulder_R"),
    ("右腕捩", "cf_J_ArmUp00_R"),
    ("右手捩", "cf_J_ArmLow01_R"),
    ("右手首", "cf_J_Hand_R"),
    # Left Leg
    ("左足D", "cf_J_LegUp00_L"),
    ("左ひざD", "cf_J_LegLow01_L"),
    ("左足首D", "cf_J_Foot01_L"),
    ("左足先EX", "cf_J_Toes01_L"),
    # Right Leg
    ("右足D", "cf_J_LegUp00_R"),
    ("右ひざD", "cf_J_LegLow01_R"),
    ("右足首D", "cf_J_Foot01_R"),
    ("右足先EX", "cf_J_Toes01_R"),
    # Left Fingers (Eyes keep natural HS2 forward gaze so characters never roll eyes upward!)
    ("左親指０", "cf_J_Hand_Thumb01_L"),
    ("左親指１", "cf_J_Hand_Thumb02_L"),
    ("左親指２", "cf_J_Hand_Thumb03_L"),
    ("左人指１", "cf_J_Hand_Index01_L"),
    ("左人指２", "cf_J_Hand_Index02_L"),
    ("左人指３", "cf_J_Hand_Index03_L"),
    ("左中指１", "cf_J_Hand_Middle01_L"),
    ("左中指２", "cf_J_Hand_Middle02_L"),
    ("左中指３", "cf_J_Hand_Middle03_L"),
    ("左薬指１", "cf_J_Hand_Ring01_L"),
    ("左薬指２", "cf_J_Hand_Ring02_L"),
    ("左薬指３", "cf_J_Hand_Ring03_L"),
    ("左小指１", "cf_J_Hand_Little01_L"),
    ("左小指２", "cf_J_Hand_Little02_L"),
    ("左小指３", "cf_J_Hand_Little03_L"),
    # Right Fingers
    ("右親指０", "cf_J_Hand_Thumb01_R"),
    ("右親指１", "cf_J_Hand_Thumb02_R"),
    ("右親指２", "cf_J_Hand_Thumb03_R"),
    ("右人指１", "cf_J_Hand_Index01_R"),
    ("右人指２", "cf_J_Hand_Index02_R"),
    ("右人指３", "cf_J_Hand_Index03_R"),
    ("右中指１", "cf_J_Hand_Middle01_R"),
    ("右中指２", "cf_J_Hand_Middle02_R"),
    ("右中指３", "cf_J_Hand_Middle03_R"),
    ("右薬指１", "cf_J_Hand_Ring01_R"),
    ("右薬指２", "cf_J_Hand_Ring02_R"),
    ("右薬指３", "cf_J_Hand_Ring03_R"),
    ("右小指１", "cf_J_Hand_Little01_R"),
    ("右小指２", "cf_J_Hand_Little02_R"),
    ("右小指３", "cf_J_Hand_Little03_R"),
]

_VMD_DRIVEN_ROT_BONES = {hs2_bn for _, hs2_bn in VMD_TO_HS2_BONE_MAP} | {
    "cf_J_Root", "cf_J_Kosi02",
    "cf_J_ShoulderIK_L", "cf_J_ShoulderIK_R",
    "cf_J_LegLowRoll_L", "cf_J_LegLowRoll_R",
    "cf_J_Foot02_L", "cf_J_Foot02_R",
}
_VMD_CLEAR_LOC_BONES = {
    "cf_J_Root", "cf_J_Hips", "cf_J_Kosi01", "cf_J_Kosi02",
    "cf_J_Spine01", "cf_J_Spine02", "cf_J_Spine03", "cf_J_Neck",
    "cf_J_ShoulderIK_L", "cf_J_ShoulderIK_R",
    "cf_J_Shoulder_L", "cf_J_Shoulder_R",
    "cf_J_ArmUp00_L", "cf_J_ArmUp00_R",
    "cf_J_ArmLow01_L", "cf_J_ArmLow01_R",
    "cf_J_Hand_L", "cf_J_Hand_R",
    "cf_J_LegUp00_L", "cf_J_LegUp00_R",
    "cf_J_LegLow01_L", "cf_J_LegLow01_R",
    "cf_J_LegLowRoll_L", "cf_J_LegLowRoll_R",
    "cf_J_Foot01_L", "cf_J_Foot01_R",
    "cf_J_Foot02_L", "cf_J_Foot02_R",
    "cf_J_Toes01_L", "cf_J_Toes01_R",
}


def _reset_hs2_pose_keep_proportions(hs2_arm):
    """Reset ONLY VMD-driven animation rotations while 100% preserving all face, eye, look,
    hair, breast, clothing & ABMX _s proportion offsets/scales."""
    raw = hs2_arm.get("hs2_pose_basis_json", "{}")
    data = json.loads(raw) if raw else {}
    id_quat = Quaternion((1.0, 0.0, 0.0, 0.0))
    for pb in hs2_arm.pose.bones:
        bname = pb.name
        flat16 = data.get(bname)
        if flat16 is None:
            pb.matrix_basis = Matrix.Identity(4)
            continue
        m = Matrix((flat16[0:4], flat16[4:8], flat16[8:12], flat16[12:16]))
        loc, rot, scale = m.decompose()
        final_rot = id_quat if (bname in _VMD_DRIVEN_ROT_BONES) else rot
        final_loc = Vector((0.0, 0.0, 0.0)) if (bname in _VMD_CLEAR_LOC_BONES) else loc
        pb.matrix_basis = Matrix.LocRotScale(final_loc, final_rot, scale)


def _clear_vmd_constraints_on_hs2(hs2_arm):
    for pb in hs2_arm.pose.bones:
        for con in list(pb.constraints):
            if con.name.startswith(VMD_CONSTRAINT_PREFIX):
                pb.constraints.remove(con)


def _compute_character_metrics(context, hs2_arm):
    deps = context.evaluated_depsgraph_get()
    arm_eval = hs2_arm.evaluated_get(deps)
    mw = arm_eval.matrix_world

    def bpos(name, fallback=Vector((0.0, 0.0, 0.0))):
        pb = arm_eval.pose.bones.get(name)
        if pb is not None:
            return (mw @ pb.matrix).to_translation()
        b = hs2_arm.data.bones.get(name)
        if b is not None:
            return mw @ b.head_local
        return fallback.copy()

    min_z = 1e9
    max_z = -1e9
    for o in context.scene.objects:
        if o.type == "MESH" and o.parent == hs2_arm and not o.hide_viewport and not o.hide_render:
            cat = o.get("hs2_category", "")
            # Measure body/face/clothes bounds (skip tall bunny ears / floating accessories for height calc!)
            if cat in ("body", "face", "clothing"):
                eo = o.evaluated_get(deps)
                for c in eo.bound_box:
                    w = eo.matrix_world @ Vector(c)
                    if w.z < min_z:
                        min_z = w.z
                    if w.z > max_z:
                        max_z = w.z

    if min_z > 1e8:
        min_z = 0.0
        max_z = 1.65

    hips_p = bpos("cf_J_Hips", Vector((0.0, 0.0, 0.95)))
    foot_l = bpos("cf_J_Foot01_L", Vector((0.08, 0.0, 0.09)))
    foot_r = bpos("cf_J_Foot01_R", Vector((-0.08, 0.0, 0.09)))
    leg_h = max(0.45, hips_p.z - 0.5 * (foot_l.z + foot_r.z))

    # Match HS2 Studio vmdlib_neov2.ini AxisScale = 0.832 (0.0832 m/unit at standard 1.60m height)
    auto_vmd_scale = max(0.072, min(0.095, leg_h / 12.2))
    return {
        "bpos": bpos,
        "min_z": min_z,
        "max_z": max_z,
        "height": max(0.5, max_z - min_z),
        "leg_h": leg_h,
        "auto_scale": auto_vmd_scale,
    }


def _find_vmd_rig_for_hs2(context, hs2_arm):
    vmd_name = hs2_arm.get("hs2_vmd_rig_name", "")
    if vmd_name:
        obj = bpy.data.objects.get(vmd_name)
        if obj is not None and obj.type == "ARMATURE":
            return obj
    for o in context.scene.objects:
        if o.type == "ARMATURE" and o.get("hs2_vmd_target_arm") == hs2_arm.name:
            return o
    return None


def build_or_get_vmd_rig(context, hs2_arm, floor_offset_z=0.0):
    """Build clean MMD/VMD Control Armature (pure Identity rest axes matching vmdlib.py)."""
    _clear_vmd_constraints_on_hs2(hs2_arm)
    _reset_hs2_pose_keep_proportions(hs2_arm)
    context.view_layer.update()

    metrics = _compute_character_metrics(context, hs2_arm)
    bpos = metrics["bpos"]
    ground_shift = Vector((0.0, 0.0, -metrics["min_z"] + floor_offset_z))

    def jpos(name, fallback=Vector((0.0, 0.0, 0.0))):
        return bpos(name, fallback) + ground_shift

    old_rig = _find_vmd_rig_for_hs2(context, hs2_arm)
    if old_rig is not None:
        old_data = old_rig.data
        bpy.data.objects.remove(old_rig, do_unlink=True)
        if old_data.users == 0:
            bpy.data.armatures.remove(old_data)

    rig_col = hs2_arm.users_collection[0] if hs2_arm.users_collection else context.scene.collection
    chara_name = hs2_arm.get("hs2_character_name") or hs2_arm.name
    vmd_arm_data = bpy.data.armatures.new(f"{chara_name}_VMD_Armature")
    vmd_arm_data.display_type = "WIRE"
    vmd_arm = bpy.data.objects.new(f"{chara_name}_VMD_Rig", vmd_arm_data)
    rig_col.objects.link(vmd_arm)
    vmd_arm["hs2_vmd_target_arm"] = hs2_arm.name
    vmd_arm["hs2_vmd_auto_scale"] = float(metrics["auto_scale"])
    vmd_arm["hs2_vmd_ground_shift_z"] = float(ground_shift.z)
    hs2_arm["hs2_vmd_rig_name"] = vmd_arm.name

    prev_active = context.view_layer.objects.active
    context.view_layer.objects.active = vmd_arm
    bpy.ops.object.mode_set(mode="EDIT")

    eb_map = {}

    def add_id_bone(name, head_pos, parent_name=None, length=0.045):
        eb = vmd_arm_data.edit_bones.new(name)
        eb.head = head_pos
        eb.tail = head_pos + Vector((0.0, length, 0.0))
        eb.matrix = Matrix.Translation(head_pos)
        eb.length = length
        if parent_name and parent_name in eb_map:
            eb.parent = eb_map[parent_name]
            eb.use_connect = False
        eb_map[name] = eb
        return eb

    def add_oriented_bone(name, head_pos, tail_pos, parent_name=None, connect=False):
        eb = vmd_arm_data.edit_bones.new(name)
        eb.head = head_pos
        if (tail_pos - head_pos).length < 1e-4:
            tail_pos = head_pos + Vector((0.0, 0.0, -0.05))
        eb.tail = tail_pos
        eb.align_roll(Vector((0.0, 1.0, 0.0)))
        if parent_name and parent_name in eb_map:
            eb.parent = eb_map[parent_name]
            eb.use_connect = connect
        eb_map[name] = eb
        return eb

    # --- Joint Positions ---
    p_root = Vector((0.0, 0.0, floor_offset_z))
    p_hips = jpos("cf_J_Hips", Vector((0.0, 0.0, 0.95)))
    p_center = Vector((p_hips.x, p_hips.y, p_hips.z * 0.60))
    p_groove = Vector((p_hips.x, p_hips.y, p_hips.z * 0.62))
    p_kosi = jpos("cf_J_Kosi01", p_hips)
    p_sp1 = jpos("cf_J_Spine01", p_hips + Vector((0, 0, 0.08)))
    p_sp2 = jpos("cf_J_Spine02", p_sp1 + Vector((0, 0, 0.12)))
    p_sp3 = jpos("cf_J_Spine03", p_sp2 + Vector((0, 0, 0.12)))
    p_neck = jpos("cf_J_Neck", p_sp3 + Vector((0, 0, 0.12)))
    p_head = jpos("cf_J_Head", p_neck + Vector((0, 0, 0.08)))

    # --- Center & Spine Hierarchy ---
    add_id_bone("全ての親", p_root, None, 0.12)
    add_id_bone("センター", p_center, "全ての親", 0.09)
    add_id_bone("グルーブ", p_groove, "センター", 0.08)
    add_id_bone("腰", p_hips, "グルーブ", 0.08)
    add_id_bone("体の重心", p_hips, "腰", 0.06)

    add_id_bone("上半身", p_sp1, "体の重心", 0.06)
    add_id_bone("上半身2", p_sp2, "上半身", 0.06)
    add_id_bone("上半身3", p_sp3, "上半身2", 0.06)
    add_id_bone("首", p_neck, "上半身3", 0.05)
    add_id_bone("頭", p_head, "首", 0.07)

    # Eyes
    p_eye_l = jpos("cf_J_eye_rs_L", p_head + Vector((0.03, -0.07, 0.07)))
    p_eye_r = jpos("cf_J_eye_rs_R", p_head + Vector((-0.03, -0.07, 0.07)))
    add_id_bone("両目", 0.5 * (p_eye_l + p_eye_r), "頭", 0.03)
    add_id_bone("左目", p_eye_l, "両目", 0.025)
    add_id_bone("右目", p_eye_r, "両目", 0.025)

    # --- Arms & Fingers (ZERO tilted parent! Right-multiplied q_vmd @ q_apose applied in load_vmd_dance!) ---
    for side, jp_side in (("L", "左"), ("R", "右")):
        p_sh = jpos(f"cf_J_Shoulder_{side}")
        p_ua = jpos(f"cf_J_ArmUp00_{side}")
        p_la = jpos(f"cf_J_ArmLow01_{side}")
        p_ha = jpos(f"cf_J_Hand_{side}")

        add_id_bone(f"{jp_side}肩P", p_sh, "上半身3", 0.04)
        add_id_bone(f"{jp_side}肩", p_sh, f"{jp_side}肩P", 0.04)
        add_id_bone(f"{jp_side}肩C", p_ua, f"{jp_side}肩", 0.035)
        add_id_bone(f"{jp_side}腕", p_ua, f"{jp_side}肩C", 0.05)
        add_id_bone(f"{jp_side}腕捩", p_ua.lerp(p_la, 0.5), f"{jp_side}腕", 0.04)
        add_id_bone(f"{jp_side}ひじ", p_la, f"{jp_side}腕捩", 0.05)
        add_id_bone(f"{jp_side}手捩", p_la.lerp(p_ha, 0.5), f"{jp_side}ひじ", 0.04)
        add_id_bone(f"{jp_side}手首", p_ha, f"{jp_side}手捩", 0.045)

        finger_defs = [
            ("親指", "Thumb", ("０", "１", "２")),
            ("人指", "Index", ("１", "２", "３")),
            ("中指", "Middle", ("１", "２", "３")),
            ("薬指", "Ring", ("１", "２", "３")),
            ("小指", "Little", ("１", "２", "３")),
        ]
        for jp_f, hs_f, segs in finger_defs:
            parent_f = f"{jp_side}手首"
            for idx_seg, seg_jp in enumerate(segs, 1):
                hs_bn = f"cf_J_Hand_{hs_f}0{idx_seg}_{side}"
                jp_bn = f"{jp_side}{jp_f}{seg_jp}"
                add_id_bone(jp_bn, jpos(hs_bn, p_ha), parent_f, 0.018)
                parent_f = jp_bn

    # --- Lower Body + Leg IK + Toe IK + Post-IK Additive D Bones ---
    add_id_bone("下半身", p_kosi, "体の重心", 0.06)

    for side, jp_side in (("L", "左"), ("R", "右")):
        p_leg = jpos(f"cf_J_LegUp00_{side}")
        p_knee = jpos(f"cf_J_LegLow01_{side}")
        p_foot = jpos(f"cf_J_Foot01_{side}")
        p_toe = jpos(f"cf_J_Toes01_{side}")
        p_toe_tip = p_toe + Vector((0.0, -0.06, 0.0))
        p_knee_ik = p_knee + Vector((0.0, -0.005, 0.0))

        add_id_bone(f"腰キャンセル{jp_side}", p_leg, "下半身", 0.04)
        add_oriented_bone(f"{jp_side}足", p_leg, p_knee_ik, f"腰キャンセル{jp_side}", connect=False)
        add_oriented_bone(f"{jp_side}ひざ", p_knee_ik, p_foot, f"{jp_side}足", connect=True)
        add_oriented_bone(f"{jp_side}足首", p_foot, p_toe, f"{jp_side}ひざ", connect=True)
        add_oriented_bone(f"{jp_side}つま先", p_toe, p_toe_tip, f"{jp_side}足首", connect=True)

        add_id_bone(f"{jp_side}足D", p_leg, f"{jp_side}足", 0.04)
        add_id_bone(f"{jp_side}ひざD", p_knee, f"{jp_side}ひざ", 0.04)
        add_id_bone(f"{jp_side}足首D", p_foot, f"{jp_side}足首", 0.04)
        add_id_bone(f"{jp_side}足先EX", p_toe, f"{jp_side}つま先", 0.03)

        add_id_bone(f"{jp_side}足IK親", Vector((p_foot.x, p_foot.y, floor_offset_z)), "全ての親", 0.06)
        add_id_bone(f"{jp_side}足ＩＫ", p_foot, f"{jp_side}足IK親", 0.06)
        add_id_bone(f"{jp_side}つま先ＩＫ", p_toe, f"{jp_side}足ＩＫ", 0.045)

    # --- Exact HS2 Rest-Orientation Target Bones ---
    hs2_mw3 = hs2_arm.matrix_world.to_3x3().normalized()
    for vmd_bn, hs2_bn in VMD_TO_HS2_BONE_MAP:
        if vmd_bn not in eb_map:
            continue
        hs2_b = hs2_arm.data.bones.get(hs2_bn)
        if hs2_b is None:
            continue
        tgt_name = f"TGT_{hs2_bn}"
        eb = vmd_arm_data.edit_bones.new(tgt_name)
        pos = jpos(hs2_bn)
        rot3 = hs2_mw3 @ hs2_b.matrix_local.to_3x3()
        mat4 = rot3.to_4x4()
        mat4.translation = pos
        eb.head = pos
        eb.tail = pos + (rot3 @ Vector((0.0, 0.025, 0.0)))
        eb.matrix = mat4
        eb.length = 0.025
        eb.parent = eb_map[vmd_bn]
        eb.use_connect = False
        eb_map[tgt_name] = eb

    bpy.ops.object.mode_set(mode="OBJECT")

    for pb in vmd_arm.pose.bones:
        pb.rotation_mode = "QUATERNION"

    # Native Blender Leg IK + Toe IK
    for jp_side in ("左", "右"):
        pb_knee = vmd_arm.pose.bones.get(f"{jp_side}ひざ")
        if pb_knee is not None:
            pb_knee.lock_ik_x = False
            pb_knee.lock_ik_y = True
            pb_knee.lock_ik_z = True
            pb_knee.use_ik_limit_x = True
            pb_knee.ik_min_x = math.radians(0.5)
            pb_knee.ik_max_x = math.radians(170.0)

            ik = pb_knee.constraints.new("IK")
            ik.name = "MMD_Foot_IK"
            ik.target = vmd_arm
            ik.subtarget = f"{jp_side}足ＩＫ"
            ik.chain_count = 2
            ik.iterations = 40
            ik.use_rotation = False

        pb_foot = vmd_arm.pose.bones.get(f"{jp_side}足首")
        if pb_foot is not None:
            ik_t = pb_foot.constraints.new("IK")
            ik_t.name = "MMD_Toe_IK"
            ik_t.target = vmd_arm
            ik_t.subtarget = f"{jp_side}つま先ＩＫ"
            ik_t.chain_count = 1
            ik_t.iterations = 15
            ik_t.use_rotation = False

    # Bind HS2 Armature non-destructively via WORLD space constraints
    for vmd_bn, hs2_bn in VMD_TO_HS2_BONE_MAP:
        tgt_name = f"TGT_{hs2_bn}"
        if tgt_name not in vmd_arm.pose.bones:
            continue
        pb_hs2 = hs2_arm.pose.bones.get(hs2_bn)
        if pb_hs2 is None:
            continue

        cr = pb_hs2.constraints.new("COPY_ROTATION")
        cr.name = f"{VMD_CONSTRAINT_PREFIX}ROT"
        cr.target = vmd_arm
        cr.subtarget = tgt_name
        cr.target_space = "WORLD"
        cr.owner_space = "WORLD"
        cr.mix_mode = "REPLACE"

        if hs2_bn == "cf_J_Hips":
            cl = pb_hs2.constraints.new("COPY_LOCATION")
            cl.name = f"{VMD_CONSTRAINT_PREFIX}LOC"
            cl.target = vmd_arm
            cl.subtarget = tgt_name
            cl.target_space = "WORLD"
            cl.owner_space = "WORLD"

    vmd_arm.hide_render = True
    vmd_arm.show_in_front = False

    if prev_active is not None and prev_active.name in bpy.data.objects:
        context.view_layer.objects.active = prev_active

    context.view_layer.update()
    return vmd_arm


# ==============================================================================
# 6. Apply VMD Motion, Natural Facial Morphs, Camera, Practice Room & Music
# ==============================================================================

def _find_hs2_face_meshes(context, hs2_arm):
    meshes = {"head": None, "tooth": None, "tang": None, "eyelashes": None, "namida": None}
    candidates = [o for o in context.scene.objects if o.type == "MESH" and o.parent == hs2_arm and o.data.shape_keys]
    if not candidates:
        candidates = [o for o in context.scene.objects if o.type == "MESH" and o.data.shape_keys and "hs2_category" in o]
    for o in candidates:
        low = o.name.lower()
        if o.get("hs2_category") == "face" or "o_head" in low:
            meshes["head"] = o
        elif "eyelash" in low or o.get("hs2_category") == "eyelash":
            meshes["eyelashes"] = o
        elif "namida" in low:
            meshes["namida"] = o
        elif "tooth" in low or low == "o_tooth":
            meshes["tooth"] = o
        elif "tang" in low or "tongue" in low:
            meshes["tang"] = o
    return meshes


def _setup_defo_inverse_drivers(face_meshes):
    """Ensure lash.e00_defo & namida.e00_defo smoothly drop 1->0 as eye morphs activate,
    preventing double-displaced / detached eyelashes during VMD blinking & smiling!"""
    head = face_meshes.get("head")
    if head is None or not head.data.shape_keys:
        return
    h_kbs = head.data.shape_keys.key_blocks
    eye_keys = [k.name for k in h_kbs if any(k.name.endswith(sfx) for sfx in _EYE_MORPH_SUFFIXES)]
    if not eye_keys:
        return

    for key_slot in ("eyelashes", "namida"):
        mobj = face_meshes.get(key_slot)
        if mobj is None or not mobj.data.shape_keys:
            continue
        defo_kb = None
        for k in mobj.data.shape_keys.key_blocks:
            if k.name.endswith("e00_defo"):
                defo_kb = k
                break
        if defo_kb is None:
            continue
        try:
            mobj.data.shape_keys.driver_remove(f'key_blocks["{defo_kb.name}"].value')
        except Exception:
            pass
        fdrv = defo_kb.driver_add("value")
        drv = fdrv.driver
        drv.type = "SCRIPTED"
        var_names = []
        for idx, ek in enumerate(eye_keys[:10]):
            v = drv.variables.new()
            v.name = f"e{idx}"
            v.type = "SINGLE_PROP"
            t = v.targets[0]
            t.id_type = "KEY"
            t.id = head.data.shape_keys
            t.data_path = f'key_blocks["{ek}"].value'
            var_names.append(v.name)
        drv.expression = f"max(0.0, 1.0 - max({', '.join(var_names)}))"


def _apply_vmd_morphs(context, hs2_arm, morph_frames, frame_offset=1, replace_action=True, expression_strength=0.52):
    """Apply VMD facial expression & lip-sync keyframes with natural HS2 scaling & mouth-opening clamp."""
    if not morph_frames:
        return 0
    face_meshes = _find_hs2_face_meshes(context, hs2_arm)
    _setup_defo_inverse_drivers(face_meshes)

    per_mesh_keys = {}  # mesh_obj -> {sk_name: {frame: val}}
    mouth_sk_names = set()
    matched_morphs = 0

    for mname, flist in morph_frames.items():
        entry = VMD_MORPH_TO_HS2.get(mname)
        if not entry:
            continue
        cat, targets = entry
        if cat == "eye_blink":
            cat_scale = 1.0
        elif cat == "eye_expr":
            cat_scale = max(0.35, min(1.0, expression_strength * 1.25))
        elif cat == "eye_wide":
            cat_scale = 1.0  # already capped softly at 0.20~0.22
        elif cat == "brow":
            cat_scale = max(0.20, min(1.0, expression_strength * 0.85))
        else:  # mouth
            cat_scale = max(0.20, min(1.0, expression_strength))

        matched_any = False
        for mesh_hint, sk_suffix, w_scale in targets:
            mobj = face_meshes.get(mesh_hint)
            if mobj is None or not mobj.data.shape_keys:
                continue
            kb = None
            for k in mobj.data.shape_keys.key_blocks:
                if k.name == sk_suffix or k.name.endswith("." + sk_suffix) or k.name.endswith("_" + sk_suffix):
                    kb = k
                    break
            if kb is None:
                continue
            matched_any = True
            if cat == "mouth" and mesh_hint == "head":
                mouth_sk_names.add(kb.name)
            kdict = per_mesh_keys.setdefault(mobj, {}).setdefault(kb.name, {})
            for fr, w in flist:
                f_idx = fr + frame_offset
                v = max(0.0, min(1.0, float(w) * w_scale * cat_scale))
                prev = kdict.get(f_idx)
                if prev is None or v > prev:
                    kdict[f_idx] = v
        if matched_any:
            matched_morphs += 1

    # Normalize simultaneous mouth shapes on o_head so stacked vowels NEVER over-open the jaw!
    head_obj = face_meshes.get("head")
    if head_obj is not None and head_obj in per_mesh_keys and len(mouth_sk_names) > 1:
        head_map = per_mesh_keys[head_obj]
        max_mouth_sum = max(0.35, min(0.75, expression_strength * 1.05))
        all_mouth_frames = set()
        for sk in mouth_sk_names:
            if sk in head_map:
                all_mouth_frames.update(head_map[sk].keys())
        for f_idx in all_mouth_frames:
            s = sum(head_map[sk].get(f_idx, 0.0) for sk in mouth_sk_names if sk in head_map)
            if s > max_mouth_sum:
                ratio = max_mouth_sum / s
                for sk in mouth_sk_names:
                    if sk in head_map and f_idx in head_map[sk]:
                        head_map[sk][f_idx] *= ratio

    for mobj, sk_map in per_mesh_keys.items():
        sk_id = mobj.data.shape_keys
        if replace_action:
            for kb in sk_id.key_blocks:
                if kb.name != "Basis" and not kb.name.endswith("e00_defo"):
                    kb.value = 0.0
        _act, fcurves = _get_action_fcurves(sk_id, f"{mobj.name}_VMD_Morphs", replace=replace_action)
        for sk_name, f_to_v in sk_map.items():
            sorted_items = sorted(f_to_v.items())
            frames = [x[0] for x in sorted_items]
            vals = [x[1] for x in sorted_items]
            dp = f'key_blocks["{sk_name}"].value'
            _write_fcurve(fcurves, dp, 0, frames, vals, bezier_list=None)

    return matched_morphs


def load_vmd_dance(
    context,
    hs2_arm,
    vmd_path,
    motion_scale=0.0,
    arm_apose_deg=32.0,
    shoulder_apose_deg=10.0,
    expression_strength=0.52,
    floor_offset_z=0.0,
    frame_offset=1,
    import_morphs=True,
    set_timeline=True,
):
    """Load unified VMD dance (body motion + built-in natural expressions/lip-sync) onto HS2 character."""
    t0 = time.perf_counter()
    vmd = parse_vmd(vmd_path)
    if not vmd["bone_frames"] and not vmd["morph_frames"]:
        raise ValueError("该 VMD 文件中不包含骨骼动作或表情数据（可能是纯运镜镜头文件，请使用「加载运镜 VMD」按钮）。")

    vmd_arm = build_or_get_vmd_rig(context, hs2_arm, floor_offset_z=floor_offset_z)

    scale = float(motion_scale) if motion_scale > 1e-4 else float(vmd_arm.get("hs2_vmd_auto_scale", 0.083))
    hs2_arm["hs2_vmd_scale"] = scale
    vmd_arm["hs2_vmd_scale"] = scale

    BONE_ALIASES = {
        "右足IK": "右足ＩＫ",
        "左足IK": "左足ＩＫ",
        "右つま先IK": "右つま先ＩＫ",
        "左つま先IK": "左つま先ＩＫ",
        "センター2": "グルーブ",
        "グルーブ2": "グルーブ",
    }

    POS_ENABLED_BONES = {
        "全ての親", "センター", "グルーブ", "腰", "体の重心",
        "左足IK親", "右足IK親", "左足ＩＫ", "右足ＩＫ", "左つま先ＩＫ", "右つま先ＩＫ",
    }

    # Exact vmdlib_neov2.ini right-multiplied BoneRotAxisAdjust (q_final = q_vmd @ q_adj)
    # In Blender: Left arm down = +Y, Right arm down = -Y; Thumbs naturally angled forward/down.
    sh_r = math.radians(shoulder_apose_deg)
    ua_r = math.radians(arm_apose_deg)
    RIGHT_ROT_ADJ = {
        "左肩": Euler((0.0, +sh_r, 0.0), "XYZ").to_quaternion(),
        "右肩": Euler((0.0, -sh_r, 0.0), "XYZ").to_quaternion(),
        "左腕": Euler((0.0, +ua_r, 0.0), "XYZ").to_quaternion(),
        "右腕": Euler((0.0, -ua_r, 0.0), "XYZ").to_quaternion(),
        "左親指０": Euler((math.radians(22.0), math.radians(8.0), 0.0), "XYZ").to_quaternion(),
        "右親指０": Euler((math.radians(22.0), math.radians(-8.0), 0.0), "XYZ").to_quaternion(),
        "左親指１": Euler((0.0, 0.0, math.radians(-12.0)), "XYZ").to_quaternion(),
        "右親指１": Euler((0.0, 0.0, math.radians(12.0)), "XYZ").to_quaternion(),
    }

    # Precompute rest 3x3 for each bone
    rest_rot_map = {}
    for b in vmd_arm.data.bones:
        r3 = b.matrix_local.to_3x3().normalized()
        rest_rot_map[b.name] = (r3, r3.to_quaternion(), r3.transposed())

    # Normalize & merge aliased bone names
    bone_data_clean = {}
    for raw_bname, flist in vmd["bone_frames"].items():
        bname = BONE_ALIASES.get(raw_bname, raw_bname)
        if bname in vmd_arm.pose.bones:
            bone_data_clean[bname] = flist

    # Ensure every A-Pose adjusted bone gets at least frame 0 so T-Pose -> A-Pose ALWAYS applies!
    for adj_bn in RIGHT_ROT_ADJ:
        if adj_bn not in bone_data_clean and adj_bn in vmd_arm.pose.bones:
            bone_data_clean[adj_bn] = [(0, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0), b"")]

    # Generate exact quaternion inverse cancellation tracks for 腰キャンセル & 肩C (zero Euler distortion!)
    if "腰" in bone_data_clean:
        inv_kosi = []
        for fr, _pos3, q4, interp in bone_data_clean["腰"]:
            q_inv = vmd_quat_to_blender(q4).inverted()
            # Store as raw VMD-space inverse? Easier: write directly via cancel_tracks below!
            inv_kosi.append((fr, q_inv, interp))
    else:
        inv_kosi = []

    inv_shp = {}
    for jp_side in ("左", "右"):
        bn_p = f"{jp_side}肩P"
        if bn_p in bone_data_clean:
            inv_shp[f"{jp_side}肩C"] = [
                (fr, vmd_quat_to_blender(q4).inverted(), interp)
                for fr, _pos3, q4, interp in bone_data_clean[bn_p]
            ]

    act_name = f"{hs2_arm.get('hs2_character_name', hs2_arm.name)}_{os.path.splitext(os.path.basename(vmd_path))[0]}"
    _act, fcurves = _get_action_fcurves(vmd_arm, act_name, replace=True)

    mapped_bones = 0
    total_bone_keys = 0

    for bname, flist in bone_data_clean.items():
        r3, q_rest, r3_inv = rest_rot_map[bname]
        q_rest_inv = q_rest.inverted()
        is_identity_rest = abs(q_rest.w) > 0.9999
        q_adj = RIGHT_ROT_ADJ.get(bname)
        is_eye_bone = bname in ("両目", "左目", "右目")

        frames = []
        lx, ly, lz = [], [], []
        qw_l, qx_l, qy_l, qz_l = [], [], [], []
        bx, by, bz, br = [], [], [], []

        has_nonzero_pos = False
        prev_q = None
        use_pos = bname in POS_ENABLED_BONES

        for fr, pos3, q4, interp in flist:
            frames.append(fr + frame_offset)
            if use_pos:
                p_bl = vmd_pos_to_blender(pos3, scale)
                if not is_identity_rest:
                    p_bl = r3_inv @ p_bl
                if p_bl.length_squared > 1e-10:
                    has_nonzero_pos = True
                lx.append(p_bl.x)
                ly.append(p_bl.y)
                lz.append(p_bl.z)
                bx.append(_bone_bezier_tuple(interp, 0))
                by.append(_bone_bezier_tuple(interp, 1))
                bz.append(_bone_bezier_tuple(interp, 2))

            q_bl = vmd_quat_to_blender(q4)
            if is_eye_bone:
                # Subtle natural eye gaze (clamped ±12° so eyes never roll back or look creepy!)
                q_bl = _scale_and_clamp_quat(q_bl, scale_fac=0.45, max_deg=12.0)
            if q_adj is not None:
                # EXACT vmdlib.py order: q_vmd @ q_apose (pure MMD rotation axes, ZERO 34° diagonal tilt!)
                q_bl = (q_bl @ q_adj).normalized()
            if not is_identity_rest:
                q_bl = (q_rest_inv @ q_bl @ q_rest).normalized()
            if prev_q is not None and prev_q.dot(q_bl) < 0.0:
                q_bl = -q_bl
            prev_q = q_bl

            qw_l.append(q_bl.w)
            qx_l.append(q_bl.x)
            qy_l.append(q_bl.y)
            qz_l.append(q_bl.z)
            br.append(_bone_bezier_tuple(interp, 3))

        dp_rot = f'pose.bones["{bname}"].rotation_quaternion'
        _write_fcurve(fcurves, dp_rot, 0, frames, qw_l, br)
        _write_fcurve(fcurves, dp_rot, 1, frames, qx_l, br)
        _write_fcurve(fcurves, dp_rot, 2, frames, qy_l, br)
        _write_fcurve(fcurves, dp_rot, 3, frames, qz_l, br)

        if use_pos and has_nonzero_pos:
            dp_loc = f'pose.bones["{bname}"].location'
            _write_fcurve(fcurves, dp_loc, 0, frames, lx, bx)
            _write_fcurve(fcurves, dp_loc, 1, frames, ly, by)
            _write_fcurve(fcurves, dp_loc, 2, frames, lz, bz)

        mapped_bones += 1
        total_bone_keys += len(frames)

    # Write exact quaternion inverse cancel tracks (腰キャンセル左/右, 左肩C/右肩C)
    def _write_cancel_track(target_bn, items):
        if not items or target_bn not in vmd_arm.pose.bones or target_bn in bone_data_clean:
            return
        frames, qw_l, qx_l, qy_l, qz_l, br = [], [], [], [], [], []
        prev_q = None
        for fr, q_inv, interp in items:
            q_cur = q_inv.copy()
            if prev_q is not None and prev_q.dot(q_cur) < 0.0:
                q_cur = -q_cur
            prev_q = q_cur
            frames.append(fr + frame_offset)
            qw_l.append(q_cur.w); qx_l.append(q_cur.x); qy_l.append(q_cur.y); qz_l.append(q_cur.z)
            br.append(_bone_bezier_tuple(interp, 3))
        dp_rot = f'pose.bones["{target_bn}"].rotation_quaternion'
        _write_fcurve(fcurves, dp_rot, 0, frames, qw_l, br)
        _write_fcurve(fcurves, dp_rot, 1, frames, qx_l, br)
        _write_fcurve(fcurves, dp_rot, 2, frames, qy_l, br)
        _write_fcurve(fcurves, dp_rot, 3, frames, qz_l, br)

    if inv_kosi:
        _write_cancel_track("腰キャンセル左", inv_kosi)
        _write_cancel_track("腰キャンセル右", inv_kosi)
    for c_bn, c_items in inv_shp.items():
        _write_cancel_track(c_bn, c_items)

    # IK On/Off keyframes
    if vmd["ik_frames"]:
        ik_tracks = {}
        ik_target_map = {
            "左足ＩＫ": ("左ひざ", "MMD_Foot_IK"),
            "左足IK": ("左ひざ", "MMD_Foot_IK"),
            "右足ＩＫ": ("右ひざ", "MMD_Foot_IK"),
            "右足IK": ("右ひざ", "MMD_Foot_IK"),
            "左つま先ＩＫ": ("左足首", "MMD_Toe_IK"),
            "左つま先IK": ("左足首", "MMD_Toe_IK"),
            "右つま先ＩＫ": ("右足首", "MMD_Toe_IK"),
            "右つま先IK": ("右足首", "MMD_Toe_IK"),
        }
        for fr, _vis, ik_map in vmd["ik_frames"]:
            for ik_name, enabled in ik_map.items():
                pair = ik_target_map.get(ik_name)
                if pair:
                    ik_tracks.setdefault(pair, []).append((fr + frame_offset, 1.0 if enabled else 0.0))
        for (bn, cname), flist in ik_tracks.items():
            dp = f'pose.bones["{bn}"].constraints["{cname}"].influence'
            fc = _write_fcurve(fcurves, dp, 0, [x[0] for x in flist], [x[1] for x in flist], bezier_list=None)
            if fc is not None:
                for kp in fc.keyframe_points:
                    kp.interpolation = "CONSTANT"

    # Natural facial / lip-sync morphs (bundled in same VMD!)
    matched_morphs = 0
    if import_morphs and vmd["morph_frames"]:
        matched_morphs = _apply_vmd_morphs(
            context, hs2_arm, vmd["morph_frames"],
            frame_offset=frame_offset, replace_action=True, expression_strength=expression_strength,
        )

    if set_timeline:
        scene = context.scene
        scene.render.fps = 30
        scene.render.fps_base = 1.0
        scene.frame_start = 1
        if vmd["max_frame"] > 0:
            scene.frame_end = max(scene.frame_end if scene.frame_end > 250 else 0, vmd["max_frame"] + frame_offset)
        scene.frame_set(frame_offset)

    context.view_layer.update()
    return {
        "elapsed": time.perf_counter() - t0,
        "mapped_bones": mapped_bones,
        "bone_keys": total_bone_keys,
        "matched_morphs": matched_morphs,
        "max_frame": vmd["max_frame"],
        "scale": scale,
        "vmd_rig": vmd_arm.name,
    }


def load_vmd_morphs_only(context, hs2_arm, vmd_path, frame_offset=1, replace_existing=True, expression_strength=0.52):
    t0 = time.perf_counter()
    vmd = parse_vmd(vmd_path)
    if not vmd["morph_frames"]:
        raise ValueError("该 VMD 文件中未找到表情或口型关键帧。")
    matched = _apply_vmd_morphs(
        context, hs2_arm, vmd["morph_frames"],
        frame_offset=frame_offset, replace_action=replace_existing, expression_strength=expression_strength,
    )
    if vmd["max_frame"] > 0 and context.scene.frame_end < vmd["max_frame"] + frame_offset:
        context.scene.frame_end = vmd["max_frame"] + frame_offset
    context.view_layer.update()
    return {"elapsed": time.perf_counter() - t0, "matched_morphs": matched, "max_frame": vmd["max_frame"]}


def load_vmd_camera(context, vmd_path, camera_scale=0.0, height_offset=0.0, frame_offset=1, set_active_camera=True, hs2_arm=None):
    t0 = time.perf_counter()
    vmd = parse_vmd(vmd_path)
    cams = vmd["camera_frames"]
    if not cams:
        raise ValueError("该 VMD 文件中不包含镜头运镜关键帧（Camera Frames = 0）。")

    if camera_scale > 1e-4:
        scale = float(camera_scale)
    elif hs2_arm is not None and "hs2_vmd_scale" in hs2_arm:
        scale = float(hs2_arm["hs2_vmd_scale"])
    elif hs2_arm is not None:
        vmd_rig = _find_vmd_rig_for_hs2(context, hs2_arm)
        scale = float(vmd_rig.get("hs2_vmd_auto_scale", 0.083)) if vmd_rig else 0.083
    else:
        scale = 0.083

    scene = context.scene
    col = bpy.data.collections.get("HS2_VMD_Camera_Rig")
    if col is None:
        col = bpy.data.collections.new("HS2_VMD_Camera_Rig")
        scene.collection.children.link(col)

    for name in ("HS2_VMD_Camera", "HS2_VMD_Camera_Target"):
        old = bpy.data.objects.get(name)
        if old is not None:
            old_data = old.data
            bpy.data.objects.remove(old, do_unlink=True)
            if old_data is not None and getattr(old_data, "users", 1) == 0:
                if isinstance(old_data, bpy.types.Camera):
                    bpy.data.cameras.remove(old_data)

    target = bpy.data.objects.new("HS2_VMD_Camera_Target", None)
    target.empty_display_type = "PLAIN_AXES"
    target.empty_display_size = 0.2
    target.rotation_mode = "YXZ"
    col.objects.link(target)

    cam_data = bpy.data.cameras.new("HS2_VMD_Camera")
    cam_data.lens_unit = "FOV"
    cam_data.sensor_fit = "VERTICAL"
    cam_data.sensor_height = 24.0
    cam_data.clip_start = 0.02
    cam_data.clip_end = 500.0
    cam_obj = bpy.data.objects.new("HS2_VMD_Camera", cam_data)
    cam_obj.parent = target
    cam_obj.rotation_mode = "XYZ"
    cam_obj.rotation_euler = (math.pi * 0.5, 0.0, 0.0)
    col.objects.link(cam_obj)

    frames = []
    px_l, py_l, pz_l = [], [], []
    rx_l, ry_l, rz_l = [], [], []
    dist_l, lens_l = [], []
    bx, by, bz, br, bd, bf = [], [], [], [], [], []

    for fr, dist, pos3, rot3, interp, fov_deg, _ortho in cams:
        frames.append(fr + frame_offset)
        px_l.append(pos3[0] * scale)
        py_l.append(pos3[2] * scale)
        pz_l.append(pos3[1] * scale + height_offset)
        rx_l.append(rot3[0])
        ry_l.append(rot3[2])
        rz_l.append(rot3[1])
        dist_l.append(dist * scale)
        clamped_fov = max(1.0, min(175.0, float(fov_deg)))
        lens_l.append((cam_data.sensor_height * 0.5) / math.tan(math.radians(clamped_fov) * 0.5))

        bx.append(_cam_bezier_tuple(interp, 0))
        by.append(_cam_bezier_tuple(interp, 1))
        bz.append(_cam_bezier_tuple(interp, 2))
        br.append(_cam_bezier_tuple(interp, 3))
        bd.append(_cam_bezier_tuple(interp, 4))
        bf.append(_cam_bezier_tuple(interp, 5))

    base_name = os.path.splitext(os.path.basename(vmd_path))[0]
    _act_t, fc_t = _get_action_fcurves(target, f"VMD_CamTarget_{base_name}", replace=True)
    _write_fcurve(fc_t, "location", 0, frames, px_l, bx, constant_on_1frame=True)
    _write_fcurve(fc_t, "location", 1, frames, py_l, bz, constant_on_1frame=True)
    _write_fcurve(fc_t, "location", 2, frames, pz_l, by, constant_on_1frame=True)
    _write_fcurve(fc_t, "rotation_euler", 0, frames, rx_l, br, constant_on_1frame=True)
    _write_fcurve(fc_t, "rotation_euler", 1, frames, ry_l, br, constant_on_1frame=True)
    _write_fcurve(fc_t, "rotation_euler", 2, frames, rz_l, br, constant_on_1frame=True)

    _act_c, fc_c = _get_action_fcurves(cam_obj, f"VMD_CamDist_{base_name}", replace=True)
    _write_fcurve(fc_c, "location", 1, frames, dist_l, bd, constant_on_1frame=True)

    _act_d, fc_d = _get_action_fcurves(cam_data, f"VMD_CamLens_{base_name}", replace=True)
    _write_fcurve(fc_d, "lens", 0, frames, lens_l, bf, constant_on_1frame=True)

    if set_active_camera:
        scene.camera = cam_obj

    scene.render.fps = 30
    scene.render.fps_base = 1.0
    if vmd["max_frame"] > 0 and scene.frame_end < vmd["max_frame"] + frame_offset:
        scene.frame_end = vmd["max_frame"] + frame_offset
    scene.frame_set(scene.frame_current)
    context.view_layer.update()

    return {
        "elapsed": time.perf_counter() - t0,
        "cam_keys": len(cams),
        "max_frame": vmd["max_frame"],
        "scale": scale,
        "camera_name": cam_obj.name,
    }


def setup_dance_practice_room(context):
    """Build a well-balanced, luminous HS2 Dance Practice Room (练习室) stage with soft wrap-around
    beauty lighting so the dancer's face is ALWAYS radiant, rosy, and dimensional (never dark, never blown out!)."""
    scene = context.scene
    try:
        scene.view_settings.view_transform = "Khronos PBR Neutral"
        scene.view_settings.look = "Medium Contrast"
        scene.view_settings.exposure = -0.15
    except Exception:
        try:
            scene.view_settings.view_transform = "Khronos PBR Neutral"
            scene.view_settings.exposure = -0.15
        except Exception:
            pass

    # Clean old studio / dark backdrop / bokeh particles so practice room is spotless
    for o in list(scene.objects):
        low = o.name.lower()
        if (
            o.name.startswith("HS2_Studio_")
            or o.name.startswith("HS2_Practice_")
            or "bokeh" in low
            or o.name in ("Light", "KeyLight", "FillLight", "RimLight", "BackDrop")
        ):
            bpy.data.objects.remove(o, do_unlink=True)

    stage_col = bpy.data.collections.get("HS2_Practice_Room")
    if stage_col is None:
        stage_col = bpy.data.collections.new("HS2_Practice_Room")
        scene.collection.children.link(stage_col)

    # 1. Balanced Airy Practice Room World (soft neutral ambient fill without washing out highlights)
    if scene.world is None:
        scene.world = bpy.data.worlds.new("HS2_Practice_World")
    scene.world.use_nodes = True
    wnt = scene.world.node_tree
    wn, wl = wnt.nodes, wnt.links
    wn.clear()
    w_out = wn.new("ShaderNodeOutputWorld"); w_out.location = (520, 0)
    bg = wn.new("ShaderNodeBackground"); bg.location = (220, 0)
    tc = wn.new("ShaderNodeTexCoord"); tc.location = (-520, 0)
    sep = wn.new("ShaderNodeSeparateXYZ"); sep.location = (-300, 0)
    ramp = wn.new("ShaderNodeValToRGB"); ramp.location = (-60, 0)
    ramp.color_ramp.elements[0].position = 0.0
    ramp.color_ramp.elements[0].color = (0.14, 0.14, 0.17, 1.0)
    ramp.color_ramp.elements[1].position = 0.85
    ramp.color_ramp.elements[1].color = (0.42, 0.44, 0.50, 1.0)
    wl.new(tc.outputs["Generated"], sep.inputs["Vector"])
    wl.new(sep.outputs["Z"], ramp.inputs["Fac"])
    wl.new(ramp.outputs["Color"], bg.inputs["Color"])
    bg.inputs["Strength"].default_value = 0.38
    wl.new(bg.outputs["Background"], w_out.inputs["Surface"])

    def _make_plane(name, size_x, size_y, loc, rot_euler=(0, 0, 0), mat=None):
        hx, hy = size_x * 0.5, size_y * 0.5
        me = bpy.data.meshes.new(name)
        me.from_pydata([(-hx, -hy, 0), (hx, -hy, 0), (hx, hy, 0), (-hx, hy, 0)], [], [(0, 1, 2, 3)])
        me.update()
        ob = bpy.data.objects.new(name, me)
        ob.location = Vector(loc)
        ob.rotation_euler = Euler(rot_euler, "XYZ")
        if mat is not None:
            ob.data.materials.append(mat)
        stage_col.objects.link(ob)
        return ob

    # 2. Rich Warm-Oak Dance Practice Floor (subtle studio sheen, natural contrast!)
    m_floor = bpy.data.materials.new("HS2_Practice_Floor_Mat")
    m_floor.use_nodes = True
    fn, fl = m_floor.node_tree.nodes, m_floor.node_tree.links
    fn.clear()
    f_out = fn.new("ShaderNodeOutputMaterial"); f_out.location = (520, 0)
    f_bsdf = fn.new("ShaderNodeBsdfPrincipled"); f_bsdf.location = (200, 0)
    f_tc = fn.new("ShaderNodeTexCoord"); f_tc.location = (-720, 0)
    f_br = fn.new("ShaderNodeTexBrick"); f_br.location = (-440, 80)
    f_br.offset = 0.5
    f_br.inputs["Scale"].default_value = 4.5
    f_br.inputs["Mortar Size"].default_value = 0.008
    f_br.inputs["Mortar Smooth"].default_value = 0.25
    f_br.inputs["Brick Width"].default_value = 1.6
    f_br.inputs["Row Height"].default_value = 0.16
    f_br.inputs["Color1"].default_value = (0.32, 0.23, 0.16, 1.0)
    f_br.inputs["Color2"].default_value = (0.25, 0.17, 0.12, 1.0)
    f_br.inputs["Mortar"].default_value = (0.14, 0.10, 0.07, 1.0)
    fl.new(f_tc.outputs["Object"], f_br.inputs["Vector"])
    fl.new(f_br.outputs["Color"], f_bsdf.inputs["Base Color"])
    f_bsdf.inputs["Roughness"].default_value = 0.26
    if "Coat Weight" in f_bsdf.inputs:
        f_bsdf.inputs["Coat Weight"].default_value = 0.30
        f_bsdf.inputs["Coat Roughness"].default_value = 0.14
    fl.new(f_bsdf.outputs["BSDF"], f_out.inputs["Surface"])
    _make_plane("HS2_Practice_Floor", 14.0, 14.0, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0), m_floor)

    # 3. Sleek Modern Dance Practice Room Walls (warm slate-gray so bright costumes & rosy skin POP!)
    m_wall = bpy.data.materials.new("HS2_Practice_Wall_Mat")
    m_wall.use_nodes = True
    wn2, wl2 = m_wall.node_tree.nodes, m_wall.node_tree.links
    wn2.clear()
    w2_out = wn2.new("ShaderNodeOutputMaterial"); w2_out.location = (400, 0)
    w2_bsdf = wn2.new("ShaderNodeBsdfPrincipled"); w2_bsdf.location = (100, 0)
    w2_bsdf.inputs["Base Color"].default_value = (0.26, 0.27, 0.31, 1.0)
    w2_bsdf.inputs["Roughness"].default_value = 0.68
    wl2.new(w2_bsdf.outputs["BSDF"], w2_out.inputs["Surface"])
    _make_plane("HS2_Practice_Wall_Back", 14.0, 6.0, (0.0, 4.2, 3.0), (math.pi * 0.5, 0.0, 0.0), m_wall)
    _make_plane("HS2_Practice_Wall_L", 12.0, 6.0, (5.8, 0.0, 3.0), (math.pi * 0.5, 0.0, math.pi * 0.5), m_wall)
    _make_plane("HS2_Practice_Wall_R", 12.0, 6.0, (-5.8, 0.0, 3.0), (math.pi * 0.5, 0.0, -math.pi * 0.5), m_wall)

    # Subtle architectural dark baseboard & studio mirror frame on back wall
    m_trim = bpy.data.materials.new("HS2_Practice_Trim_Mat")
    m_trim.use_nodes = True
    m_trim.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.10, 0.11, 0.14, 1.0)
    m_trim.node_tree.nodes["Principled BSDF"].inputs["Roughness"].default_value = 0.35
    _make_plane("HS2_Practice_Baseboard", 14.0, 0.16, (0.0, 4.17, 0.08), (math.pi * 0.5, 0.0, 0.0), m_trim)
    _make_plane("HS2_Practice_MirrorFrame", 8.2, 2.82, (0.0, 4.17, 1.56), (math.pi * 0.5, 0.0, 0.0), m_trim)

    # Tinted studio mirror panel (shows soft silhouette reflection without blinding white glare!)
    m_mirror = bpy.data.materials.new("HS2_Practice_Mirror_Mat")
    m_mirror.use_nodes = True
    mn, ml = m_mirror.node_tree.nodes, m_mirror.node_tree.links
    mn.clear()
    m_out = mn.new("ShaderNodeOutputMaterial"); m_out.location = (380, 0)
    m_bsdf = mn.new("ShaderNodeBsdfPrincipled"); m_bsdf.location = (80, 0)
    m_bsdf.inputs["Base Color"].default_value = (0.48, 0.52, 0.58, 1.0)
    m_bsdf.inputs["Metallic"].default_value = 0.65
    m_bsdf.inputs["Roughness"].default_value = 0.12
    ml.new(m_bsdf.outputs["BSDF"], m_out.inputs["Surface"])
    _make_plane("HS2_Practice_BackMirror", 8.0, 2.66, (0.0, 4.15, 1.56), (math.pi * 0.5, 0.0, 0.0), m_mirror)

    # 4. Sculpted Bright Dance Studio Lighting (Radiant rosy face from EVERY angle, zero blown-out glare!)
    def _area(name, loc, target, energy, sx, sy, color, spread_deg=105, glossy=True):
        ld = bpy.data.lights.new(name, type="AREA")
        ld.shape = "RECTANGLE"
        ld.size = sx
        ld.size_y = sy
        ld.energy = energy
        ld.color = color
        if hasattr(ld, "spread"):
            ld.spread = math.radians(spread_deg)
        lo = bpy.data.objects.new(name, ld)
        lo.location = Vector(loc)
        lo.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
        try:
            lo.visible_camera = False
            if not glossy:
                lo.visible_glossy = False
        except Exception:
            pass
        stage_col.objects.link(lo)
        return lo

    # Warm Beauty Key (front-right 35°, sculpted cheekbone & nose highlight, rosy skin!)
    _area("HS2_Practice_FrontBeauty", (1.3, -3.5, 2.05), (0.0, 0.2, 1.28), energy=115, sx=2.2, sy=1.6, color=(1.0, 0.94, 0.90), spread_deg=95, glossy=False)
    # Soft Front-Left Beauty Fill (eliminates dark shadow side when turning!)
    _area("HS2_Practice_SideFill_L", (-2.2, -3.0, 1.85), (0.0, 0.2, 1.25), energy=68, sx=2.4, sy=1.8, color=(1.0, 0.91, 0.92), spread_deg=110, glossy=False)
    # Overhead Studio Softbox (clean natural daylight illumination across dance floor)
    _area("HS2_Practice_CeilingLED", (0.0, 0.3, 3.8), (0.0, 0.3, 0.0), energy=85, sx=3.6, sy=3.6, color=(0.98, 0.98, 1.0), spread_deg=120, glossy=False)
    # Crisp Back-Top Hair & Shoulder Rim Lights (keeps glossy reflections alive for jewelry & eyes!)
    _area("HS2_Practice_HairRim_L", (-1.8, 2.4, 2.6), (0.0, 0.2, 1.35), energy=95, sx=1.8, sy=0.8, color=(1.0, 0.88, 0.76), spread_deg=75, glossy=True)
    _area("HS2_Practice_HairRim_R", (1.8, 2.4, 2.6), (0.0, 0.2, 1.35), energy=75, sx=1.8, sy=0.8, color=(0.90, 0.94, 1.0), spread_deg=75, glossy=True)

    if hasattr(scene, "cycles"):
        scene.cycles.transparent_max_bounces = max(scene.cycles.transparent_max_bounces, 28)
        scene.cycles.max_bounces = max(scene.cycles.max_bounces, 12)
        scene.cycles.use_denoising = True
    if hasattr(scene, "eevee") and hasattr(scene.eevee, "use_raytracing"):
        scene.eevee.use_raytracing = True

    context.view_layer.update()
    return True


def load_vmd_audio(context, audio_path, frame_start=1):
    scene = context.scene
    if scene.sequence_editor is None:
        scene.sequence_editor_create()
    se = scene.sequence_editor
    strips = getattr(se, "strips", None) if hasattr(se, "strips") else getattr(se, "sequences", None)

    if strips is not None:
        for s in list(strips):
            if s.name.startswith("HS2_VMD_BGM"):
                strips.remove(s)
        strip = strips.new_sound(name="HS2_VMD_BGM", filepath=audio_path, channel=1, frame_start=int(frame_start))
    else:
        raise RuntimeError("无法访问 Blender 视频序列编辑器轨道。")

    scene.sync_mode = "AUDIO_SYNC"
    if hasattr(scene, "use_audio_scrub"):
        scene.use_audio_scrub = True
    return {"strip_name": strip.name, "duration_frames": int(getattr(strip, "frame_final_duration", 0))}


def clear_vmd_dance(context, hs2_arm, remove_camera=False):
    _clear_vmd_constraints_on_hs2(hs2_arm)

    vmd_rig = _find_vmd_rig_for_hs2(context, hs2_arm)
    if vmd_rig is not None:
        old_data = vmd_rig.data
        bpy.data.objects.remove(vmd_rig, do_unlink=True)
        if old_data.users == 0:
            bpy.data.armatures.remove(old_data)

    face_meshes = _find_hs2_face_meshes(context, hs2_arm)
    for mobj in face_meshes.values():
        if mobj is not None and mobj.data.shape_keys:
            sk = mobj.data.shape_keys
            if sk.animation_data and sk.animation_data.action and "_VMD_Morphs" in sk.animation_data.action.name:
                sk.animation_data.action = None
            for kb in sk.key_blocks:
                if kb.name != "Basis" and not kb.name.endswith("e00_defo"):
                    kb.value = 0.0

    raw = hs2_arm.get("hs2_pose_basis_json", "{}")
    if raw:
        data = json.loads(raw)
        for bname, flat16 in data.items():
            pb = hs2_arm.pose.bones.get(bname)
            if pb is not None:
                pb.matrix_basis = Matrix((flat16[0:4], flat16[4:8], flat16[8:12], flat16[12:16]))

    if remove_camera:
        for name in ("HS2_VMD_Camera", "HS2_VMD_Camera_Target"):
            o = bpy.data.objects.get(name)
            if o is not None:
                bpy.data.objects.remove(o, do_unlink=True)

    context.view_layer.update()
