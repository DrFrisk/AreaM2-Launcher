# Лаунчер «Участок M2 | SCP RP»

Лаунчер Minecraft Java для сервера `AreaM2.exaroton.me`: Minecraft 1.21.1 + NeoForge, сборка модов ставится и обновляется автоматически.

## Скачать

- [**AreaM2Setup.exe**](https://github.com/DrFrisk/AreaM2-Launcher/releases/latest/download/AreaM2Setup.exe) — установщик (около 20 МБ) с выбором папки. Игра и моды скачиваются в `<папка>/game` при первом нажатии «ИГРАТЬ».
- [AreaM2Launcher.exe](https://github.com/DrFrisk/AreaM2-Launcher/releases/latest/download/AreaM2Launcher.exe) — портативная версия без установки, игра ставится в стандартную `.minecraft`.

Для Windows, Python не нужен. Файлы не подписаны: если SmartScreen предупредит, нажмите «Подробнее» → «Выполнить в любом случае». Для игры нужно около 2 ГБ свободного места.

## Запуск из исходников

Нужен Python 3.11+. Java отдельно ставить не нужно: лаунчер скачивает её сам.

```
pip install -r requirements.txt
python launcher.py
```

Дальше: ввести ник → «ИГРАТЬ». При первом запуске скачиваются Minecraft, NeoForge и моды, при следующих — только изменившиеся файлы.

## Обновление лаунчера

Чтобы выпустить новую версию: увеличьте `APP_VERSION` в `launcher.py`, соберите файлы и создайте релиз с тегом `v<версия>` и файлом `AreaM2Setup.exe`. Лаунчеры (установленный и портативный) при запуске сами скачают обновление и перезапустятся; в релизе нужны оба файла: `AreaM2Setup.exe` и `AreaM2Launcher.exe`.

## Сборка .exe и установщика

Нужен Inno Setup 6 (`winget install JRSoftware.InnoSetup`).

```
powershell -ExecutionPolicy Bypass -File build_exe.ps1
```

Готовые файлы: `dist/AreaM2Setup.exe` и `dist/AreaM2Launcher.exe`. Игрокам Python не нужен. Фон, значки и список сборок вшиты в файл, моды скачиваются из репозитория. После изменения кода, картинок или значков `.exe` нужно пересобрать; обновления модов пересборки не требуют.

## Удаление

Страница «Лаунчер» → «Uninstall»: показывает, что будет удалено, и по подтверждению убирает программу, настройки и скачанные лаунчером игру и моды. Миры и скриншоты по умолчанию остаются.

## Эмоции

`modpack/emotes.zip` — эмоции для Emotecraft (пакет SPEMOTES ALL, фанатский сайт spemotes.spoverlay.ru). Лаунчер скачивает архив один раз и распаковывает в папку `emotes` сборки; свои эмоции игрока не трогаются. Чтобы обновить пакет, замените архив и пересоберите манифест.

## Если maven.neoforged.net недоступен

Лаунчер берёт установщик и библиотеки NeoForge из релиза `mods`. При смене версии NeoForge: `python make_neoforge_offline.py <версия>`, загрузите получившийся zip в релиз `mods` и пропишите ссылку и SHA-256 в `builds.json` → `loader_offline`.

## Что где лежит

| Путь | Назначение |
|---|---|
| `launcher.py` | сам лаунчер |
| `builds.json` | список сборок, которые разрешено выбирать игроку |
| `modpack/` | моды сборки и `manifest.json` (список файлов с контрольными суммами) |
| `make_manifest.py` | генератор `manifest.json` |
| `backgrounds/` | фоновые картинки (слайдшоу), можно добавлять свои |
| `assets/` | значки Discord и YouTube |

## Как выпустить обновление сборки

1. Измените файлы в `modpack/mods/` (добавьте, замените или удалите моды), при необходимости `modpack/config/`.
2. Пересоберите манифест, увеличив версию:

   ```
   python make_manifest.py modpack --version 1.0.2 --minecraft 1.21.1 --loader neoforge --name "Участок M2 | SCP RP" --keep-player-configs --base-url https://raw.githubusercontent.com/DrFrisk/AreaM2-Launcher/main/modpack
   ```

3. Залейте запасные копии модов: `python upload_mirror.py`.
4. Сделайте commit и push. При следующем запуске лаунчер игрока увидит новую версию, докачает изменения и удалит убранные моды.

`--keep-player-configs`: файлы из `config/` не перезаписываются, если они уже есть у игрока.

GitHub не принимает файлы больше 100 МБ, а файлы больше 50 МБ вызывают предупреждение. Большие моды можно выложить в Releases и указать ссылку в поле `url` записи файла.

## Как добавить сборку

Правится `builds.json`:

```json
{
  "remote": "https://raw.githubusercontent.com/DrFrisk/AreaM2-Launcher/main/builds.json",
  "builds": [{
    "id": "m2-scp-rp", "name": "Участок M2 | SCP RP",
    "minecraft": "1.21.1", "loader": "neoforge", "loader_version": "21.1.268",
    "ram": 6, "server": "AreaM2.exaroton.me", "manifest": "https://raw.githubusercontent.com/DrFrisk/AreaM2-Launcher/main/modpack/manifest.json"
  }]
}
```

`loader`: `vanilla`, `fabric` или `neoforge`. В `manifest` можно указать путь к файлу или ссылку `https://…/manifest.json`. Если заполнить `remote` ссылкой на `builds.json` в репозитории, список сборок будет браться оттуда.

## Вход

Только по нику, который вводится на главной странице.

## Безопасность

Любой, кто может записывать в этот репозиторий, может выдать игрокам произвольные файлы вместо модов. Включите двухфакторную защиту на аккаунте GitHub и ограничьте число людей с доступом.
