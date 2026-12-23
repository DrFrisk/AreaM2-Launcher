"""Генератор manifest.json для сборки (для автора сборки).

Папка сборки (репозиторий GitHub) выглядит так:
    my-pack/
        mods/*.jar
        config/*
        resourcepacks/*  shaderpacks/*

Пример:
    python make_manifest.py my-pack \
        --base-url https://raw.githubusercontent.com/USER/REPO/main \
        --version 1.0.1 --minecraft 1.21.1 --loader fabric

manifest.json кладётся в корень репозитория; в лаунчере в поле «Манифест» вставьте
https://raw.githubusercontent.com/USER/REPO/main/manifest.json

Файлы > 50 МБ лучше выложить в GitHub Releases и указать для них "url" вручную
в manifest.json (необязательное поле у записи файла).
Удалённые из папки файлы лаунчер сам удалит у игроков.
"""
import argparse
import hashlib
import json
from pathlib import Path

DIRS = ["mods", "config", "resourcepacks", "shaderpacks"]


def sha256(p: Path):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pack_dir")
    ap.add_argument("--base-url", default="",
                    help="URL, под которым доступна папка сборки (raw.githubusercontent.com/…). "
                         "Пусто = локальная сборка: лаунчер копирует файлы с диска рядом с манифестом")
    ap.add_argument("--version", required=True)
    ap.add_argument("--minecraft", required=True)
    ap.add_argument("--loader", default="fabric", choices=["vanilla", "fabric", "neoforge"])
    ap.add_argument("--name", default="")
    ap.add_argument("--dirs", nargs="*", default=DIRS, help="какие подпапки включать")
    ap.add_argument("--keep-player-configs", action="store_true",
                    help="config/* не перезаписывать, если файл уже есть у игрока")
    ap.add_argument("--out", default=None, help="по умолчанию <pack_dir>/manifest.json")
    a = ap.parse_args()

    root = Path(a.pack_dir)
    files = []
    for d in a.dirs:
        for p in sorted((root / d).rglob("*")):
            if p.is_file():
                rel = p.relative_to(root).as_posix()
                entry = {"path": rel, "sha256": sha256(p), "size": p.stat().st_size}
                if a.keep_player_configs and rel.startswith("config/"):
                    entry["overwrite"] = False
                files.append(entry)
    manifest = {
        "name": a.name or root.resolve().name,
        "pack_version": a.version,
        "minecraft": a.minecraft,
        "loader": a.loader,
        "files": files,
    }
    emotes = root / "emotes.zip"                      # эмоции Emotecraft одним архивом
    if emotes.is_file():
        manifest["archives"] = [{"file": emotes.name, "to": "emotes", "sha256": sha256(emotes),
                                 "size": emotes.stat().st_size}]
    if a.base_url:
        manifest["base_url"] = a.base_url.rstrip("/")
        if "raw.githubusercontent.com/" in a.base_url:      # запасной источник: релиз `mods` (upload_mirror.py)
            owner, repo = a.base_url.split("raw.githubusercontent.com/")[1].split("/")[:2]
            manifest["mirror_base"] = f"https://github.com/{owner}/{repo}/releases/download/mods"
    out = Path(a.out) if a.out else root / "manifest.json"
    out.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    total = sum(f["size"] for f in files) / 1e6
    print(f"{out}: {len(files)} файлов, {total:.1f} МБ, версия {a.version}")
    big = [f["path"] for f in files if f["size"] > 50_000_000]
    if big:
        print("ВНИМАНИЕ: GitHub не любит файлы >50 МБ в репозитории (лимит 100 МБ):", *big, sep="\n  ")


if __name__ == "__main__":
    main()
