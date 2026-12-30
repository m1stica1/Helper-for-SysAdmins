# Helper for SysAdmins

[![GitHub Actions on main](https://github.com/m1stica1/Helper-for-SysAdmins/actions/workflows/checks.yml/badge.svg?branch=main)](https://github.com/m1stica1/Helper-for-SysAdmins/actions/workflows/checks.yml)

Track device ownership, service status and change history in a local web app. Use the disposable demo to edit a sample inventory, resolve conflicting changes and export filtered records. The server uses the Python standard library and serves the interface from the same machine.

[Architecture](#architecture) · [Quick start](#quick-start) · [Verified results](#verified-results) · [Scope](#scope-and-limitations) · [Документация на русском](#документация-на-русском)

## Architecture

```mermaid
flowchart TD
    UI["Browser · Inventory, history and tools"] -->|"HTTP on loopback"| API["app.py · JSON API"]
    API --> Cards["inventory.py · Identity and edits"]
    API --> Calc["subnet.py · IPv4 and IPv6 arithmetic"]
    API --> Storage["storage.py · Lock and atomic file replacement"]
    Cards -->|"Updated records via app.py"| Storage
    Storage --> Files[("Local JSON files")]
    Demo["demo.py · Sample data"] -.->|"Temporary directory only"| Files
```

- [Inventory](inventory.py) keeps names and ownership with a device when its IP changes and its MAC address stays the same.
- The [HTTP API](app.py) checks for conflicting edits. [Storage](storage.py) serializes writes within the process and replaces each JSON file atomically.
- The [demo](demo.py) uses a temporary directory. The browser needs no build step or external service.

## Quick start

### Try it with sample data

Use Python 3.10 or later and a modern browser. No extra Python packages are required.

```bash
git clone https://github.com/m1stica1/Helper-for-SysAdmins.git
cd Helper-for-SysAdmins
python app.py --demo
```

Open [the demo inventory](http://127.0.0.1:8080/#inventory) or follow the URL printed in your terminal. Six fictional devices and two history entries live in a temporary directory. Network commands and system inspection are disabled in this mode. Stop with Ctrl+C to discard changes.

1. Select **Обслуживание** in the status filter to find the printer.
2. Open **Изменить**, change the owner and save. Reload the page to check persistence for this session.
3. Filter again, then export just the matching records as CSV or JSON.

For persistent data, stop the demo and use `python app.py --data-dir ./data`. Add `--port 0` to have the system select a free port. Read the [backup instructions](#обновление-и-резервная-копия) before upgrading an existing inventory.

## Verified results

### Local verification on 2026-12-30

All **40 Python tests** passed on Windows with Python 3.12.16 using temporary data and loopback HTTP. They included stale edits, concurrent writes and recovery from failed file replacement. The Chromium result below comes from a separate GitHub Actions job.

### GitHub Actions

[Run #5 · status and logs](https://github.com/m1stica1/Helper-for-SysAdmins/actions/runs/52821655684) · [`284bf3f`](https://github.com/m1stica1/Helper-for-SysAdmins/commit/284bf3f4ebba51c89544d899acfdff0c0109dba4) · 2026-12-30 UTC · [Workflow](.github/workflows/checks.yml)

[Run #4](https://github.com/m1stica1/Helper-for-SysAdmins/actions/runs/52559951856) **passed** on 2026-12-29 UTC at [`65d2b91`](https://github.com/m1stica1/Helper-for-SysAdmins/commit/65d2b919febc8527a16f0a11737a82392471f0f3).

**40 tests passed in each environment** on [Ubuntu with Python 3.10](https://github.com/m1stica1/Helper-for-SysAdmins/actions/runs/52559951856/job/162624240029), [Ubuntu with Python 3.14](https://github.com/m1stica1/Helper-for-SysAdmins/actions/runs/52559951856/job/162624240037) and [Windows with Python 3.12](https://github.com/m1stica1/Helper-for-SysAdmins/actions/runs/52559951856/job/162624239807). A separate [Playwright job in Chromium](https://github.com/m1stica1/Helper-for-SysAdmins/actions/runs/52559951856/job/162624239362) passed on Ubuntu 24.04.

| Scenario | Observed result |
| --- | --- |
| [IP change](tests/test_inventory.py) | A printer kept its name, owner and notes in a single card after its IP changed. |
| [Conflicting edits](tests/test_api.py) | A duplicate or stale update returned HTTP 409 and left the stored inventory unchanged. |
| [Concurrent writes and simulated failures](tests/test_storage.py) | A pool of eight workers saved all 24 history entries exactly once. Failed sync and replacement operations left the original bytes intact and no temporary files behind. |
| [Browser demo](tests/browser.cjs) | An edit survived a reload. CSV and JSON contained only the filtered record. At a 390 px viewport width, history filtering and IPv6 arithmetic also passed. |

Run `python -m unittest discover -s tests -v` from the repository root. The [browser test instructions](#проверки) include the matching Playwright version.

## Scope and limitations

- The app listens on loopback and has no user authentication or database encryption. Use a trusted machine and restrict access to the data directory.
- Run one process per data directory. Atomic replacement protects individual files. A multi-file update can be interrupted between writes.
- CSV and JSON exports reflect the current filter. Back up the original data files to restore an inventory.

## Документация на русском

### Запуск

Для работы нужны Python 3.10 или новее и современный браузер. Сторонние пакеты Python и сборка интерфейса не требуются.

| Режим | Команда | Где хранятся данные |
| --- | --- | --- |
| Знакомство с приложением | `python app.py --demo` | Временная папка с примерами |
| Обычный запуск | `python app.py` | Рядом с `app.py`, включая файлы прошлой версии |
| Отдельная база | `python app.py --data-dir ./data` | В указанной папке, которая создаётся при запуске |

Откройте [127.0.0.1:8080](http://127.0.0.1:8080). Если порт занят, добавьте `--port 0` и перейдите по адресу из терминала. Для остановки нажмите **Ctrl+C**.

Сервер принимает только локальные подключения. Параметр `--host` поддерживает `localhost` или IPv4-адрес из `127.0.0.0/8`. В приложении нет авторизации и шифрования базы. Используйте его на доверенном компьютере и ограничьте доступ к каталогу данных. Работайте только с сетями, на администрирование которых у вас есть разрешение.

### Учёт устройств

- **Карточка.** Нажмите **+ Устройство** и укажите IP-адрес. MAC-адрес укажите сразу, если он известен. В существующей карточке IP и MAC доступны только для чтения. Карточку, созданную вручную, легко отличить по отметке «Вручную».
- **Идентификация.** При наличии MAC-адреса устройство сохраняет карточку после смены IP. Если MAC неизвестен, приложение использует IP. Когда адрес переходит к другому устройству, проверьте принадлежность карточки вручную.
- **Редактирование.** Форма отправляет только изменённые поля. Если в другом окне уже изменили то же поле, приложение покажет конфликт и оставит форму открытой. Скопируйте нужные правки, закройте форму и обновите список перед повторным сохранением.
- **Сводка и фильтры.** Счётчики относятся ко всему инвентарю. Строка «Показано» учитывает поиск, статус, тип, владельца и локацию. CSV и JSON включают только отфильтрованные записи.
- **Экспорт.** В CSV значения, похожие на формулы, получают начальный апостроф. Для точного переноса исходного текста используйте JSON. В `inventory-export.json` поле `devices` содержит массив. Файл базы использует словарь по ключам устройств.

### Остальные разделы

| Раздел | Возможности и ограничения |
| --- | --- |
| Журнал | Последние 50 снимков, поиск по устройствам и датам, просмотр деталей и экспорт выборки. Очистка удаляет весь журнал и сохраняет инвентарь. |
| Подсети | Автономный расчёт границ и масок IPv4 и IPv6. Большие значения передаются в виде десятичных строк для точного отображения в браузере. |
| Профили | Выберите «＋ Новый профиль», чтобы сохранить отдельный набор параметров. При выборе существующего профиля кнопка «Сохранить» обновит его. |
| Сканер, диагностика и система | Доступны в обычном режиме. Диапазоны сканера ограничены частными IPv4-сетями RFC 1918 и loopback. Набор системных утилит зависит от ОС. |
| Справочник | Краткие подсказки для повседневных задач администратора. |

### Обновление и резервная копия

Перед первым запуском новой версии остановите приложение и скопируйте все имеющиеся файлы данных в отдельный каталог. Для восстановления остановите приложение и верните согласованный набор файлов из копии в рабочий каталог. Храните резервные копии вне репозитория.

| Файл | Содержимое |
| --- | --- |
| `inventory.json` | Карточки, ручные названия и последние сведения об устройствах |
| `device_names.json` | Имена из прошлых версий. Приложение читает их как запасной источник, новые изменения сохраняет в карточках. |
| `scan_history.json` | Журнал со снимками устройств |
| `scan_profiles.json` | Сохранённые профили |

Не заменяйте базу файлами экспорта. Запускайте только один экземпляр приложения для каждого каталога данных. Блокировка действует внутри одного процесса. Приложение заменяет каждый файл атомарно, общей транзакции для нескольких файлов нет.

Если приложение сообщает об ошибке чтения, остановите его и сохраните копию исходного файла. Проверьте формат JSON и дубликаты ключей устройств или восстановите файл из копии. При обнаружении повреждённого JSON приложение блокирует перезапись файла. При отсутствии файла приложение создаёт новое хранилище по мере необходимости.

### Проверки

```bash
python -m unittest discover -s tests -v
```

Тесты используют вымышленные данные, временные файлы и HTTP на loopback. Они проверяют параллельную запись, сбои при сохранении, совместимость старых карточек, конфликты правок, журнал, профили, ограничения деморежима и расчёт подсетей.

[Сценарий GitHub Actions](.github/workflows/checks.yml) запускает тесты Python в Windows и Linux. Отдельная проверка в Chromium создаёт и меняет карточку, загружает CSV и JSON, сверяет содержимое журнала и результат расчёта IPv6. Для повторения этой проверки в Linux понадобятся Node.js, npm и системные библиотеки Chromium.

```bash
npm install --no-save --ignore-scripts --no-package-lock playwright@1.58.2
./node_modules/.bin/playwright install --only-shell chromium
node tests/browser.cjs
```

## License

[LICENSE](LICENSE)
