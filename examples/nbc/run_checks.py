"""Прогон модели и запросов проверки на локальном PostgreSQL.

Скрипт нужен, чтобы артефакт не был «написан на глаз»: он создаёт временную базу,
накатывает DDL и демонстрационные данные, а затем выполняет каждый запрос из
NBC_validation.sql отдельно и складывает вывод в один файл.
"""
import os
import re
import subprocess
import sys

BIN = r"C:\Program Files\PostgreSQL\17\bin\psql.exe"
HOST, PORT, USER, DB = "127.0.0.1", "55432", "postgres", "postgres"
SCHEMA = "nbc_er"
BASE = os.path.dirname(os.path.abspath(__file__))

os.environ["PGCLIENTENCODING"] = "UTF8"
# Схема вместо отдельной базы: создание базы требует контрольной точки,
# а песочница не даёт серверу сигналить своим процессам.
os.environ["PGOPTIONS"] = f"-c search_path={SCHEMA},public"


def psql(args: list[str], sql: str | None = None) -> str:
    """Вызов psql с ожиданием результата. Ошибки не глотаю: падаю сразу.

    Запрос передаю через файл в UTF-8, а не через -c: консоль Windows отдаёт
    аргументы в cp1251, и кириллица в SQL ломается.
    """
    cmd = [BIN, "-h", HOST, "-p", PORT, "-U", USER, "-w", "-v", "ON_ERROR_STOP=1"]
    cmd += args
    tmp = None
    if sql is not None:
        tmp = os.path.join(BASE, "_tmp_query.sql")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(sql)
        cmd += ["-f", tmp]
    # errors="replace" нужен из-за локализованных сообщений psql в cp1251
    res = subprocess.run(cmd, capture_output=True, text=True,
                         encoding="utf-8", errors="replace")
    if res.returncode != 0:
        print(res.stdout)
        print(res.stderr, file=sys.stderr)
        raise SystemExit(f"psql упал с кодом {res.returncode}")
    return res.stdout


def read(name: str) -> str:
    with open(os.path.join(BASE, name), encoding="utf-8") as f:
        return f.read()


def split_queries(text: str) -> list[tuple[str, str]]:
    """Делит файл на запросы по строкам-разделителям и заголовкам вида «Q1.»."""
    parts, title, buf = [], "Запрос", []
    for line in text.splitlines():
        if line.startswith("-- ==="):
            continue
        if line.startswith("-- Q"):
            if buf:
                parts.append((title, "\n".join(buf).strip()))
            title, buf = line[3:].strip(), []
            continue
        buf.append(line)
    if buf:
        parts.append((title, "\n".join(buf).strip()))
    # первый фрагмент - шапка файла, запросов в нём нет
    return [(t, q) for t, q in parts if "SELECT" in q.upper() or "WITH" in q.upper()]


def main() -> int:
    print(psql(["-d", DB, "-c",
                f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE"]).strip())
    psql(["-d", DB, "-c", f"CREATE SCHEMA {SCHEMA}"])

    psql(["-d", DB, "-f", os.path.join(BASE, "NBC_DDL.sql")])
    psql(["-d", DB, "-f", os.path.join(BASE, "NBC_demo_seed.sql")])
    print("схема и данные загружены")

    out = ["Результаты прогона запросов на PostgreSQL 17", "=" * 60, ""]
    for title, sql in split_queries(read("NBC_validation.sql")):
        print(f"выполняю {title}")
        rows = [ln for ln in psql(["-d", DB], sql).rstrip().splitlines()
                if not re.fullmatch(r"\(\d+.*\)", ln.strip())]
        out += [title, "-" * len(title), "\n".join(rows), ""]

    report = os.path.join(BASE, "NBC_validation_results.txt")
    with open(report, "w", encoding="utf-8") as f:
        f.write("\n".join(out))
    print(f"отчёт: {report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
