"""Paired classroom experiment. Run from the repository root with python -m qa.study."""

import argparse
import csv
import os
import secrets
import socket
import statistics
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime
from math import isfinite
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = {"bank": "Изменение балла", "draft": "Две вкладки", "archive": "Архив", "report": "Отчёт Excel"}
METHODS = {"auto": "Playwright", "manual": "Человек", "practice": "Проверка подсказок"}
FIELDS = ("series", "commit", "mode", "rounds", "round", "case", "method", "status",
          "setup_s", "intro_s", "action_s", "check_s")


def schedule(mode, rounds):
    for number in range(1, rounds + 1):
        cases = list(CASES)
        offset = (number - 1) % len(cases)
        for case in cases[offset:] + cases[:offset]:
            if mode == "paired":
                methods = ("manual", "auto") if (number + cases.index(case)) % 2 else ("auto", "manual")
            else:
                methods = (mode,)
            for method in methods:
                yield number, case, method


def report(path):
    with path.open(encoding="utf-8", newline="") as source:
        reader = csv.DictReader(source)
        if reader.fieldnames != list(FIELDS):
            raise ValueError("Проверьте столбцы протокола.")
        rows = list(reader)
    if not rows:
        raise ValueError("Нет записанных наблюдений.")
    meta = {(r["series"], r["commit"], r["mode"], r["rounds"]) for r in rows}
    if len(meta) != 1:
        raise ValueError("Смешаны разные серии, версии или планы эксперимента.")
    series, version, mode, rounds = meta.pop()
    if not series or not version:
        raise ValueError("Не указана серия или версия.")
    if mode not in {"auto", "paired", "practice"} or rounds not in {"1", "3"}:
        raise ValueError("Неизвестный план эксперимента.")
    expected = list(schedule(mode, int(rounds)))
    actual = [(int(r["round"]), r["case"], r["method"]) for r in rows]
    if actual != expected or any(r["status"] != "passed" for r in rows):
        raise ValueError("Серия неполная или есть ошибки. Протокол сохранён без итогового сравнения.")
    times = {}
    for row in rows:
        values = [float(row[key]) for key in ("setup_s", "intro_s", "action_s", "check_s")]
        if not all(isfinite(t) and t >= 0 for t in values) or min(values[2:]) <= 0:
            raise ValueError("Некорректная длительность.")
        times.setdefault((row["case"], row["method"]), []).append(values[2] + values[3])
    lines = [f"Версия {version}. Повторов на задание — {rounds}.",
             "Выполнены все 4 задания. Время включает действия и сверку результата."]
    if mode == "practice":
        return ["Подсказки проверены программно. Тренировочные времена в исследование не входят."]
    if rounds == "1":
        lines.append("Пилотный прогон. Для устойчивых выводов нужны повторы.")
    elif mode == "paired":
        lines.append("Показаны медианы. Для сравнения вычислена медиана разностей внутри пар.")
    else:
        lines.append("Показаны медианы трёх автоматических повторов.")
    for case, title in CASES.items():
        auto = statistics.median(times[case, "auto"])
        text = f"{title}. Playwright {auto:.3f} с"
        if mode == "paired":
            manual = statistics.median(times[case, "manual"])
            pairs = zip(times[case, "manual"], times[case, "auto"], strict=True)
            difference = statistics.median(human - script for human, script in pairs)
            text += f", человек {manual:.3f} с, разница {difference:+.3f} с"
        lines.append(text)
    if mode == "auto":
        lines.append("Ручных наблюдений в этой серии нет.")
    return lines


@contextmanager
def isolated_postgres():
    """Only start and stop our own loopback cluster. Never open the user's .env."""
    bin_dir = Path(os.getenv("PG_BIN", "C:/Program Files/PostgreSQL/19/bin"))
    if not (bin_dir / "initdb.exe").is_file():
        raise SystemExit("Укажите каталог bin установленной PostgreSQL в переменной PG_BIN.")
    with tempfile.TemporaryDirectory(prefix="proftest-study-") as tmp:
        def pg(name, *args):
            subprocess.run([str(bin_dir / f"{name}.exe"), *args], cwd=tmp, check=True,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        password = secrets.token_urlsafe(32)
        secret = Path(tmp) / "password"
        secret.write_text(password + "\n", encoding="ascii")
        pg("initdb", "-D", "data", "-U", "study", "--auth=scram-sha-256", "--pwfile=password",
           "--locale=C", "--encoding=UTF8")
        secret.unlink()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        pg("pg_ctl", "-D", "data", "-l", "postgres.log", "-o", f"-h 127.0.0.1 -p {port}", "-w", "start")
        try:
            yield dict(POSTGRES_DB="postgres", POSTGRES_TEST_DB="test_proftest_study",
                       POSTGRES_USER="study", POSTGRES_PASSWORD=password, POSTGRES_HOST="127.0.0.1",
                       POSTGRES_PORT=str(port), DJANGO_DEBUG="true", DJANGO_SETTINGS_MODULE="config.settings",
                       DJANGO_SECRET_KEY=secrets.token_hex(48), SMS_BACKEND="disabled",
                       DJANGO_ALLOWED_HOSTS="localhost,127.0.0.1,testserver",
                       PYTHON_DOTENV_DISABLED="1", PYTEST_ADDOPTS="", PYTHONUTF8="1")
        finally:
            pg("pg_ctl", "-D", "data", "-m", "fast", "-w", "stop")


def version():
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()
    paths = ("accounts", "assessments", "awards", "config", "static", "templates", "qa",
             "requirements.txt", "requirements-dev.txt", "pytest.ini")
    dirty = git("status", "--porcelain", "--", *paths)
    return git("rev-parse", "HEAD") + ("-dirty" if dirty else "")


def main():
    if not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Проверка четырёх заданий для ВКР")
    parser.add_argument("mode", choices=("paired", "auto", "practice", "report"))
    parser.add_argument("file", nargs="?", type=Path)
    parser.add_argument("--rounds", type=int, choices=(1, 3), default=1)
    args = parser.parse_args()
    if args.mode == "report":
        if not args.file:
            parser.error("Укажите CSV с наблюдениями.")
        path = args.file
    else:
        if args.file:
            parser.error("Файл указывается только при пересчёте отчёта.")
        directory = ROOT / "artifacts" / "qa"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"study-{args.mode}-{datetime.now():%Y%m%d-%H%M%S-%f}.csv"
        revision = version()
        with path.open("x", encoding="utf-8", newline="") as output:
            csv.writer(output).writerow(FIELDS)
        print(f"Протокол сохранится в {path}", flush=True)
        print("Подготовка отдельной PostgreSQL. Остановка по Ctrl+C.", flush=True)
        if args.mode == "paired":
            print("Выполняйте задания в Edge по подсказкам. Между заданиями окно закрывается. "
                  "Дождитесь следующего задания или отчёта в этом окне.", flush=True)
        with isolated_postgres() as env:
            result = subprocess.run([
                sys.executable, "-m", "pytest", "-q", "-s", "-x", "--tb=short", "--no-cov",
                "--liveserver=127.0.0.1:0", "qa/study_cases.py",
            ], cwd=ROOT, env={**os.environ, **env, "STUDY_CSV": str(path), "STUDY_COMMIT": revision,
                              "STUDY_MODE": args.mode, "STUDY_ROUNDS": str(args.rounds)})
        if result.returncode:
            raise SystemExit("Проверка прервана. Результаты выполненных шагов сохранены в протоколе.")
    try:
        print(*report(path), sep="\n")
    except (ValueError, KeyError, TypeError, OSError) as error:
        raise SystemExit(f"Не удалось обработать протокол. {error}") from None


if __name__ == "__main__":
    main()
