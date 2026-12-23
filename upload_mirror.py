"""Залить запасные копии модов в релиз GitHub с тегом `mods` (нужен gh с выполненным входом).

Запускать после make_manifest.py и перед git push. Файлы называются по SHA-256, поэтому
повторно загружаются только новые и изменённые моды.
"""
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

REPO = "DrFrisk/AreaM2-Launcher"
GH = shutil.which("gh") or r"C:\Program Files\GitHub CLI\gh.exe"


def gh(*args, check=True):
    return subprocess.run([GH, *args, "-R", REPO], capture_output=True, text=True, encoding="utf-8", check=check)


def main():
    pack = Path(__file__).resolve().parent / "modpack"
    manifest = json.loads((pack / "manifest.json").read_text(encoding="utf-8"))
    view = gh("release", "view", "mods", "--json", "assets", check=False)
    if view.returncode != 0:
        # --latest=false: «последним» должен оставаться релиз самого лаунчера, иначе сломается автообновление
        gh("release", "create", "mods", "--latest=false", "--title", "Запасные копии модов",
           "--notes", "Служебный релиз: запасной источник загрузки для лаунчера. Скачивать вручную не нужно.")
        have = set()
    else:
        have = {a["name"] for a in json.loads(view.stdout)["assets"] if a.get("state", "uploaded") == "uploaded"}
    with tempfile.TemporaryDirectory() as tmp:
        items = manifest["files"] + [{**a, "path": a["file"]} for a in manifest.get("archives", [])]
        for f in items:
            name = f["sha256"] + ".bin"
            if name in have:
                continue
            copy = Path(tmp) / name
            shutil.copyfile(pack / f["path"], copy)
            print("загружаю", f["path"])
            gh("release", "upload", "mods", str(copy), "--clobber")
            copy.unlink()
    print("запасные копии на месте:", len(items))


if __name__ == "__main__":
    main()
