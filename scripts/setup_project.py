#!/usr/bin/env python3
"""Provision the local PostgreSQL database and prepare the task manager."""

import getpass
import os
import re
import secrets
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = ROOT / ".env"


def read_env():
    values = {}
    if ENV_PATH.exists():
        for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip("\"'")
    return values


def write_env(values):
    ordered_keys = ["DATABASE_URL", "HOST", "PORT", "SESSION_SECRET", "TASK_MANAGER_DB_NAME", "TASK_MANAGER_DB_USER", "TASK_MANAGER_DB_PASSWORD"]
    lines = ["# Создано скриптом scripts/setup.sh. Не публикуйте этот файл."]
    for key in ordered_keys:
        if values.get(key):
            lines.append(f"{key}={values[key]}")
    ENV_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        ENV_PATH.chmod(0o600)
    except OSError:
        pass


def run(command, **kwargs):
    print("$", " ".join(str(part) for part in command))
    subprocess.run(command, cwd=ROOT, check=True, **kwargs)


def ensure_postgres(port):
    if not shutil.which("psql") or not shutil.which("pg_isready"):
        raise SystemExit(
            "Не найдены psql/pg_isready. Установите PostgreSQL Server и клиент "
            "для вашей ОС, затем повторите ./scripts/setup.sh. Создавать базу вручную не нужно."
        )
    check = ["pg_isready", "-h", "localhost", "-p", port]
    if subprocess.run(check, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0:
        return
    if shutil.which("systemctl"):
        service = ["systemctl", "start", "postgresql"]
        if os.geteuid() != 0 and shutil.which("sudo"):
            service = ["sudo", *service]
        subprocess.run(service, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if subprocess.run(check, check=False, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode != 0:
        raise SystemExit(
            "PostgreSQL установлен, но сервер не отвечает на localhost:" + port + ". "
            "Запустите службу PostgreSQL и повторите ./scripts/setup.sh."
        )


def psql_admin(sql, variables, show_output=True):
    options = ["-X", "-q", "-t", "-A", "-v", "ON_ERROR_STOP=1"]
    variable_args = []
    for key, value in variables.items():
        variable_args.extend(["-v", f"{key}={value}"])
    admin_url = os.environ.get("PG_ADMIN_URL")
    candidates = []
    if admin_url:
        candidates.append(["psql", *options, *variable_args, admin_url])
    else:
        base = ["psql", *options, *variable_args]
        candidates.append(base)
        if getpass.getuser() != "postgres" and shutil.which("sudo"):
            candidates.append(["sudo", "-u", "postgres", *base])
        if getpass.getuser() != "postgres" and shutil.which("runuser"):
            candidates.append(["runuser", "-u", "postgres", "--", *base])
    errors = []
    for command in candidates:
        result = subprocess.run(command + ["-f", "-"], check=False, cwd=ROOT, input=sql, text=True, capture_output=True)
        if result.returncode == 0:
            output = result.stdout.strip()
            if output and show_output:
                print(output)
            return output
        errors.append(result.stderr.strip())
    message = next((error for error in reversed(errors) if error), "Не удалось подключиться к PostgreSQL с правами администратора.")
    raise SystemExit(message + "\nЕсли нужен другой администратор, задайте PG_ADMIN_URL и повторите запуск.")


def configure_password_auth(values):
    db_name = values["TASK_MANAGER_DB_NAME"]
    db_user = values["TASK_MANAGER_DB_USER"]
    hba_path = psql_admin("SHOW hba_file;\n", {}, show_output=False)
    if not hba_path:
        raise SystemExit("Не удалось определить путь к pg_hba.conf.")
    update_script = '''from pathlib import Path
import sys
path = Path(sys.argv[1])
name, user = sys.argv[2:4]
start = "# >>> task-manager password authentication >>>"
end = "# <<< task-manager password authentication <<<"
content = path.read_text(encoding="utf-8")
lines = content.splitlines()
if start in lines and end in lines:
    left, right = lines.index(start), lines.index(end)
    if right < left:
        raise SystemExit("Некорректный блок task-manager в pg_hba.conf")
    del lines[left:right + 1]
block = [start,
         f"host {name} {user} 127.0.0.1/32 scram-sha-256",
         f"host {name} {user} ::1/128 scram-sha-256",
         end]
path.write_text("\\n".join(block + lines) + "\\n", encoding="utf-8")
'''
    command = [sys.executable, "-c", update_script, hba_path, db_name, db_user]
    if getpass.getuser() == "postgres":
        elevated = command
    elif shutil.which("sudo"):
        elevated = ["sudo", "-u", "postgres", *command]
    elif os.geteuid() == 0 and shutil.which("runuser"):
        elevated = ["runuser", "-u", "postgres", "--", *command]
    else:
        raise SystemExit("Для обновления pg_hba.conf нужен sudo-доступ пользователя postgres.")
    try:
        subprocess.run(elevated, cwd=ROOT, check=True)
    except subprocess.CalledProcessError as exc:
        raise SystemExit("Не удалось добавить правило парольной авторизации в pg_hba.conf.") from exc
    psql_admin("SELECT pg_reload_conf();\n", {}, show_output=False)


def provision_database(values):
    name = values["TASK_MANAGER_DB_NAME"]
    user = values["TASK_MANAGER_DB_USER"]
    password = values["TASK_MANAGER_DB_PASSWORD"]
    variables = {"db_name": name, "db_user": user, "db_password": password}
    psql_admin(
        "SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'db_user', :'db_password') "
        "WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'db_user')\n\\gexec\n",
        variables,
    )
    psql_admin("SELECT format('ALTER ROLE %I WITH LOGIN PASSWORD %L', :'db_user', :'db_password')\n\\gexec\n", variables)
    psql_admin(
        "SELECT format('CREATE DATABASE %I OWNER %I', :'db_name', :'db_user') "
        "WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'db_name')\n\\gexec\n",
        variables,
    )
    psql_admin("SELECT format('ALTER DATABASE %I OWNER TO %I', :'db_name', :'db_user')\n\\gexec\n", variables)


def main():
    values = read_env()
    name = values.get("TASK_MANAGER_DB_NAME") or os.environ.get("TASK_MANAGER_DB_NAME", "task_manager")
    user = values.get("TASK_MANAGER_DB_USER") or os.environ.get("TASK_MANAGER_DB_USER", "task_manager")
    for label, item in (("имя базы", name), ("имя пользователя", user)):
        if not re.fullmatch(r"[A-Za-z0-9_]+", item):
            raise SystemExit(f"Недопустимое {label}: {item!r}. Используйте латинские буквы, цифры и _.")
    values["TASK_MANAGER_DB_NAME"] = name
    values["TASK_MANAGER_DB_USER"] = user
    values["TASK_MANAGER_DB_PASSWORD"] = values.get("TASK_MANAGER_DB_PASSWORD") or os.environ.get("TASK_MANAGER_DB_PASSWORD") or secrets.token_urlsafe(24)
    values["SESSION_SECRET"] = values.get("SESSION_SECRET") or secrets.token_urlsafe(48)
    values["HOST"] = values.get("HOST", "127.0.0.1")
    values["PORT"] = values.get("PORT", "8000")
    db_host = values.get("TASK_MANAGER_DB_HOST") or os.environ.get("TASK_MANAGER_DB_HOST", "localhost")
    db_port = values.get("TASK_MANAGER_DB_PORT") or os.environ.get("TASK_MANAGER_DB_PORT", os.environ.get("PGPORT", "5432"))
    values["TASK_MANAGER_DB_HOST"] = db_host
    values["TASK_MANAGER_DB_PORT"] = db_port
    password = values["TASK_MANAGER_DB_PASSWORD"]
    values["DATABASE_URL"] = f"postgresql://{user}:{quote(password, safe='')}@{db_host}:{db_port}/{name}"

    ensure_postgres(db_port)
    print("Создаю пользователя PostgreSQL и базу данных (повторный запуск безопасен)...")
    provision_database(values)
    print("Настраиваю парольное подключение только для базы и пользователя приложения...")
    configure_password_auth(values)
    write_env(values)

    venv_python = ROOT / ".venv" / "bin" / "python"
    if not venv_python.exists():
        run([sys.executable, "-m", "venv", str(ROOT / ".venv")])
    run([str(venv_python), "-m", "pip", "install", "-r", str(ROOT / "requirements.txt")])
    run([str(venv_python), "-c", "import app; app.load_env_file(); app.initialize_database()"])
    print("\nГотово. Таблицы созданы, демо-пользователь admin / qwerty добавлен.")
    print("Запустите сайт командой: ./scripts/run.sh")


if __name__ == "__main__":
    main()
