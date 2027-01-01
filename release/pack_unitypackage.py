"""Build a standard Unity .unitypackage archive without requiring Unity batchmode.

Usage:
    python pack_unitypackage.py --repo <repo_root> --out <output.unitypackage>

Produces a deterministic gzipped tar archive where each entry is:
    <32-hex-guid>/pathname
    <32-hex-guid>/asset.meta
    <32-hex-guid>/asset          (for files; omitted for folder entries)
"""

import argparse
import hashlib
import io
import os
import tarfile
import time


PACKAGE_FILES = [
    ("unity/Editor/HS2CharacterImporter.cs", "Assets/HS2CharacterImporter/Editor/HS2CharacterImporter.cs"),
    ("unity/Editor/HS2MagicaClothSetup.cs", "Assets/HS2CharacterImporter/Editor/HS2MagicaClothSetup.cs"),
    ("unity/Editor/HS2LipSyncSetup.cs", "Assets/HS2CharacterImporter/Editor/HS2LipSyncSetup.cs"),
    ("unity/Editor/HS2VRVerify.cs", "Assets/HS2CharacterImporter/Editor/HS2VRVerify.cs"),
    ("unity/Shaders/HS2FaceLit.shader", "Assets/HS2CharacterImporter/Shaders/HS2FaceLit.shader"),
    ("unity/Runtime/HS2LipSyncController.cs", "Assets/HS2CharacterImporter/Runtime/HS2LipSyncController.cs"),
    ("unity/Runtime/HS2DialogueTestPlayer.cs", "Assets/HS2CharacterImporter/Runtime/HS2DialogueTestPlayer.cs"),
    ("unity_export/blender_export_to_unity.py", "Assets/HS2CharacterImporter/Scripts/blender_export_to_unity.py"),
    ("unity_export/blender_export_rigged_to_unity.py", "Assets/HS2CharacterImporter/Scripts/blender_export_rigged_to_unity.py"),
    ("unity/README.md", "Assets/HS2CharacterImporter/README.md"),
]


def stable_guid(asset_path: str) -> str:
    return hashlib.md5(("hs2-to-blender::" + asset_path).encode("utf-8")).hexdigest()


def make_meta(asset_path: str, guid: str, is_folder: bool) -> bytes:
    if is_folder:
        text = (
            "fileFormatVersion: 2\n"
            f"guid: {guid}\n"
            "folderAsset: yes\n"
            "DefaultImporter:\n"
            "  externalObjects: {}\n"
            "  userData: \n"
            "  assetBundleName: \n"
            "  assetBundleVariant: \n"
        )
        return text.encode("utf-8")

    ext = os.path.splitext(asset_path)[1].lower()
    if ext == ".cs":
        text = (
            "fileFormatVersion: 2\n"
            f"guid: {guid}\n"
            "MonoImporter:\n"
            "  externalObjects: {}\n"
            "  serializedVersion: 2\n"
            "  defaultReferences: []\n"
            "  executionOrder: 0\n"
            "  icon: {instanceID: 0}\n"
            "  userData: \n"
            "  assetBundleName: \n"
            "  assetBundleVariant: \n"
        )
    elif ext == ".shader":
        text = (
            "fileFormatVersion: 2\n"
            f"guid: {guid}\n"
            "ShaderImporter:\n"
            "  externalObjects: {}\n"
            "  defaultTextures: []\n"
            "  nonModifiableTextures: []\n"
            "  preprocessorOverride: 0\n"
            "  userData: \n"
            "  assetBundleName: \n"
            "  assetBundleVariant: \n"
        )
    else:
        text = (
            "fileFormatVersion: 2\n"
            f"guid: {guid}\n"
            "DefaultImporter:\n"
            "  externalObjects: {}\n"
            "  userData: \n"
            "  assetBundleName: \n"
            "  assetBundleVariant: \n"
        )
    return text.encode("utf-8")


def add_bytes(tf: tarfile.TarFile, name: str, data: bytes, mtime: int):
    info = tarfile.TarInfo(name=name)
    info.size = len(data)
    info.mtime = mtime
    info.mode = 0o644
    tf.addfile(info, io.BytesIO(data))


def build_package(repo_root: str, out_path: str):
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    mtime = int(time.time())

    # Collect all intermediate folders under Assets/HS2CharacterImporter
    folders = set()
    for _, dst in PACKAGE_FILES:
        parts = dst.split("/")
        for i in range(2, len(parts)):  # skip "Assets" itself
            folders.add("/".join(parts[:i]))

    with tarfile.open(out_path, mode="w:gz") as tf:
        for folder in sorted(folders):
            guid = stable_guid(folder)
            add_bytes(tf, f"{guid}/pathname", folder.encode("utf-8"), mtime)
            add_bytes(tf, f"{guid}/asset.meta", make_meta(folder, guid, is_folder=True), mtime)

        for rel_src, dst in PACKAGE_FILES:
            src_abs = os.path.join(repo_root, rel_src.replace("/", os.sep))
            if not os.path.isfile(src_abs):
                raise FileNotFoundError(f"Missing package source file: {src_abs}")
            with open(src_abs, "rb") as f:
                data = f.read()
            guid = stable_guid(dst)
            add_bytes(tf, f"{guid}/pathname", dst.encode("utf-8"), mtime)
            add_bytes(tf, f"{guid}/asset.meta", make_meta(dst, guid, is_folder=False), mtime)
            add_bytes(tf, f"{guid}/asset", data, mtime)

    print(f"[pack_unitypackage] Created {out_path} ({os.path.getsize(out_path)} bytes, {len(PACKAGE_FILES)} assets)")


def main():
    p = argparse.ArgumentParser(description="Build HS2_Character_Importer.unitypackage")
    p.add_argument("--repo", required=True, help="Path to hs2-to-blender repo root")
    p.add_argument("--out", required=True, help="Output .unitypackage path")
    args = p.parse_args()
    build_package(os.path.abspath(args.repo), os.path.abspath(args.out))


if __name__ == "__main__":
    main()
