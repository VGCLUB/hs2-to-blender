bl_info = {
    "name": "HS2 to Unity Exporter (HS22Blender)",
    "author": "HS22Blender",
    "version": (1, 0, 0),
    "blender": (4, 2, 0),
    "location": "View3D > Sidebar > HS2 Unity | File > Export > HS2 to Unity",
    "description": "Cuisson des textures et export FBX statique d'un manifest HS2 pour Unity URP",
    "category": "Import-Export",
}

import os
import subprocess
import time

import bpy
from bpy.props import BoolProperty, PointerProperty, StringProperty
from bpy.types import Operator, Panel, PropertyGroup
from bpy_extras.io_utils import ImportHelper

_ADDON_DIR = os.path.dirname(os.path.abspath(__file__))
_CORE_SCRIPT = os.path.join(_ADDON_DIR, "export_core.py")


class HS2UnitySettings(PropertyGroup):
    out_dir: StringProperty(
        name="Dossier de sortie",
        description="Dossier où écrire le FBX et baked_albedo. Vide = <dossier du manifest>/unity_export",
        subtype="DIR_PATH",
        default="",
    )
    name_override: StringProperty(
        name="Nom technique (optionnel)",
        description="Nom du FBX sans extension. Vide = nom du personnage du manifest",
        default="",
    )
    include_namida: BoolProperty(
        name="Inclure o_namida (masque larmes)",
        description="Cocher = exporter le masque o_namida et sa texture ; decocher = l'exclure du FBX, du bake et de mapping.json",
        default=True,
    )
    open_folder: BoolProperty(
        name="Ouvrir le dossier à la fin",
        description="Ouvre le dossier d'export dans l'explorateur une fois l'export terminé",
        default=False,
    )
    last_result: StringProperty(name="Dernier export", default="")


class HS2UNITY_OT_export(Operator, ImportHelper):
    """Choisir un manifest.json HS2 et exporter un FBX statique + textures cuites pour Unity.

    L'export tourne dans une instance Blender --background séparée : la scène ouverte
    dans Blender n'est ni modifiée ni vidée.
    """

    bl_idname = "export_scene.hs2_to_unity_static"
    bl_label = "Choisir un manifest HS2 et exporter vers Unity"
    bl_options = {"REGISTER"}
    filename_ext = ".json"
    filter_glob: StringProperty(
        default="manifest.json;*.json",
        options={"HIDDEN"},
    )

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {"RUNNING_MODAL"}

    def execute(self, context):
        settings = context.scene.hs2_unity_settings
        manifest = os.path.abspath(bpy.path.abspath(self.filepath))
        if not os.path.isfile(manifest):
            self.report({"ERROR"}, "Manifest introuvable : " + manifest)
            return {"CANCELLED"}

        out = settings.out_dir.strip()
        if out:
            out = os.path.abspath(bpy.path.abspath(out))
        else:
            out = os.path.join(os.path.dirname(manifest), "unity_export")
        try:
            os.makedirs(out, exist_ok=True)
        except Exception as e:
            self.report({"ERROR"}, "Impossible de créer le dossier de sortie : " + str(e))
            return {"CANCELLED"}

        cmd = [
            bpy.app.binary_path,
            "--background",
            "--python", _CORE_SCRIPT,
            "--",
            "--manifest", manifest,
            "--out", out,
        ]
        name = settings.name_override.strip()
        if name:
            cmd += ["--name", name]
        if not settings.include_namida:
            cmd += ["--exclude-namida"]

        console_log = os.path.join(out, "blender_export_console.log")
        t0 = time.time()
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            with open(console_log, "w", encoding="utf-8", errors="replace") as logf:
                proc = subprocess.run(cmd, stdout=logf, stderr=subprocess.STDOUT, creationflags=flags)
        except Exception as e:
            self.report({"ERROR"}, "Lancement de l'export impossible : " + str(e))
            return {"CANCELLED"}

        if proc.returncode != 0:
            tail = ""
            try:
                with open(console_log, "r", encoding="utf-8", errors="replace") as f:
                    tail = f.read()[-1200:]
            except Exception:
                pass
            self.report({"ERROR"}, "Export échoué (code %d). Voir %s\n%s" % (proc.returncode, console_log, tail))
            return {"CANCELLED"}

        settings.last_result = out
        context.scene["hs2_unity_last_export"] = out
        self.report({"INFO"}, "Export HS2 -> Unity terminee en %.1f s : %s" % (time.time() - t0, out))
        if settings.open_folder:
            try:
                os.startfile(out)
            except Exception:
                pass
        return {"FINISHED"}


class HS2UNITY_PT_export(Panel):
    bl_label = "HS2 to Unity Export"
    bl_idname = "HS2UNITY_PT_export"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "HS2 Unity"
    bl_options = {"DEFAULT_CLOSED"}

    def draw(self, context):
        layout = self.layout
        s = context.scene.hs2_unity_settings
        col = layout.column(align=True)
        col.label(text="FBX statique + textures cuites", icon="EXPORT")
        col.separator()
        col.prop(s, "out_dir")
        col.prop(s, "name_override")
        col.prop(s, "include_namida")
        col.prop(s, "open_folder")
        col.separator()
        op = col.operator(HS2UNITY_OT_export.bl_idname, text="Choisir manifest et exporter", icon="FILEBROWSER")
        if s.last_result:
            box = layout.box()
            box.label(text="Dernier export :", icon="CHECKMARK")
            box.label(text=s.last_result)


def _menu_export(self, context):
    self.layout.operator(HS2UNITY_OT_export.bl_idname, text="HS2 to Unity (FBX + textures cuites)")


_classes = (HS2UnitySettings, HS2UNITY_OT_export, HS2UNITY_PT_export)


def register():
    for cls in _classes:
        bpy.utils.register_class(cls)
    bpy.types.Scene.hs2_unity_settings = PointerProperty(type=HS2UnitySettings)
    bpy.types.TOPBAR_MT_file_export.append(_menu_export)


def unregister():
    bpy.types.TOPBAR_MT_file_export.remove(_menu_export)
    try:
        del bpy.types.Scene.hs2_unity_settings
    except Exception:
        pass
    for cls in reversed(_classes):
        bpy.utils.unregister_class(cls)


if __name__ == "__main__":
    register()
