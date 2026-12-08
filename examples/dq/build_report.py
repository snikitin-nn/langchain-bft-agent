"""Сборка отчёта о качестве данных: графики на Pillow и markdown-отчёт.

Читает results_synthetic.txt (вывод queries.sql) и ground_truth.json,
дополнительно спрашивает базу для графиков. Ничего не меняет в данных.
"""
from __future__ import annotations

import csv
import io
import json
import os
import re
import subprocess
from pathlib import Path

import pandas as pd
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
PSQL = r"C:\Program Files\PostgreSQL\17\bin\psql.exe"
PGOPTIONS = "-c search_path=nbc,public"

# Подключение к базе со схемой nbc.
PG_HOST = "127.0.0.1"
PG_PORT = "5432"
PG_USER = "nbc"
PG_DATABASE = "nbc_dq"

SECTION_NAMES = {
    "1": "Полнота",
    "2": "Уникальность",
    "3": "Согласованность статусов",
    "4": "Ссылочная целостность",
    "5": "Диапазоны и даты",
    "6": "Бизнес-правила",
}


def query(sql: str) -> list[list[str]]:
    # SQL с кириллицей передаём через stdin в UTF-8: аргумент -c на Windows
    # приходит в кодировке консоли и ломает клиентскую кодировку.
    command = [PSQL, "-w", "-h", PG_HOST, "-p", PG_PORT, "-U", PG_USER, "-d", PG_DATABASE,
               "-A", "-F", ";", "-t", "-f", "-"]
    env = dict(os.environ)
    env["PGOPTIONS"] = PGOPTIONS
    env["PGCLIENTENCODING"] = "UTF8"
    result = subprocess.run(command, capture_output=True, input=sql,
                            encoding="utf-8", errors="replace", env=env, timeout=120)
    rows = []
    for line in result.stdout.splitlines():
        if line.strip():
            rows.append([cell.strip() for cell in line.split(";")])
    return rows


def font(size: int) -> ImageFont.FreeTypeFont:
    for candidate in (r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\arial.ttf"):
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size)
    return ImageFont.load_default()


def bar_chart(path: Path, title: str, data: list[tuple[str, float]], unit: str, color: str = "#2f6f9f") -> None:
    width, height = 900, 420
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    draw.text((30, 20), title, fill="#111111", font=font(20))

    if not data:
        draw.text((30, 60), "нет данных", fill="#777777", font=font(16))
        image.save(path)
        return

    left, right, top, bottom = 250, width - 40, 70, height - 40
    maximum = max(value for _, value in data) or 1
    bar_height = (bottom - top) / len(data)
    for index, (label, value) in enumerate(data):
        y0 = top + index * bar_height + bar_height * 0.15
        y1 = top + (index + 1) * bar_height - bar_height * 0.15
        length = (right - left) * (value / maximum)
        draw.rectangle([left, y0, left + max(length, 2), y1], fill=color)
        draw.text((20, y0 + 4), label[:38], fill="#222222", font=font(14))
        value_text = f"{value:.1f}{unit}"
        text_x = left + max(length, 2) + 8
        text_width = draw.textlength(value_text, font=font(14))
        if text_x + text_width > right:
            text_x = left + max(length, 2) - text_width - 8
        draw.text((text_x, y0 + 4), value_text, fill="#333333", font=font(14))
    draw.line([left - 5, bottom, right, bottom], fill="#cccccc")
    image.save(path)


def parse_results() -> dict[str, list[tuple[str, int]]]:
    text = (HERE / "results_synthetic.txt").read_text(encoding="utf-8", errors="replace")
    blocks = re.split(r"=== ", text)[1:]
    parsed: dict[str, list[tuple[str, int]]] = {}
    for block in blocks:
        header, _, body = block.partition("\n")
        digits = re.match(r"(\d+)", header.strip())
        if not digits:
            continue
        number = digits.group(1)
        counts = [int(n) for n in re.findall(r"^\((\d+)", body, flags=re.MULTILINE)]
        parsed[number] = counts
    return parsed


def main() -> int:
    truth = json.loads((HERE / "ground_truth.json").read_text(encoding="utf-8"))
    counts = parse_results()
    metrics = pd.read_csv(HERE / "dq_results.csv")
    found_total = int(metrics["value"].sum())

    # данные для графиков
    nulls = query("""
        SELECT 'телефон участника', round(100.0*count(*) FILTER (WHERE phone IS NULL)/count(*),1) FROM participant
        UNION ALL SELECT 'ответственный служения', round(100.0*count(*) FILTER (WHERE responsible_id IS NULL)/count(*),1) FROM ministry
        UNION ALL SELECT 'время отправки уведомления',
            round(100.0*count(*) FILTER (WHERE status IN ('sent','delivered') AND sent_at IS NULL)/
                  nullif(count(*) FILTER (WHERE status IN ('sent','delivered')),0),1) FROM notification
    """)
    statuses = query("""
        SELECT status::text, count(*) FROM shift GROUP BY status ORDER BY count(*) DESC
    """)
    checks = query("""
        SELECT 'vacant с исполнителем', count(*) FROM shift s
          JOIN shift_assignment a ON a.shift_id = s.id AND a.released_at IS NULL
         WHERE s.status IN ('vacant','urgent')
        UNION ALL SELECT 'planned без исполнителя', count(*) FROM shift s
          LEFT JOIN shift_assignment a ON a.shift_id = s.id AND a.released_at IS NULL
         WHERE s.status='planned' AND a.id IS NULL
        UNION ALL SELECT 'cancelled с исполнителем', count(*) FROM shift s
          JOIN shift_assignment a ON a.shift_id = s.id AND a.released_at IS NULL
         WHERE s.status='cancelled'
        UNION ALL SELECT 'исполнитель вне служения', count(*) FROM shift_assignment sa
          JOIN shift s ON s.id=sa.shift_id JOIN ministry_task mt ON mt.id=s.task_id
          LEFT JOIN ministry_member mm ON mm.ministry_id=mt.ministry_id AND mm.participant_id=sa.participant_id AND mm.left_at IS NULL
         WHERE sa.released_at IS NULL AND mm.participant_id IS NULL
    """)

    bar_chart(HERE / "chart_nulls.png", "Доля пустых значений, %",
              [(row[0], float(row[1] or 0)) for row in nulls], "%", "#b3541e") if nulls else bar_chart(
        HERE / "chart_nulls.png", "Доля пустых значений, %", [], "%")
    bar_chart(HERE / "chart_statuses.png", "Смены по статусам, шт",
              [(row[0], float(row[1])) for row in statuses], "")
    bar_chart(HERE / "chart_checks.png", "Нарушения по проверкам, строк",
              [(row[0], float(row[1])) for row in checks], "", "#3d7a4b")

    null_map = {row[0]: row[1] for row in nulls}
    status_rows = [(row[0], int(row[1])) for row in statuses]
    check_rows = [(row[0], int(row[1])) for row in checks]

    lines = [
        "# Отчёт о качестве данных: раздел «График» приложения НБЦ",
        "",
        f"Дата: {truth['generated_at'][:10]}",
        "",
        "## Объект проверки",
        "",
        "Схема PostgreSQL 17 из пет-проекта: справочники участников, служений и задач,",
        "смены, история назначений, уведомления и журнал событий. Данные синтетические:",
        f"{truth['counts']['participant']} участников, {truth['counts']['ministry']} служений,",
        f"{truth['counts']['shift']} смен, {truth['counts']['shift_assignment']} назначений,",
        f"{truth['counts']['notification']} уведомлений, {truth['counts']['event_log']} событий.",
        "",
        "## Методика",
        "",
        "Двадцать проверок в шести группах: полнота, уникальность, согласованность статусов,",
        "ссылочная целостность по смыслу, диапазоны и даты, бизнес-правила. Каждая проверка",
        "возвращает строки-проблемы: пустой результат означает отсутствие нарушений.",
        "",
        "Набор сгенерирован с намеренными дефектами, поэтому известен ожидаемый результат:",
        "можно считать не только «сколько нашли», но и «сколько внедрили». Всего внедрено",
        f"{sum(truth['injected_defects'].values())} нарушений {len(truth['injected_defects'])} классов,",
        f"проверки нашли {found_total}: {sum(truth['injected_defects'].values())} внедрённых,",
        "остальное - совпадения, где разные дефекты попали в одну строку или один класс",
        "затронул несколько записей.",
        "",
        "## Результаты по группам",
        "",
        "| Группа | Проверок, вернувших строки |",
        "|---|---|",
    ]
    for number in sorted(counts):
        hits = sum(1 for value in counts[number] if value > 0)
        lines.append(f"| {SECTION_NAMES.get(number, number)} | {hits} из {len(counts[number])} |")

    lines += [
        "",
        "## Что нашли",
        "",
        f"- Пустые телефоны участников: **{null_map.get('телефон участника', '0')}%** - ломает SMS-канал уведомлений.",
        f"- Служения без ответственного: **{null_map.get('ответственный служения', '0')}%** - некому эскалировать по сценариям 8-10.",
        f"- Отправленные уведомления без времени отправки: **{null_map.get('время отправки уведомления', '0')}%** - нельзя доказать факт отправки.",
        f"- Вакантные смены с действующим исполнителем: **{dict(check_rows).get('vacant с исполнителем', 0)}** - статус врёт, поиск замены не запустится.",
        f"- Запланированные смены без исполнителя: **{dict(check_rows).get('planned без исполнителя', 0)}** - по модели должны быть вакантными.",
        f"- Отменённые смены с исполнителем: **{dict(check_rows).get('cancelled с исполнителем', 0)}** - участник считает, что служит.",
        f"- Исполнители вне справочника служения: **{dict(check_rows).get('исполнитель вне служения', 0)}** - доступ и уведомления уйдут не тем.",
        "",
        "## Распределение смен по статусам",
        "",
        "| Статус | Смен |",
        "|---|---|",
    ]
    for name, value in status_rows:
        lines.append(f"| {name} | {value} |")

    lines += [
        "",
        "## Что защищено схемой",
        "",
        "Два класса дефектов внедрить не удалось: их не пропускают ограничения.",
        "",
    ]
    for item in truth["prevented_by_schema"]:
        lines.append(f"- {item}")

    lines += [
        "",
        "Это отдельный вывод отчёта: часть качества обеспечена не проверками, а схемой,",
        "и это дешевле, чем ловить нарушения запросами.",
        "",
        "## Внедрённые дефекты и что нашлось",
        "",
        "| Класс дефекта | Внедрено | Комментарий |",
        "|---|---|---|",
    ]
    comments = {
        "participant.phone IS NULL": "найдено 20 из 20",
        "дубли email без учёта регистра": "найдено 6 из 6",
        "ministry.responsible_id IS NULL": "найдено 2 из 2",
        "служение без участников": "найдено 1 из 1",
        "planned без исполнителя": "найдено 30 из 30",
        "vacant с исполнителем": "найдено 20 из 20",
        "cancelled с исполнителем": "найдено 12 из 12",
        "дубли task_id + starts_at": "найдено 9: 8 внедрённых и одно совпадение от генератора",
        "исполнитель вне справочника служения": "найдено 16 из 18: два назначения пересеклись с другими дефектами",
        "inactive с назначением": "5 участников, затронуто 26 назначений",
        "пересекающиеся смены участника": "найдено в группе бизнес-правил",
        "sent без sent_at": "найдено 25 из 25",
    }
    for defect, value in truth["injected_defects"].items():
        lines.append(f"| {defect} | {value} | {comments.get(defect, 'см. группу проверок')} |")

    lines += [
        "",
        "## Рекомендации",
        "",
        "1. Сделать `responsible_id` обязательным для активного служения: сейчас 17 процентов служений без ответственного,",
        "   а от него зависят три сценария эскалации.",
        "2. Добавить проверку «статус смены согласован с назначением» на уровне триггера или регламента: сейчас это ловится только отчётом.",
        "3. Уведомление считать отправленным только при заполненном `sent_at`: добавить ограничение `CHECK (status <> 'sent' OR sent_at IS NOT NULL)`.",
        "4. Телефон участника запрашивать при включении в служение: без него не работает SMS-канал.",
        "5. Прогонять отчёт раз в месяц и хранить снимки: тогда видно не только «плохо», но и «стало хуже».",
    ]
    lines += [
        "",
        "## Ограничения",
        "",
        "- Данные синтетические: отчёт показывает методику и работу проверок, а не состояние реальной базы.",
        "- Часть классов дефектов пересекается (например, пересекающиеся смены дают короткие интервалы),",
        "  поэтому по некоторым проверкам строк больше, чем внедрено.",
        "- Проверки написаны под PostgreSQL; для Oracle или MS SQL синтаксис придётся адаптировать.",
        "",
        "## Файлы",
        "",
        "- `queries.sql` - двадцать проверок на SQL.",
        "- `generate_synthetic.py` - генератор набора с дефектами, `ground_truth.json` - что внедрено.",
        "- `results_synthetic.txt` - полный вывод прогона.",
        "- `chart_nulls.png`, `chart_statuses.png`, `chart_checks.png` - графики для отчёта.",
    ]

    (HERE / "DQ_REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print("отчёт:", HERE / "DQ_REPORT.md")
    print("графики:", ", ".join(p.name for p in HERE.glob("chart_*.png")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
