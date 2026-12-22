"""Minecraft Launcher — тёмный интерфейс, сборки, онлайн сервера.

Зависимости: pip install -r requirements.txt
Запуск:      python launcher.py
Вход: офлайн (по нику).
"""
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import tempfile
import sys
import threading
import time
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tkinter import filedialog, messagebox

import requests

try:  # сертификаты Windows (помогает за антивирусом/прокси)
    import truststore
    truststore.inject_into_ssl()
except ImportError:
    pass

import tkinter as tk

import customtkinter as ctk
import minecraft_launcher_lib as mll
from PIL import Image, ImageEnhance, ImageFilter, ImageTk

CONFIG = Path.home() / ".simple_mc_launcher.json"

# ---------- палитра ----------
BG = "#0f1117"
PANEL = "#181b24"
PANEL2 = "#20242f"
ACCENT = "#3ddc84"
ACCENT_H = "#2fbf70"
TEXT = "#e8eaf0"
MUTED = "#8b91a3"
RED = "#ef5b5b"
FONT = "Segoe UI"

APP_VERSION = "1.0.7"               # версия лаунчера (тег релиза: v<версия>)
UPDATE_API = "https://api.github.com/repos/DrFrisk/AreaM2-Launcher/releases/latest"
RELEASES_PAGE = "https://github.com/DrFrisk/AreaM2-Launcher/releases/latest"
SETUP_NAME = "AreaM2Setup.exe"
PORTABLE_NAME = "AreaM2Launcher.exe"
MAIN_SERVER = "AreaM2.exaroton.me"   # основной сервер (используется, если в сборке сервер не указан)
ASSETS_DIR = Path(__file__).resolve().parent / "assets"
LINKS = [                            # кнопки в левой панели: (иконка в assets/, подпись, ссылка)
    ("discord", "Discord", "https://discord.gg/7RrZ9xrzXD"),
    ("youtube", "YouTube", "https://www.youtube.com/@AreaM2RP"),
]
BASE_DIR = Path(__file__).resolve().parent
BUILDS_FILE = BASE_DIR / "builds.json"                      # список разрешённых сборок (админ)
BUILDS_CACHE = Path.home() / ".simple_mc_launcher_builds.json"


# ======================================================================
#  Конфиг
# ======================================================================
def default_game_dir():
    """Куда ставить игру. Установленный лаунчер — в папку, выбранную в установщике (<папка>\\game),
    портативный .exe и запуск из исходников — в стандартную .minecraft."""
    app_dir = installed_dir()
    if app_dir:
        return str(app_dir / "game")
    return mll.utils.get_minecraft_directory()


def installed_dir():
    """Папка программы, если лаунчер поставлен установщиком, иначе None."""
    if getattr(sys, "frozen", False):
        app_dir = Path(sys.executable).resolve().parent
        if (app_dir / "unins000.exe").exists():
            return app_dir
    return None


def default_config():
    return {
        "accounts": [{"type": "offline", "name": "Player"}],
        "account": "Player · офлайн",
        "ms_client_id": "",
        "bg_rotate": True,
        "dir": default_game_dir(),
        "active": "",
        "ram": 0,                 # 0 = рекомендуемое значение сборки
        "autoconnect": True,
        "close_on_start": False,
    }


def load_builds(remote=True):
    """Список сборок, которые разрешено выбирать игроку.

    Источник — builds.json рядом с лаунчером. Если в нём задан "remote" (ссылка на GitHub),
    то при наличии связи список берётся оттуда (и кэшируется), а локальный файл игнорируется.
    Игрок в интерфейсе сборки создавать/менять не может."""
    try:
        data = json.loads(BUILDS_FILE.read_text(encoding="utf-8"))
    except Exception:
        data = {"builds": []}
    url = data.get("remote")
    if url:
        got = None
        if remote:
            try:
                r = requests.get(url, timeout=8)
                r.raise_for_status()
                got = r.json()
                BUILDS_CACHE.write_text(json.dumps(got, ensure_ascii=False), encoding="utf-8")
            except Exception:
                got = None
        if got is None and BUILDS_CACHE.exists():
            try:
                got = json.loads(BUILDS_CACHE.read_text(encoding="utf-8"))
            except Exception:
                got = None
        if got is not None:
            data = got
    out = []
    for b in data.get("builds", []):
        if not b.get("name") or not b.get("minecraft"):
            continue
        out.append({"id": b.get("id", ""), "name": b["name"], "minecraft": b["minecraft"],
                    "loader": b.get("loader", "vanilla"), "loader_version": b.get("loader_version", ""),
                    "ram": int(b.get("ram", 4)), "server": b.get("server", MAIN_SERVER),
                    "manifest": b.get("manifest", "")})
    return out


def load_config():
    cfg = default_config()
    try:
        saved = json.loads(CONFIG.read_text(encoding="utf-8"))
        # папку, записанную по умолчанию прежней версией, заменяем на папку установки
        if saved.get("dir") == mll.utils.get_minecraft_directory() and not saved.get("dir_chosen"):
            saved.pop("dir")
        cfg.update(saved)
    except Exception:
        pass
    return cfg


def save_config(cfg):
    CONFIG.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


# ======================================================================
#  Пинг сервера (Server List Ping)
# ======================================================================
def _varint(n):
    out = b""
    while True:
        b = n & 0x7F
        n >>= 7
        out += bytes([b | (0x80 if n else 0)])
        if not n:
            return out


def _read_varint(sock):
    r = 0
    for i in range(5):
        b = sock.recv(1)
        if not b:
            raise ConnectionError("closed")
        r |= (b[0] & 0x7F) << (7 * i)
        if not b[0] & 0x80:
            return r
    raise ValueError("varint too long")


def _recv_exact(sock, n):
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("closed")
        buf += chunk
    return buf


def _flatten_motd(d):
    if isinstance(d, str):
        text = d
    elif isinstance(d, dict):
        text = d.get("text", "") + "".join(_flatten_motd(e) for e in d.get("extra", []))
    elif isinstance(d, list):
        text = "".join(_flatten_motd(e) for e in d)
    else:
        text = ""
    out, skip = "", False
    for ch in text:  # убрать цветовые коды §x
        if skip:
            skip = False
        elif ch == "§":
            skip = True
        else:
            out += ch
    return out


def split_addr(addr):
    addr = addr.strip()
    if ":" in addr:
        h, p = addr.rsplit(":", 1)
        if p.isdigit():
            return h, int(p)
    return addr, 25565


def resolve_addr(addr):
    """Адрес сервера -> (куда подключаться, порт, имя для handshake).
    Как и игра, ищет SRV-запись _minecraft._tcp (так работают exaroton и многие хостинги), если порт не указан."""
    host, port = split_addr(addr)
    if not re.search(r":\d+$", addr.strip()):
        try:
            import dns.resolver
            r = next(iter(dns.resolver.resolve(f"_minecraft._tcp.{host}", "SRV", lifetime=4)))
            return str(r.target).rstrip("."), int(r.port), host
        except Exception:
            pass
    return host, port, host


def ping_server(addr, timeout=4):
    """Возвращает dict(online, max, motd, ping_ms, version) или бросает исключение."""
    conn_host, port, host = resolve_addr(addr)
    t0 = time.time()
    with socket.create_connection((conn_host, port), timeout=timeout) as s:
        s.settimeout(timeout)
        ms = int((time.time() - t0) * 1000)
        hb = host.encode("utf-8")
        data = _varint(0) + _varint(767) + _varint(len(hb)) + hb + struct.pack(">H", port) + _varint(1)
        s.sendall(_varint(len(data)) + data)
        s.sendall(_varint(1) + b"\x00")
        _read_varint(s)  # длина пакета
        _read_varint(s)  # id пакета
        ln = _read_varint(s)
        js = json.loads(_recv_exact(s, ln).decode("utf-8", "replace"))
    pl = js.get("players", {})
    return {
        "online": pl.get("online", 0),
        "max": pl.get("max", 0),
        "motd": _flatten_motd(js.get("description", "")).strip(),
        "ping": ms,
        "version": _flatten_motd(js.get("version", {}).get("name", "")).strip(),
    }


# ======================================================================
#  Аккаунты: офлайн, Microsoft, Ely.by
# ======================================================================
ACC_TYPES = {"offline": "офлайн", "microsoft": "Microsoft", "elyby": "Ely.by"}
ELY_API = "https://authserver.ely.by"


def acc_key(a):
    return f"{a['name']} · {ACC_TYPES[a['type']]}"


def valid_nick(n):
    return bool(n) and n.isascii() and n.replace("_", "").isalnum() and len(n) <= 16


def offline_uuid(name):
    return str(uuid.uuid3(uuid.NAMESPACE_OID, "OfflinePlayer:" + name))


def ms_login(client_id, timeout=180):
    """Вход через Microsoft: браузер + локальный redirect (OAuth, PKCE)."""
    ma = mll.microsoft_account
    srv = HTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
    port = srv.server_address[1]
    redirect = f"http://localhost:{port}"
    srv.RequestHandlerClass = _make_handler(srv)
    srv.result = None
    srv.timeout = 3
    url, state, verifier = ma.get_secure_login_data(client_id, redirect)
    webbrowser.open(url)
    deadline = time.time() + timeout
    while srv.result is None and time.time() < deadline:
        srv.handle_request()
    srv.server_close()
    if srv.result is None:
        raise TimeoutError("Время входа истекло")
    code = ma.parse_auth_code_url(redirect + srv.result, state)
    res = ma.complete_login(client_id, None, redirect, code, verifier)
    if "access_token" not in res:
        raise RuntimeError(f"Microsoft не вернул профиль: {res.get('errorMessage') or res.get('error') or res}")
    return {"type": "microsoft", "name": res["name"], "uuid": res["id"],
            "refresh_token": res["refresh_token"]}


def _make_handler(srv):
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            if "code=" in self.path or "error=" in self.path:
                srv.result = self.path
            body = "<html><meta charset='utf-8'><body style='font-family:sans-serif;background:#0f1117;color:#e8eaf0;text-align:center;padding-top:80px'><h2>Готово!</h2><p>Можно закрыть вкладку и вернуться в лаунчер.</p></body></html>".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass
    return H


def ms_refresh(acc, client_id):
    res = mll.microsoft_account.complete_refresh(client_id, None, None, acc["refresh_token"])
    if "access_token" not in res:
        raise RuntimeError("Сессия Microsoft истекла — войдите заново (Аккаунты)")
    acc["refresh_token"] = res.get("refresh_token", acc["refresh_token"])
    acc["name"], acc["uuid"] = res["name"], res["id"]
    return res["access_token"]


def _ely_post(path, payload):
    r = requests.post(ELY_API + path, json=payload, timeout=15)
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code >= 400:
        msg = data.get("errorMessage") or data.get("error") or f"HTTP {r.status_code}"
        if "two factor" in msg.lower():
            msg += " — введите пароль в виде «пароль:код_из_приложения»"
        raise RuntimeError(f"Ely.by: {msg}")
    return data


def ely_login(user, password):
    data = _ely_post("/auth/authenticate", {"username": user, "password": password,
                                            "clientToken": uuid.uuid4().hex, "requestUser": False})
    prof = data["selectedProfile"]
    return {"type": "elyby", "name": prof["name"], "uuid": prof["id"],
            "access_token": data["accessToken"], "client_token": data["clientToken"]}


def ely_refresh(acc):
    data = _ely_post("/auth/refresh", {"accessToken": acc["access_token"],
                                       "clientToken": acc["client_token"], "requestUser": False})
    acc["access_token"] = data["accessToken"]
    return acc["access_token"]


def ensure_authlib_injector(mc_dir):
    jar = Path(mc_dir) / "authlib-injector.jar"
    if not jar.exists():
        meta = requests.get("https://authlib-injector.yushi.moe/artifact/latest.json", timeout=15).json()
        data = requests.get(meta["download_url"], timeout=60).content
        jar.write_bytes(data)
    return jar


def auth_options(acc, cfg):
    """Возвращает (options для mll, дополнительные JVM-аргументы). Обновляет токены."""
    if acc["type"] == "offline":
        return {"username": acc["name"], "uuid": offline_uuid(acc["name"]), "token": "0"}, []
    if acc["type"] == "microsoft":
        if not cfg.get("ms_client_id"):
            raise RuntimeError("Не задан Client ID приложения Azure (Аккаунты)")
        token = ms_refresh(acc, cfg["ms_client_id"])
        return {"username": acc["name"], "uuid": acc["uuid"], "token": token}, []
    token = ely_refresh(acc)
    jar = ensure_authlib_injector(cfg["dir"])
    return ({"username": acc["name"], "uuid": acc["uuid"], "token": token},
            [f"-javaagent:{jar}=ely.by"])


# ======================================================================
#  Обновление сборки по манифесту (GitHub)
# ======================================================================
import hashlib
import urllib.parse
import zipfile

STATE_FILE = ".pack_state.json"


def _url_ok(u):
    p = urllib.parse.urlparse(u)
    return p.scheme == "https" or (p.scheme == "http" and p.hostname in ("localhost", "127.0.0.1"))


def _safe_target(root: Path, rel: str) -> Path:
    root = root.resolve()
    p = (root / rel).resolve()
    if root not in p.parents:
        raise ValueError(f"Недопустимый путь в манифесте: {rel}")
    return p


def _sha256(path: Path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch_manifest(url):
    if not _url_ok(url):
        raise ValueError("Ссылка на манифест должна начинаться с https://")
    r = requests.get(url, timeout=15)
    r.raise_for_status()
    m = r.json()
    if "pack_version" not in m or not isinstance(m.get("files"), list):
        raise ValueError("Некорректный манифест")
    return m


def load_manifest(src):
    """Манифест из URL (GitHub) или с диска (путь от папки лаунчера). -> (манифест, папка_с_файлами | None)"""
    if src.lower().startswith(("http://", "https://")):
        return fetch_manifest(src), None
    p = Path(src)
    p = p if p.is_absolute() else BASE_DIR / p
    m = json.loads(p.read_text(encoding="utf-8"))
    if "pack_version" not in m or not isinstance(m.get("files"), list):
        raise ValueError("Некорректный манифест")
    return m, p.parent


def local_pack_version(game_dir: Path):
    try:
        return json.loads((game_dir / STATE_FILE).read_text(encoding="utf-8")).get("pack_version")
    except Exception:
        return None


SLOW_BYTES_PER_SEC = 200_000     # медленнее этого дольше SLOW_AFTER секунд — пробуем запасной источник
SLOW_AFTER = 15


class _TooSlow(Exception):
    pass


def _download(urls, part: Path, attempts=6, on_progress=None):
    """Скачать в part. urls — адрес или список (основной, запасные). При обрыве повторяет и докачивает,
    при обрыве или низкой скорости переходит к следующему источнику."""
    urls = [urls] if isinstance(urls, str) else list(urls)
    part.unlink(missing_ok=True)
    source = 0
    for n in range(1, attempts + 1):
        url = urls[source]
        have = part.stat().st_size if part.exists() else 0
        headers = {"Range": f"bytes={have}-", "Accept-Encoding": "identity"} if have else {}
        try:
            with requests.get(url, stream=True, timeout=30, headers=headers) as r:
                r.raise_for_status()
                resume = bool(have) and r.status_code == 206
                done = have if resume else 0
                start, begin, shown = time.monotonic(), done, 0.0
                with open(part, "ab" if resume else "wb") as out:
                    for chunk in r.iter_content(1 << 16):
                        out.write(chunk)
                        done += len(chunk)
                        now = time.monotonic()
                        speed = (done - begin) / max(now - start, 0.001)
                        if on_progress and now - shown >= 0.3:
                            shown = now
                            on_progress(done, speed)
                        if source + 1 < len(urls) and now - start > SLOW_AFTER and speed < SLOW_BYTES_PER_SEC:
                            raise _TooSlow()
            return
        except _TooSlow:
            source += 1
        except requests.RequestException as e:
            last = n == attempts
            missing = isinstance(e, requests.HTTPError)
            if last:
                raise
            source = (source + 1) % len(urls)
            if not missing:
                time.sleep(min(2 * n, 10))
    raise RuntimeError(f"Не удалось скачать {part.stem}")


def instance_name(b):
    return "".join(c if c.isalnum() or c in "-_" else "_" for c in (b.get("id") or b["name"]))


def version_tuple(v):
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3])


def update_asset():
    """Какой файл релиза подходит этой копии лаунчера."""
    return SETUP_NAME if installed_dir() or not getattr(sys, "frozen", False) else PORTABLE_NAME


def find_update():
    """Новый релиз лаунчера на GitHub -> dict(version, url, sha256) или None."""
    r = requests.get(UPDATE_API, timeout=10, headers={"Accept": "application/vnd.github+json"})
    r.raise_for_status()
    rel = r.json()
    ver = rel.get("tag_name", "").lstrip("v")
    if version_tuple(ver) <= version_tuple(APP_VERSION):
        return None
    for a in rel.get("assets", []):
        digest = a.get("digest") or ""
        if a.get("name") == update_asset() and digest.startswith("sha256:") and _url_ok(a["browser_download_url"]):
            return {"version": ver, "url": a["browser_download_url"], "sha256": digest[7:].lower()}
    return None


def download_update(upd):
    """Скачать файл новой версии и проверить контрольную сумму."""
    setup = Path(tempfile.mkdtemp(prefix="aream2-update-")) / update_asset()
    _download(upd["url"], setup)
    if _sha256(setup) != upd["sha256"]:
        setup.unlink(missing_ok=True)
        raise RuntimeError("Контрольная сумма обновления не совпала")
    return setup


def start_installer(setup: Path, app_dir: Path):
    """Тихая установка поверх; установщик сам перезапустит лаунчер."""
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    subprocess.Popen([str(setup), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS",
                      f"/DIR={app_dir}"], env=env)


# ---------- удаление лаунчера ----------
SHARED_DIRS = ("assets", "libraries", "runtime", "versions", "installers", "launcher_profiles.json")
PLAYER_DATA = ("saves", "screenshots")


def note_game_dir(cfg, mc_dir):
    """До первой установки запомнить, какие общие папки создаст именно лаунчер (чтобы потом удалить только их)."""
    mc = Path(mc_dir)
    dirs = cfg.setdefault("game_dirs", [])
    if str(mc) not in dirs:
        dirs.append(str(mc))
    made = cfg.setdefault("created", {}).setdefault(str(mc), [])
    made += [n for n in SHARED_DIRS if n not in made and not (mc / n).exists()]


def uninstall_targets(cfg, builds):
    """Что удалить из папок игры. Чужое (другие сборки, файлы официального лаунчера) не трогаем."""
    app_dir = installed_dir()
    vanilla = Path(mll.utils.get_minecraft_directory()).resolve()
    own = (app_dir / "game").resolve() if app_dir else None
    dirs = {Path(d).resolve() for d in [cfg.get("dir"), str(vanilla), *cfg.get("game_dirs", [])] if d}
    if own:
        dirs.add(own)
    created = {str(Path(k).resolve()): v for k, v in cfg.get("created", {}).items()}
    out = []
    for mc in sorted(dirs):
        if mc == own:                                    # папка целиком принадлежит лаунчеру
            out.append(mc)
            continue
        mine = [b for b in builds if (mc / "instances" / instance_name(b)).exists()]
        for b in mine:                                   # только там, где есть наша сборка
            out.append(mc / "instances" / instance_name(b))
            if b.get("loader") == "neoforge" and b.get("loader_version"):
                nf = b["loader_version"]
                out += [mc / "versions" / f"neoforge-{nf}", mc / "installers" / f"neoforge-{nf}-installer.jar"]
        if mine:
            out.append(mc / "authlib-injector.jar")
        if mc != vanilla:                                # в общей .minecraft библиотеки нужны и другим
            out += [mc / n for n in created.get(str(mc), [])]
    return [p for p in out if p.exists()]


def _rmtree(path: Path, keep_player_data: bool):
    """Удалить файл/папку. Ссылки и junction не обходим. Миры и скриншоты при желании остаются."""
    if path.is_symlink() or (hasattr(os.path, "isjunction") and os.path.isjunction(path)):
        path.unlink() if path.is_symlink() else os.rmdir(path)
        return
    if path.is_file():
        path.unlink()
        return
    for child in list(path.iterdir()):
        if keep_player_data and child.name in PLAYER_DATA and child.is_dir() and any(child.iterdir()):
            continue
        _rmtree(child, keep_player_data)
    if not any(path.iterdir()):
        path.rmdir()


def remove_data(targets, keep_player_data):
    """-> список того, что удалить не вышло."""
    failed = []
    for t in targets:
        try:
            if t.exists():
                _rmtree(t, keep_player_data)
        except OSError as e:
            failed.append(f"{t}: {e.strerror}")
    for f in (CONFIG, BUILDS_CACHE):
        f.unlink(missing_ok=True)
    for d in Path(tempfile.gettempdir()).glob("aream2-update-*"):
        shutil.rmtree(d, ignore_errors=True)
    return failed


def remove_program():
    """Удалить сам лаунчер после его закрытия (установленный — через деинсталлятор, портативный — файл .exe)."""
    app_dir = installed_dir()
    if app_dir:
        action = f'"{app_dir / "unins000.exe"}" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART'
    elif getattr(sys, "frozen", False):
        action = f'del /f /q "{Path(sys.executable).resolve()}"'
    else:
        return                                           # запуск из исходников: код не удаляем
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    subprocess.Popen(f'cmd /s /c "ping 127.0.0.1 -n 5 >nul & {action}"', env=env, cwd=tempfile.gettempdir(),
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def replace_portable(new: Path, exe: Path):
    """Подменить запущенный .exe новым (переименовать работающий файл Windows разрешает) и запустить его."""
    old = exe.with_name(exe.stem + ".old.exe")
    old.unlink(missing_ok=True)
    staged = exe.with_name(exe.stem + ".new.exe")
    shutil.move(str(new), staged)
    exe.rename(old)
    try:
        staged.rename(exe)
    except OSError:
        old.rename(exe)
        raise
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    subprocess.Popen([str(exe)], env=env, cwd=str(exe.parent))


def cleanup_old_exe():
    if getattr(sys, "frozen", False) and not installed_dir():
        exe = Path(sys.executable).resolve()
        try:
            exe.with_name(exe.stem + ".old.exe").unlink(missing_ok=True)
        except OSError:
            pass                                  # старый процесс ещё закрывается — удалим в следующий раз


def sync_pack(url, game_dir: Path, progress=lambda text, frac: None):
    """Привести папку сборки в соответствие с манифестом. Возвращает манифест."""
    m, local_root = load_manifest(url)
    game_dir.mkdir(parents=True, exist_ok=True)
    try:
        old = json.loads((game_dir / STATE_FILE).read_text(encoding="utf-8")).get("files", {})
    except Exception:
        old = {}
    base = (m.get("base_url") or "").rstrip("/")
    files = m["files"]
    new_state = {}
    mirror = (m.get("mirror_base") or "").rstrip("/")
    total = sum(f.get("size", 0) for f in files) or 1
    passed = 0
    for i, f in enumerate(files):
        rel, sha = f["path"], f["sha256"].lower()
        target = _safe_target(game_dir, rel)
        new_state[rel] = sha
        size, before = f.get("size", 0), passed
        passed += size
        progress(f"Сборка: {rel}", before / total)
        if target.exists():
            if f.get("overwrite", True) is False:      # файл игрока (конфиги) — не трогаем
                continue
            if _sha256(target) == sha:
                continue
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_suffix(target.suffix + ".part")
        src = f.get("url") or (base + "/" + urllib.parse.quote(rel) if base else None)
        if src:
            if not _url_ok(src):
                raise ValueError(f"Небезопасная ссылка для {rel}")
            urls = [src] + ([f"{mirror}/{sha}.bin"] if mirror and _url_ok(mirror) else [])
            name = rel.rsplit("/", 1)[-1]

            def show(done, speed, name=name, size=size, before=before, n=i + 1):
                progress(f"Скачиваю {n}/{len(files)}: {name} — {done / 1e6:.1f} из {size / 1e6:.1f} МБ, "
                         f"{speed / 1e6:.2f} МБ/с", min((before + done) / total, 1))
            _download(urls, part, on_progress=show)
        elif local_root is not None:                       # локальная сборка: копируем из папки манифеста
            shutil.copyfile(_safe_target(local_root, rel), part)
        else:
            raise ValueError(f"Нет источника для {rel}")
        if _sha256(part) != sha:
            part.unlink(missing_ok=True)
            raise RuntimeError(f"Контрольная сумма не совпала: {rel}")
        part.replace(target)
    # удалить то, что убрали из сборки
    for rel in set(old) - set(new_state) | set(m.get("remove", [])):
        try:
            _safe_target(game_dir, rel).unlink(missing_ok=True)
        except (ValueError, OSError):
            pass
    (game_dir / STATE_FILE).write_text(
        json.dumps({"pack_version": m["pack_version"], "files": new_state}, indent=1), encoding="utf-8")
    return m


# ======================================================================
#  NeoForge
# ======================================================================
NEO_MAVEN = "https://maven.neoforged.net/releases/net/neoforged/neoforge"


def neoforge_latest(mc_ver):
    """Последняя стабильная версия NeoForge для данной версии Minecraft (1.21.1 -> 21.1.x)."""
    parts = mc_ver.split(".")
    prefix = f"{parts[1]}.{parts[2] if len(parts) > 2 else 0}."
    xml = requests.get(NEO_MAVEN + "/maven-metadata.xml", timeout=20).text
    vs = [v for v in re.findall(r"<version>([^<]+)</version>", xml) if v.startswith(prefix) and "-" not in v]
    if not vs:
        raise RuntimeError(f"Для Minecraft {mc_ver} нет версий NeoForge")
    return max(vs, key=lambda v: [int(x) for x in v.split(".")[:3]])


def neoforge_files(mc_dir, nf_ver):
    """Файлы игры, которые установщик NeoForge готовит в конце. None, если версия ещё не описана."""
    try:
        meta = json.loads((Path(mc_dir) / "versions" / f"neoforge-{nf_ver}" / f"neoforge-{nf_ver}.json")
                          .read_text(encoding="utf-8"))
        args = meta["arguments"]["game"]
        value = lambda key: args[args.index(key) + 1]
        client = f"{value('--fml.mcVersion')}-{value('--fml.neoFormVersion')}"
    except Exception:
        return None
    libs = Path(mc_dir) / "libraries"
    mc = libs / "net" / "minecraft" / "client" / client
    return [mc / f"client-{client}-srg.jar", mc / f"client-{client}-extra.jar",
            libs / "net" / "neoforged" / "neoforge" / nf_ver / f"neoforge-{nf_ver}-client.jar"]


def jar_ok(path: Path):
    """Jar на месте и не обрезан."""
    try:
        with zipfile.ZipFile(path) as z:
            return bool(z.namelist())
    except (OSError, zipfile.BadZipFile):
        return False


def ensure_neoforge(mc_ver, nf_ver, mc_dir, cb, status=lambda t: None):
    """Установить Minecraft + NeoForge (официальный установщик с maven.neoforged.net). -> id версии для запуска."""
    vid = f"neoforge-{nf_ver}"
    def has():
        # одного файла версии мало: он появляется и при прерванной установке
        files = neoforge_files(mc_dir, nf_ver)
        return bool(files) and all(jar_ok(f) for f in files)

    if has():
        return vid
    for f in neoforge_files(mc_dir, nf_ver) or []:      # убрать недописанные, чтобы установщик сделал заново
        if f.exists() and not jar_ok(f):
            f.unlink()
    status(f"Установка Minecraft {mc_ver}…")
    mll.install.install_minecraft_version(mc_ver, mc_dir, callback=cb)
    status(f"Установка NeoForge {nf_ver}…")
    installer = Path(mc_dir) / "installers" / f"neoforge-{nf_ver}-installer.jar"
    if not installer.exists():
        installer.parent.mkdir(parents=True, exist_ok=True)
        r = requests.get(f"{NEO_MAVEN}/{nf_ver}/neoforge-{nf_ver}-installer.jar", timeout=60)
        r.raise_for_status()
        installer.write_bytes(r.content)
    prof = Path(mc_dir) / "launcher_profiles.json"       # установщик требует этот файл
    if not prof.exists():
        prof.write_text('{"profiles": {}, "version": 3}', encoding="utf-8")
    java = None
    try:
        java = mll.runtime.get_executable_path("java-runtime-delta", mc_dir)   # Java 21 от Mojang
    except Exception:
        pass
    # Java берёт доверенные сертификаты из системного хранилища Windows (как и Python через truststore)
    trust = ["-Djavax.net.ssl.trustStoreType=WINDOWS-ROOT"] if sys.platform == "win32" else []
    res = subprocess.run([java or "java", *trust, "-jar", str(installer), "--installClient", str(mc_dir)],
                         capture_output=True, text=True, timeout=1200,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if res.returncode != 0 or not has():
        raise RuntimeError("Установщик NeoForge: " + (res.stdout + res.stderr)[-500:])
    return vid


# ======================================================================
#  Список серверов (servers.dat, формат NBT)
# ======================================================================
SERVER_NAME = "Участок M2 | SCP RP"
_NBT_FIXED = {1: 1, 2: 2, 3: 4, 4: 8, 5: 4, 6: 8}      # типы фиксированной длины
_NBT_ARRAY = {7: 1, 11: 4, 12: 8}                      # массивы: длина элемента


def _nbt_read(buf, pos, t):
    """-> (значение, новая позиция). compound = {имя(bytes): (тип, значение)}, list = (тип, [значения])."""
    def take(n):
        nonlocal pos
        if n < 0 or pos + n > len(buf):
            raise ValueError("повреждённый NBT")
        pos += n
        return buf[pos - n:pos]
    if t in _NBT_FIXED:
        return take(_NBT_FIXED[t]), pos
    if t == 8:
        return take(struct.unpack(">H", take(2))[0]), pos
    if t in _NBT_ARRAY:
        n = take(4)
        return n + take(struct.unpack(">i", n)[0] * _NBT_ARRAY[t]), pos
    if t == 9:
        et = take(1)[0]
        items = []
        for _ in range(struct.unpack(">i", take(4))[0]):
            v, pos = _nbt_read(buf, pos, et)
            items.append(v)
        return (et, items), pos
    if t == 10:
        d = {}
        while True:
            ct = take(1)[0]
            if ct == 0:
                return d, pos
            name = take(struct.unpack(">H", take(2))[0])
            v, pos = _nbt_read(buf, pos, ct)
            d[name] = (ct, v)
    raise ValueError("неизвестный тип NBT")


def _nbt_write(t, v):
    if t in _NBT_FIXED or t in _NBT_ARRAY:
        return v
    if t == 8:
        return struct.pack(">H", len(v)) + v
    if t == 9:
        et, items = v
        return bytes([et]) + struct.pack(">i", len(items)) + b"".join(_nbt_write(et, x) for x in items)
    out = b"".join(bytes([ct]) + _nbt_write(8, name) + _nbt_write(ct, x) for name, (ct, x) in v.items())
    return out + b"\x00"


def ensure_server(game_dir: Path, ip=MAIN_SERVER, name=SERVER_NAME):
    """Сервер всегда первый в списке «Сетевая игра»; остальные записи игрока сохраняются."""
    path = game_dir / "servers.dat"
    root = {}
    if path.exists():
        try:
            data = path.read_bytes()
            if data[:1] != b"\x0a":
                raise ValueError("не NBT")
            n = struct.unpack(">H", data[1:3])[0]
            root, _ = _nbt_read(data, 3 + n, 10)
        except Exception:
            shutil.copyfile(path, path.with_suffix(".dat.bak"))   # не теряем непонятный файл
            root = {}
    _, (etype, servers) = root.get(b"servers", (9, (10, [])))
    if etype != 10:
        servers = []
    norm = lambda a: a.lower().removesuffix(b":25565")
    mine = norm(ip.encode())
    entry = next((e for e in servers if norm(e.get(b"ip", (8, b""))[1]) == mine), {})
    entry = dict(entry)
    entry[b"name"] = (8, name.encode("utf-8"))
    entry[b"ip"] = (8, ip.encode("utf-8"))
    entry.pop(b"hidden", None)
    rest = [e for e in servers if norm(e.get(b"ip", (8, b""))[1]) != mine]
    root[b"servers"] = (9, (10, [entry] + rest))
    game_dir.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".dat.tmp")
    tmp.write_bytes(b"\x0a\x00\x00" + _nbt_write(10, root))
    tmp.replace(path)


BG_DIR = Path(__file__).resolve().parent / "backgrounds"   # сюда можно класть свои картинки


class Backdrop:
    """Фон-слайдшоу. Tk не умеет прозрачные виджеты, поэтому «прозрачные» области
    (панели-подложки) показывают вырезку из общей картинки по своим координатам."""
    DIM = 0.5           # затемнение (1 = без затемнения)
    INTERVAL = 9000     # мс между сменами
    STEPS = 12          # кадров плавной смены

    def __init__(self, app):
        self.app = app
        self.panes = []
        self.imgs = []
        self.idx = 0
        self.cur = None
        self.token = 0
        self.job = None
        if BG_DIR.exists():
            for p in sorted(BG_DIR.iterdir()):
                if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"):
                    try:
                        im = Image.open(p).convert("RGB")
                        im.thumbnail((1920, 1080))
                        self.imgs.append(im)
                    except Exception:
                        pass

    def pane(self, parent):
        """Рамка, внутри которой лежит метка-фон под всеми остальными виджетами."""
        fr = tk.Frame(parent, bg=BG, bd=0, highlightthickness=0)
        lbl = tk.Label(fr, bg=BG, bd=0, highlightthickness=0)
        lbl.place(x=0, y=0, relwidth=1, relheight=1)
        lbl.lower()
        fr.bg_label = lbl
        self.panes.append(fr)
        return fr

    def _compose(self, im, w, h):
        s = max(w / im.width, h / im.height)
        r = im.resize((max(1, round(im.width * s)), max(1, round(im.height * s))), Image.LANCZOS)
        x, y = (r.width - w) // 2, (r.height - h) // 2
        r = r.crop((x, y, x + w, y + h)).filter(ImageFilter.GaussianBlur(1.2))
        return ImageEnhance.Brightness(r).enhance(self.DIM)

    def _paint(self, pane, frame):
        if not pane.winfo_ismapped():
            return
        w, h = pane.winfo_width(), pane.winfo_height()
        if w < 2 or h < 2:
            return
        x = pane.winfo_rootx() - self.app.winfo_rootx()
        y = pane.winfo_rooty() - self.app.winfo_rooty()
        photo = ImageTk.PhotoImage(frame.crop((x, y, x + w, y + h)))
        pane.bg_label.configure(image=photo)
        pane.bg_label.image = photo

    def paint_all(self, frame=None):
        frame = frame or self.cur
        if frame is None:
            return
        for pane in self.panes:
            self._paint(pane, frame)

    def relayout(self):
        """Окно изменило размер: пересобрать текущий кадр."""
        if not self.imgs:
            return
        w, h = self.app.winfo_width(), self.app.winfo_height()
        if w < 100 or h < 100:
            return
        self.token += 1                                   # прервать идущую смену
        self.cur = self._compose(self.imgs[self.idx], w, h)
        self.paint_all()
        self._schedule()

    def _schedule(self):
        if self.job:
            self.app.after_cancel(self.job)
            self.job = None
        if len(self.imgs) > 1 and self.app.cfg.get("bg_rotate", True):
            self.job = self.app.after(self.INTERVAL, self._next)

    def _next(self):
        self.job = None
        if not self.app.cfg.get("bg_rotate", True) or self.cur is None:
            return self._schedule()
        nidx = (self.idx + 1) % len(self.imgs)
        nxt = self._compose(self.imgs[nidx], *self.cur.size)
        self.token += 1
        self._fade(self.token, nidx, nxt, 1)

    def _fade(self, token, nidx, nxt, step):
        if token != self.token:
            return
        if step > self.STEPS:
            self.idx, self.cur = nidx, nxt
            return self._schedule()
        self.paint_all(Image.blend(self.cur, nxt, step / self.STEPS))
        self.app.after(35, lambda: self._fade(token, nidx, nxt, step + 1))


class App(ctk.CTk):
    def __init__(self):
        super().__init__(fg_color=BG)
        self.backdrop = Backdrop(self)
        ctk.set_appearance_mode("dark")
        self.title("Minecraft Launcher")
        try:                                   # своя иконка окна и панели задач
            self.iconbitmap(str(ASSETS_DIR / "icon.ico"))
        except Exception:
            pass
        self.geometry("980x620")
        self.minsize(900, 580)
        self.cfg = load_config()
        self.builds = load_builds(remote=False)   # разрешённые сборки (игрок их не меняет)
        self.busy = False
        self.server_info = None
        self.ping_gen = 0

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self.build_sidebar()

        self.pages = {}
        container = ctk.CTkFrame(self, fg_color=BG, corner_radius=0)
        container.grid(row=0, column=1, sticky="nsew")
        container.grid_columnconfigure(0, weight=1)
        container.grid_rowconfigure(0, weight=1)
        for name, builder in (("play", self.build_play), ("accounts", self.build_accounts),
                              ("launcher", self.build_launcher)):
            f = self.backdrop.pane(container)           # страница = подложка с фоном
            f.grid(row=0, column=0, sticky="nsew")
            inner = self.backdrop.pane(f)               # внутренняя подложка с отступами
            inner.pack(fill="both", expand=True, padx=18, pady=18)
            builder(inner)
            self.pages[name] = f
        self.show("play")
        self._cfg_job = None
        self.bind("<Configure>", self.on_window_configure)
        self.after(250, self.backdrop.relayout)
        self.refresh_build_menus()
        self.refresh_accounts()
        self.set_status("Готово к запуску." if self.builds else "Нет доступных сборок (проверьте builds.json)")
        self.check_pack_update()
        threading.Thread(target=self.refresh_remote_builds, daemon=True).start()
        threading.Thread(target=self.check_launcher_update, daemon=True).start()
        self.after(300, self.start_ping_loop)

    # ---------- каркас ----------
    def build_sidebar(self):
        sb = ctk.CTkFrame(self, fg_color=PANEL, corner_radius=0, width=210)
        sb.grid(row=0, column=0, sticky="nsw")
        sb.grid_propagate(False)
        try:
            logo = Image.open(ASSETS_DIR / "scp.png")
            self.logo_img = ctk.CTkImage(light_image=logo, dark_image=logo, size=(56, 56))
            ctk.CTkLabel(sb, text="", image=self.logo_img).pack(pady=(22, 6))
        except Exception:
            pass
        ctk.CTkLabel(sb, text="КУБС-М2 SCP RP", font=(FONT, 18, "bold"), text_color=ACCENT).pack(pady=(0, 2))
        ctk.CTkLabel(sb, text="LAUNCHER", font=(FONT, 11), text_color=MUTED).pack(pady=(0, 18))
        self.nav = {}
        for key, label in (("play", "▶   Играть"), ("accounts", "☻   Аккаунты"),
                           ("launcher", "☰   Лаунчер")):
            b = ctk.CTkButton(sb, text=label, anchor="w", height=42, corner_radius=10,
                              font=(FONT, 14), fg_color="transparent", hover_color=PANEL2,
                              text_color=TEXT, command=lambda k=key: self.show(k))
            b.pack(fill="x", padx=14, pady=3)
            self.nav[key] = b
        self.sb_acc = ctk.CTkLabel(sb, text="", font=(FONT, 11), text_color=MUTED)
        ctk.CTkLabel(sb, text=f"версия {APP_VERSION}", font=(FONT, 10), text_color=MUTED, height=16).pack(
            side="bottom", pady=(0, 6))
        self.sb_acc.pack(side="bottom", pady=(8, 0))

        # квадратные кнопки-ссылки: Discord и YouTube
        links = ctk.CTkFrame(sb, fg_color="transparent")
        links.pack(side="bottom", pady=(0, 4))
        self.link_imgs = []
        for icon, text, url in LINKS:
            try:
                im = Image.open(ASSETS_DIR / f"{icon}.png")
                img = ctk.CTkImage(light_image=im, dark_image=im, size=(30, 30))
                self.link_imgs.append(img)
            except Exception:
                img = None
            ctk.CTkButton(links, text="" if img else text, image=img, width=50, height=50, corner_radius=8,
                          fg_color=PANEL2, hover_color="#2a2f3d",
                          command=lambda u=url: webbrowser.open(u)).pack(side="left", padx=6)

        # появляется, только если на GitHub есть новая версия лаунчера
        self.upd_btn = ctk.CTkButton(sb, height=40, corner_radius=10, font=(FONT, 13, "bold"),
                                     fg_color=ACCENT, hover_color=ACCENT_H, text_color="#06210f")

    # ---------- обновление самого лаунчера ----------
    def check_launcher_update(self):
        time.sleep(1)
        cleanup_old_exe()
        try:
            upd = find_update()
        except Exception:
            return                       # нет связи с GitHub — просто играем на текущей версии
        if upd:
            self.ui(lambda: self.on_update_found(upd))

    def on_update_found(self, upd):
        self.upd_btn.configure(text=f"⬆  Обновить до {upd['version']}", command=lambda: self.do_update(upd))
        self.upd_btn.pack(side="bottom", fill="x", padx=14, pady=(0, 10))
        # ставим сами. Не мешаем запущенной игре и не повторяем по кругу неудавшуюся версию
        if getattr(sys, "frozen", False) and not self.busy and self.cfg.get("update_tried") != upd["version"]:
            self.cfg["update_tried"] = upd["version"]
            save_config(self.cfg)
            self.do_update(upd)

    def do_update(self, upd):
        if not getattr(sys, "frozen", False):        # запуск из исходников
            return webbrowser.open(RELEASES_PAGE)
        if self.busy:
            return messagebox.showinfo("Обновление", "Сначала закройте игру.")
        app_dir = installed_dir()
        self.busy = True
        self.upd_btn.configure(state="disabled", text="Обновление…")
        self.play_btn.configure(state="disabled")
        self.set_status(f"Обновляю лаунчер до {upd['version']}, он сам перезапустится…")

        def failed(msg):
            self.busy = False
            self.play_btn.configure(state="normal")
            self.upd_btn.configure(state="normal", text=f"⬆  Обновить до {upd['version']}")
            self.set_status(f"Не удалось обновить лаунчер: {msg}")

        def apply(new):
            try:
                if app_dir:
                    start_installer(new, app_dir)
                else:
                    replace_portable(new, Path(sys.executable).resolve())
                self.destroy()
            except Exception as e:
                failed(str(e))

        def work():
            try:
                new = download_update(upd)
                self.ui(lambda: apply(new))
            except Exception as e:
                self.ui(lambda msg=str(e): failed(msg))
        threading.Thread(target=work, daemon=True).start()

    def on_window_configure(self, e):
        if e.widget is not self:
            return
        if self._cfg_job:
            self.after_cancel(self._cfg_job)
        self._cfg_job = self.after(150, self.backdrop.relayout)

    def show(self, key):
        for k, b in self.nav.items():
            b.configure(fg_color=PANEL2 if k == key else "transparent")
        self.pages[key].tkraise()
        self.after(60, self.backdrop.paint_all)

    def card(self, parent, **kw):
        # corner_radius=0: у скруглённых углов Tk рисует сплошной фон, он испортил бы картинку позади
        return ctk.CTkFrame(parent, fg_color=PANEL, corner_radius=0, **kw)

    def heading(self, parent, text, sub=""):
        h = self.card(parent)
        h.pack(fill="x", pady=(0, 14))
        ctk.CTkLabel(h, text=text, font=(FONT, 26, "bold"), text_color=TEXT).pack(
            anchor="w", padx=22, pady=(14, 0 if sub else 14))
        s = ctk.CTkLabel(h, text=sub, font=(FONT, 13), text_color=MUTED)
        if sub:
            s.pack(anchor="w", padx=22, pady=(0, 14))
        return s

    # ---------- страница «Играть» ----------
    def build_play(self, p):
        self.heading(p, "Играть", "Выберите сборку и заходите на сервер")

        # карточка сервера
        sc = self.card(p)
        sc.pack(fill="x", pady=(0, 14))
        sc.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(sc, text="🖥", font=(FONT, 40)).grid(row=0, column=0, rowspan=3, padx=22, pady=18)
        self.srv_name = ctk.CTkLabel(sc, text="—", font=(FONT, 18, "bold"), text_color=TEXT, anchor="w")
        self.srv_name.grid(row=0, column=1, sticky="w", pady=(18, 0))
        self.srv_motd = ctk.CTkLabel(sc, text="", font=(FONT, 12), text_color=MUTED, anchor="w",
                                     justify="left", wraplength=420)
        self.srv_motd.grid(row=1, column=1, sticky="w")
        self.srv_ping = ctk.CTkLabel(sc, text="", font=(FONT, 12), text_color=MUTED, anchor="w")
        self.srv_ping.grid(row=2, column=1, sticky="w", pady=(0, 18))
        pill = ctk.CTkFrame(sc, fg_color=PANEL2, corner_radius=14)
        pill.grid(row=0, column=2, rowspan=3, padx=22)
        self.srv_dot = ctk.CTkLabel(pill, text="●", font=(FONT, 14), text_color=MUTED)
        self.srv_dot.pack(side="left", padx=(16, 4), pady=12)
        self.srv_online = ctk.CTkLabel(pill, text="…", font=(FONT, 20, "bold"), text_color=TEXT)
        self.srv_online.pack(side="left", padx=(0, 4))
        ctk.CTkLabel(pill, text="онлайн", font=(FONT, 12), text_color=MUTED).pack(side="left", padx=(0, 16))

        # параметры запуска
        lc = self.card(p)
        lc.pack(fill="x", pady=(0, 14))
        lc.grid_columnconfigure((0, 1), weight=1)
        ctk.CTkLabel(lc, text="Сборка", font=(FONT, 12), text_color=MUTED).grid(row=0, column=0, sticky="w", padx=22, pady=(16, 0))
        ctk.CTkLabel(lc, text="Аккаунт", font=(FONT, 12), text_color=MUTED).grid(row=0, column=1, sticky="w", padx=22, pady=(16, 0))
        self.build_menu = ctk.CTkOptionMenu(lc, values=["—"], height=38, font=(FONT, 14), fg_color=PANEL2,
                                            button_color=PANEL2, button_hover_color="#2a2f3d",
                                            command=self.on_build_pick)
        self.build_menu.grid(row=1, column=0, sticky="ew", padx=22, pady=(4, 8))
        self.acc_menu = ctk.CTkOptionMenu(lc, values=["—"], height=38, font=(FONT, 14), fg_color=PANEL2,
                                          button_color=PANEL2, button_hover_color="#2a2f3d",
                                          command=self.on_acc_pick)
        self.acc_menu.grid(row=1, column=1, sticky="ew", padx=22, pady=(4, 8))
        self.auto_var = ctk.BooleanVar(value=self.cfg["autoconnect"])
        ctk.CTkSwitch(lc, text="Сразу подключаться к серверу сборки", variable=self.auto_var,
                      progress_color=ACCENT, font=(FONT, 13),
                      command=self.save_misc).grid(row=2, column=0, columnspan=2, sticky="w", padx=22, pady=(0, 16))

        # кнопка запуска, прогресс и статус
        go = self.card(p)
        go.pack(fill="x")
        self.play_btn = ctk.CTkButton(go, text="ИГРАТЬ", height=58, corner_radius=12, font=(FONT, 20, "bold"),
                                      fg_color=ACCENT, hover_color=ACCENT_H, text_color="#06210f",
                                      command=self.on_play)
        self.play_btn.pack(fill="x", padx=22, pady=(18, 0))
        self.progress = ctk.CTkProgressBar(go, progress_color=ACCENT, fg_color=PANEL2, height=8)
        self.progress.set(0)
        self.progress.pack(fill="x", padx=22, pady=(14, 4))
        self.status = ctk.CTkLabel(go, text="Загрузка списка версий…", font=(FONT, 12), text_color=MUTED, anchor="w")
        self.status.pack(fill="x", padx=22, pady=(0, 14))

    # ---------- страница «Аккаунты» ----------
    def build_accounts(self, p):
        self.heading(p, "Аккаунты", "Офлайн, Microsoft (лицензия) или Ely.by")
        add = self.card(p)
        add.pack(fill="x", pady=(0, 14))
        add.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(add, text="Офлайн (только ник)", font=(FONT, 12), text_color=MUTED).grid(
            row=0, column=0, sticky="w", padx=22, pady=(16, 0))
        self.off_entry = ctk.CTkEntry(add, height=36, fg_color=PANEL2, border_width=0, placeholder_text="Ник")
        self.off_entry.grid(row=1, column=0, sticky="ew", padx=(22, 8), pady=(4, 10))
        ctk.CTkButton(add, text="Добавить", width=190, height=36, fg_color=PANEL2, hover_color="#2a2f3d",
                      command=self.add_offline).grid(row=1, column=1, padx=(0, 22), pady=(4, 10))

        ctk.CTkLabel(add, text="Microsoft: Client ID приложения Azure", font=(FONT, 12), text_color=MUTED).grid(
            row=2, column=0, sticky="w", padx=22)
        self.cid_entry = ctk.CTkEntry(add, height=36, fg_color=PANEL2, border_width=0,
                                      placeholder_text="xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx")
        self.cid_entry.insert(0, self.cfg["ms_client_id"])
        self.cid_entry.grid(row=3, column=0, sticky="ew", padx=(22, 8), pady=(4, 10))
        ctk.CTkButton(add, text="Войти через Microsoft", width=190, height=36, fg_color=ACCENT,
                      hover_color=ACCENT_H, text_color="#06210f",
                      command=self.add_microsoft).grid(row=3, column=1, padx=(0, 22), pady=(4, 10))
        ctk.CTkLabel(add, text="Как получить Client ID: portal.azure.com → App registrations → New registration → "
                               "Personal Microsoft accounts → Redirect URI (Public client) http://localhost → "
                               "скопируйте Application (client) ID.",
                     font=(FONT, 11), text_color=MUTED, wraplength=640, justify="left").grid(
            row=4, column=0, columnspan=2, sticky="w", padx=22, pady=(0, 10))

        ctk.CTkButton(add, text="Войти через Ely.by", height=36, fg_color=PANEL2, hover_color="#2a2f3d",
                      command=self.add_elyby).grid(row=5, column=0, sticky="w", padx=22, pady=(0, 16))

        lst = self.card(p)
        lst.pack(fill="both", expand=True)
        self.acc_list = ctk.CTkScrollableFrame(lst, fg_color="transparent")
        self.acc_list.pack(fill="both", expand=True, padx=8, pady=8)

    # ---------- страница «Лаунчер» ----------
    def build_launcher(self, p):
        self.heading(p, "Лаунчер", "Общие параметры")
        c = self.card(p)
        c.pack(fill="x")
        c.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(c, text="Папка игры (Minecraft, моды, миры)", text_color=MUTED, font=(FONT, 12)).grid(
            row=0, column=0, sticky="w", padx=22, pady=(18, 0))
        self.dir_entry = ctk.CTkEntry(c, height=38, fg_color=PANEL2, border_width=0)
        self.dir_entry.insert(0, self.cfg["dir"])
        self.dir_entry.grid(row=1, column=0, sticky="ew", padx=(22, 8), pady=(4, 12))
        ctk.CTkButton(c, text="Обзор", width=90, height=38, fg_color=PANEL2, hover_color="#2a2f3d",
                      command=self.pick_dir).grid(row=1, column=1, padx=(0, 22), pady=(4, 12))
        rec = (self.active or {}).get("ram", 4)
        ctk.CTkLabel(c, text="Оперативная память для игры", text_color=MUTED, font=(FONT, 12)).grid(
            row=2, column=0, sticky="w", padx=22, pady=(0, 0))
        rf = ctk.CTkFrame(c, fg_color="transparent")
        rf.grid(row=3, column=0, columnspan=2, sticky="ew", padx=22, pady=(2, 12))
        cur = self.cfg.get("ram") or rec
        self.ram_lbl = ctk.CTkLabel(rf, text=f"{cur} ГБ (рекомендовано сборкой: {rec})", width=230, anchor="w")
        self.ram_sl = ctk.CTkSlider(rf, from_=2, to=16, number_of_steps=14, progress_color=ACCENT,
                                    button_color=ACCENT, button_hover_color=ACCENT_H, command=self.on_ram)
        self.ram_sl.set(cur)
        self.ram_sl.pack(side="left", fill="x", expand=True)
        self.ram_lbl.pack(side="left", padx=(12, 0))
        self.close_var = ctk.BooleanVar(value=self.cfg["close_on_start"])
        ctk.CTkSwitch(c, text="Сворачивать лаунчер при запуске игры", variable=self.close_var,
                      progress_color=ACCENT, command=self.save_misc).grid(row=4, column=0, sticky="w", padx=22, pady=(0, 10))
        self.rot_var = ctk.BooleanVar(value=self.cfg.get("bg_rotate", True))
        ctk.CTkSwitch(c, text="Менять фоновые картинки (слайдшоу)", variable=self.rot_var,
                      progress_color=ACCENT, command=self.on_rot_toggle).grid(row=5, column=0, sticky="w", padx=22, pady=(0, 14))
        ctk.CTkButton(c, text="Сохранить", width=130, height=38, fg_color=ACCENT, hover_color=ACCENT_H,
                      text_color="#06210f", command=self.save_misc).grid(row=6, column=0, sticky="w", padx=22, pady=(0, 18))
        ctk.CTkButton(c, text="Uninstall", width=130, height=38, fg_color=PANEL2, hover_color=RED,
                      text_color=TEXT, command=self.ask_uninstall).grid(row=6, column=0, columnspan=2,
                                                                        sticky="e", padx=22, pady=(0, 18))

    # ======================================================================
    #  Логика: аккаунты
    # ======================================================================
    def active_account(self):
        for a in self.cfg["accounts"]:
            if acc_key(a) == self.cfg["account"]:
                return a
        return self.cfg["accounts"][0] if self.cfg["accounts"] else None

    def refresh_accounts(self):
        accs = self.cfg["accounts"]
        keys = [acc_key(a) for a in accs] or ["— нет аккаунтов —"]
        if self.cfg["account"] not in keys:
            self.cfg["account"] = keys[0]
        self.acc_menu.configure(values=keys)
        self.acc_menu.set(self.cfg["account"])
        act = self.active_account()
        self.sb_acc.configure(text=f"{act['name']} · {ACC_TYPES[act['type']]}" if act else "не выполнен вход")
        for w in self.acc_list.winfo_children():
            w.destroy()
        for a in accs:
            row = ctk.CTkFrame(self.acc_list, fg_color=PANEL2, corner_radius=10)
            row.pack(fill="x", pady=3)
            on = acc_key(a) == self.cfg["account"]
            ctk.CTkLabel(row, text=("● " if on else "○ ") + a["name"], font=(FONT, 14, "bold"),
                         text_color=ACCENT if on else TEXT).pack(side="left", padx=14, pady=10)
            ctk.CTkLabel(row, text=ACC_TYPES[a["type"]], text_color=MUTED).pack(side="left")
            ctk.CTkButton(row, text="Удалить", width=80, height=30, fg_color="transparent", hover_color=RED,
                          command=lambda x=a: self.del_account(x)).pack(side="right", padx=8)
            ctk.CTkButton(row, text="Выбрать", width=80, height=30, fg_color="#2a2f3d", hover_color="#343a4b",
                          command=lambda x=a: self.on_acc_pick(acc_key(x))).pack(side="right")
        save_config(self.cfg)

    def on_acc_pick(self, key):
        self.cfg["account"] = key
        self.refresh_accounts()

    def del_account(self, a):
        self.cfg["accounts"].remove(a)
        self.refresh_accounts()

    def put_account(self, acc):
        """Добавить или обновить аккаунт и сделать активным."""
        self.cfg["accounts"] = [a for a in self.cfg["accounts"] if acc_key(a) != acc_key(acc)] + [acc]
        self.cfg["account"] = acc_key(acc)
        self.refresh_accounts()

    def add_offline(self):
        n = self.off_entry.get().strip()
        if not valid_nick(n):
            return messagebox.showerror("Ник", "Ник: 1–16 символов, латиница, цифры и _")
        self.put_account({"type": "offline", "name": n})
        self.off_entry.delete(0, "end")

    def add_microsoft(self):
        cid = self.cid_entry.get().strip()
        if not cid:
            return messagebox.showinfo("Microsoft", "Сначала вставьте Client ID приложения Azure (инструкция ниже поля).")
        self.cfg["ms_client_id"] = cid
        save_config(self.cfg)
        self.set_status("Откройте окно браузера и войдите в аккаунт Microsoft…")

        def work():
            try:
                acc = ms_login(cid)
                self.ui(lambda: (self.put_account(acc), self.set_status(f"Вход выполнен: {acc['name']}")))
            except Exception as e:
                self.ui(lambda e=e: (self.set_status("Ошибка входа"), messagebox.showerror("Microsoft", str(e))))
        threading.Thread(target=work, daemon=True).start()

    def add_elyby(self):
        win = ctk.CTkToplevel(self, fg_color=BG)
        win.title("Вход через Ely.by")
        win.geometry("340x250")
        win.transient(self)
        win.after(100, win.grab_set)
        u = ctk.CTkEntry(win, placeholder_text="Логин или e-mail", height=36, fg_color=PANEL2, border_width=0)
        u.pack(fill="x", padx=24, pady=(26, 10))
        pw = ctk.CTkEntry(win, placeholder_text="Пароль", show="•", height=36, fg_color=PANEL2, border_width=0)
        pw.pack(fill="x", padx=24, pady=10)
        msg = ctk.CTkLabel(win, text="Пароль не сохраняется — только токен.", text_color=MUTED,
                           font=(FONT, 11), wraplength=290)
        msg.pack(pady=4)

        def go():
            user, pwd = u.get().strip(), pw.get()
            if not user or not pwd:
                return
            btn.configure(state="disabled")
            msg.configure(text="Вход…", text_color=MUTED)

            def work():
                try:
                    acc = ely_login(user, pwd)
                    self.ui(lambda: (self.put_account(acc), win.destroy()))
                except Exception as e:
                    self.ui(lambda e=e: (msg.configure(text=str(e), text_color=RED), btn.configure(state="normal")))
            threading.Thread(target=work, daemon=True).start()

        btn = ctk.CTkButton(win, text="Войти", height=38, fg_color=ACCENT, hover_color=ACCENT_H,
                            text_color="#06210f", command=go)
        btn.pack(fill="x", padx=24, pady=(10, 0))

    # ======================================================================
    #  Логика: сборки
    # ======================================================================
    def build_by_name(self, name):
        for b in self.builds:
            if b["name"] == name:
                return b
        return self.builds[0] if self.builds else None

    @property
    def active(self):
        return self.build_by_name(self.cfg["active"])

    def refresh_build_menus(self):
        names = [b["name"] for b in self.builds] or ["— нет доступных сборок —"]
        self.build_menu.configure(values=names)
        if self.cfg["active"] not in names:
            self.cfg["active"] = names[0]
        self.build_menu.set(self.cfg["active"])
        self.update_server_card_name()

    def on_build_pick(self, name):
        self.cfg["active"] = name
        save_config(self.cfg)
        self.start_ping_loop()
        self.check_pack_update()

    def refresh_remote_builds(self):
        """Фоново подтянуть список разрешённых сборок с GitHub (если задан remote в builds.json)."""
        new = load_builds(remote=True)
        if new != self.builds:
            def apply():
                self.builds = new
                self.refresh_build_menus()
                self.start_ping_loop()
                self.check_pack_update()
            self.ui(apply)

    def check_pack_update(self):
        """Фоновая проверка: есть ли новая версия сборки на GitHub."""
        b = self.active
        if not b or not b.get("manifest"):
            return
        url, gdir = b["manifest"], self.instance_dir(b)

        def work():
            try:
                remote = load_manifest(url)[0]["pack_version"]
                local = local_pack_version(gdir)
                if local != remote:
                    txt = (f"Доступна сборка {remote} (установлена {local})" if local
                           else f"Сборка {remote} будет скачана при запуске")
                    self.ui(lambda: self.set_status(txt))
                else:
                    self.ui(lambda: self.set_status(f"Сборка актуальна ({remote})."))
            except Exception as e:
                self.ui(lambda e=e: self.set_status(f"Не удалось проверить обновление: {e}"))
        threading.Thread(target=work, daemon=True).start()

    def save_misc(self):
        self.cfg["autoconnect"] = self.auto_var.get()
        self.cfg["close_on_start"] = self.close_var.get()
        d = self.dir_entry.get().strip()
        if d:
            self.cfg["dir"] = d
        save_config(self.cfg)

    def on_ram(self, v):
        v = int(round(v))
        rec = (self.active or {}).get("ram", 4)
        self.cfg["ram"] = v
        self.ram_lbl.configure(text=f"{v} ГБ (рекомендовано сборкой: {rec})")
        save_config(self.cfg)

    def ask_uninstall(self):
        if self.busy:
            return messagebox.showinfo("Удаление", "Сначала закройте игру или дождитесь конца загрузки.")
        targets = uninstall_targets(self.cfg, self.builds)
        win = ctk.CTkToplevel(self, fg_color=BG)
        win.title("Удалить лаунчер")
        win.geometry("580x430")
        win.transient(self)
        win.after(100, win.grab_set)
        ctk.CTkLabel(win, text="Будет удалено без возможности восстановления:", font=(FONT, 15, "bold")).pack(
            anchor="w", padx=22, pady=(18, 8))
        lines = []
        if installed_dir():
            lines.append(f"Программа и ярлыки: {installed_dir()}")
        elif getattr(sys, "frozen", False):
            lines.append(f"Файл лаунчера: {sys.executable}")
        lines.append("Настройки лаунчера и сохранённые аккаунты")
        lines += [str(t) for t in targets]
        box = ctk.CTkTextbox(win, fg_color=PANEL, font=(FONT, 12), wrap="char")
        box.insert("1.0", "\n\n".join(lines))
        box.configure(state="disabled")
        box.pack(fill="both", expand=True, padx=22)
        keep = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(win, text="Оставить мои миры и скриншоты", variable=keep, fg_color=ACCENT,
                        hover_color=ACCENT_H).pack(anchor="w", padx=22, pady=12)
        row = ctk.CTkFrame(win, fg_color="transparent")
        row.pack(fill="x", padx=22, pady=(0, 18))
        ctk.CTkButton(row, text="Отмена", width=120, fg_color=PANEL2, hover_color="#2a2f3d",
                      command=win.destroy).pack(side="right")
        ctk.CTkButton(row, text="Удалить", width=120, fg_color=RED, hover_color="#c94444",
                      command=lambda: self.do_uninstall(targets, keep.get())).pack(side="right", padx=10)

    def do_uninstall(self, targets, keep):
        self.busy = True
        self.backdrop.token += 1
        failed = remove_data(targets, keep)
        if failed:
            messagebox.showwarning("Удаление", "Не удалось удалить:\n" + "\n".join(failed[:8]))
        remove_program()
        self.destroy()

    def on_rot_toggle(self):
        self.cfg["bg_rotate"] = self.rot_var.get()
        save_config(self.cfg)
        self.backdrop._schedule()

    def pick_dir(self):
        d = filedialog.askdirectory(initialdir=self.cfg["dir"])
        if d:
            self.cfg["dir_chosen"] = True
            self.dir_entry.delete(0, "end"); self.dir_entry.insert(0, d)
            self.save_misc()

    def instance_dir(self, b):
        return Path(self.cfg["dir"]) / "instances" / instance_name(b)

    # ======================================================================
    #  Сервер: карточка и пинг
    # ======================================================================
    def update_server_card_name(self):
        b = self.active
        self.srv_name.configure(text=(b["server"] if b and b["server"] else "Сервер не задан"))

    def start_ping_loop(self):
        self.ping_gen += 1
        gen = self.ping_gen
        self.update_server_card_name()
        threading.Thread(target=self.ping_loop, args=(gen,), daemon=True).start()

    def ping_loop(self, gen):
        while gen == self.ping_gen:
            b = self.active
            addr = b["server"] if b else ""
            if not addr:
                self.after(0, lambda: self.show_ping(None, "Укажите сервер в разделе «Сборки»"))
            else:
                try:
                    info = ping_server(addr)
                    self.after(0, lambda i=info: self.show_ping(i))
                except Exception as e:
                    self.after(0, lambda e=e: self.show_ping(None, "Сервер недоступен"))
            for _ in range(30):  # обновление раз в 30 с
                if gen != self.ping_gen:
                    return
                time.sleep(1)

    def show_ping(self, info, err=""):
        if info:
            self.srv_dot.configure(text_color=RED if "Offline" in info["version"] else ACCENT)
            self.srv_online.configure(text=f"{info['online']} / {info['max']}")
            self.srv_motd.configure(text=info["motd"] or " ")
            self.srv_ping.configure(text=f"Пинг {info['ping']} мс  ·  {info['version']}")
        else:
            self.srv_dot.configure(text_color=RED if err else MUTED)
            self.srv_online.configure(text="—")
            self.srv_motd.configure(text=err)
            self.srv_ping.configure(text="")

    # ======================================================================
    #  Настройки игры (options.txt)
    # ======================================================================
    # ======================================================================
    #  Запуск
    # ======================================================================
    def set_status(self, t):
        self.status.configure(text=t)

    def ui(self, fn):
        self.after(0, fn)

    def on_play(self):
        if self.busy:
            return
        acc = self.active_account()
        if not acc:
            self.show("accounts")
            return messagebox.showinfo("Аккаунт", "Добавьте аккаунт, чтобы играть.")
        b = self.active
        if not b:
            return messagebox.showerror("Сборка", "Нет доступных сборок. Проверьте builds.json рядом с лаунчером.")
        self.save_misc()
        self.busy = True
        self.play_btn.configure(state="disabled", text="ЗАПУСК…")
        threading.Thread(target=self.run_game, args=(acc, dict(b)), daemon=True).start()

    def run_game(self, acc, b):
        mc_dir = self.cfg["dir"]
        try:
            note_game_dir(self.cfg, mc_dir)
            save_config(self.cfg)
            Path(mc_dir).mkdir(parents=True, exist_ok=True)
            cb = {
                "setStatus": lambda t: self.ui(lambda: self.set_status(t)),
                "setProgress": lambda v: self.ui(lambda: self.progress.set(v / max(self.pmax, 1))),
                "setMax": lambda v: setattr(self, "pmax", v),
            }
            self.pmax = 1
            ver = b["minecraft"]
            status = lambda t: self.ui(lambda: self.set_status(t))
            installed = [v["id"] for v in mll.utils.get_installed_versions(mc_dir)]
            if b["loader"] == "neoforge":
                launch_id = ensure_neoforge(ver, b.get("loader_version") or neoforge_latest(ver), mc_dir, cb, status)
            elif b["loader"] == "fabric":
                launch_id = next((i for i in installed if i.startswith("fabric-loader-") and i.endswith("-" + ver)), None)
                if not launch_id:
                    self.ui(lambda: self.set_status("Установка Fabric…"))
                    mll.fabric.install_fabric(ver, mc_dir, callback=cb)
                    installed = [v["id"] for v in mll.utils.get_installed_versions(mc_dir)]
                    launch_id = next(i for i in installed if i.startswith("fabric-loader-") and i.endswith("-" + ver))
            else:
                launch_id = ver
                if ver not in installed:
                    self.ui(lambda: self.set_status(f"Установка {ver}…"))
                    mll.install.install_minecraft_version(ver, mc_dir, callback=cb)

            game_dir = self.instance_dir(b)
            game_dir.mkdir(parents=True, exist_ok=True)
            if b.get("manifest"):   # моды/конфиги сборки: GitHub или локальная папка, только изменившееся
                sync_pack(b["manifest"], game_dir,
                          lambda t, fr: self.ui(lambda: (self.set_status(t), self.progress.set(fr))))
            try:
                ensure_server(game_dir)             # AreaM2 всегда есть в «Сетевой игре»
            except Exception as e:
                print("servers.dat:", e)
            self.ui(lambda: self.set_status("Проверка аккаунта…"))
            auth, extra_jvm = auth_options(acc, self.cfg)   # обновляет токены
            save_config(self.cfg)
            options = {
                **auth,
                "gameDirectory": str(game_dir),
                "jvmArguments": [f"-Xmx{self.cfg.get('ram') or b.get('ram', 4)}G", "-Xms512M", *extra_jvm],
            }
            if self.cfg["autoconnect"] and b["server"]:
                conn_host, port, _ = resolve_addr(b["server"])   # с учётом SRV (AreaM2.exaroton.me -> :33918)
                options.update(server=conn_host, port=str(port), quickPlayMultiplayer=f"{conn_host}:{port}")
            cmd = mll.command.get_minecraft_command(launch_id, mc_dir, options)
            self.ui(lambda: (self.set_status("Игра запущена."), self.progress.set(1)))
            if self.cfg["close_on_start"]:
                self.ui(self.iconify)
            proc = subprocess.Popen(cmd, cwd=str(game_dir))
            proc.wait()
            self.ui(lambda: (self.set_status(f"Игра закрыта (код {proc.returncode})."), self.deiconify()))
        except Exception as e:
            self.ui(lambda e=e: self.set_status(f"Ошибка: {e}"))
        finally:
            self.busy = False
            self.ui(lambda: (self.play_btn.configure(state="normal", text="ИГРАТЬ"), self.progress.set(0)))


if __name__ == "__main__":
    App().mainloop()
