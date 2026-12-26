"""Пакет для установки NeoForge без доступа к maven.neoforged.net.

    python make_neoforge_offline.py 21.1.268

Кладёт в dist/neoforge-<версия>-offline.zip официальный установщик и библиотеки, которые он берёт
с maven.neoforged.net. Файлов самой игры (Mojang) в пакете нет: установщик готовит их на компьютере игрока.
Пакет загружается в релиз `mods`, ссылка и SHA-256 прописываются в builds.json ("loader_offline").
"""
import hashlib
import io
import json
import sys
import zipfile
from pathlib import Path

try:
    import truststore
    truststore.inject_into_ssl()
except ImportError:
    pass
import requests

MAVEN = "https://maven.neoforged.net/releases/"


def get(url):
    r = requests.get(url, timeout=120)
    r.raise_for_status()
    return r.content


def main(ver):
    name = f"neoforge-{ver}-installer.jar"
    installer = get(f"{MAVEN}net/neoforged/neoforge/{ver}/{name}")
    libs = {}
    with zipfile.ZipFile(io.BytesIO(installer)) as z:
        for meta in ("install_profile.json", "version.json"):
            for lib in json.loads(z.read(meta))["libraries"]:
                art = lib.get("downloads", {}).get("artifact", {})
                if art.get("url", "").startswith(MAVEN):
                    libs[art["path"]] = (art["url"], art["sha1"])
    out = Path(__file__).resolve().parent / "dist" / f"neoforge-{ver}-offline.zip"
    out.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"installers/{name}", installer)
        for path, (url, sha1) in sorted(libs.items()):
            data = get(url)
            if hashlib.sha1(data).hexdigest() != sha1:
                raise SystemExit(f"контрольная сумма не совпала: {path}")
            z.writestr(f"libraries/{path}", data)
    print(f"{out.name}: {len(libs)} библиотек, {out.stat().st_size / 1e6:.1f} МБ")
    print("sha256:", hashlib.sha256(out.read_bytes()).hexdigest())


if __name__ == "__main__":
    main(sys.argv[1])
