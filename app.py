"""Small WSGI task manager backed by PostgreSQL."""

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from datetime import date
from http import cookies
from logging.handlers import RotatingFileHandler
from pathlib import Path
from urllib.parse import parse_qs
from wsgiref.simple_server import make_server

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:  # Tests for pure logic do not need the database driver.
    psycopg = None
    dict_row = None

ROOT = Path(__file__).parent

auth_logger = logging.getLogger("task_manager.auth")
auth_logger.setLevel(logging.INFO)
auth_logger.propagate = False
if not auth_logger.handlers:
    auth_handler = RotatingFileHandler(
        ROOT / "auth.log",
        maxBytes=25 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    auth_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    auth_logger.addHandler(auth_handler)

CATEGORIES = {"Личное", "Учёба", "Работа"}
PRIORITIES = {"низкий", "обычный", "высокий"}
STATUSES = {"active", "completed", "all"}
COOKIE_NAME = "task_session"
SESSION_TTL = 60 * 60 * 24 * 7


def load_env_file():
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def database_url():
    return os.environ.get("DATABASE_URL", "postgresql://task_manager:change-me@localhost:5432/task_manager")


def get_connection():
    if psycopg is None:
        raise RuntimeError("Установите зависимости командой: pip install -r requirements.txt")
    return psycopg.connect(database_url(), row_factory=dict_row)


def hash_password(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    derived = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 210_000)
    return f"{salt.hex()}:{derived.hex()}"


def verify_password(password, stored):
    try:
        salt_hex, digest_hex = stored.split(":", 1)
        expected = bytes.fromhex(digest_hex)
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), 210_000)
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def initialize_database():
    with get_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id BIGSERIAL PRIMARY KEY,
                username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS tasks (
                id BIGSERIAL PRIMARY KEY,
                user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                title TEXT NOT NULL CHECK (char_length(title) BETWEEN 1 AND 160),
                description TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL CHECK (category IN ('Личное', 'Учёба', 'Работа')),
                priority TEXT NOT NULL CHECK (priority IN ('низкий', 'обычный', 'высокий')),
                due_date DATE,
                completed BOOLEAN NOT NULL DEFAULT FALSE,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        row = conn.execute("SELECT id FROM users WHERE username = %s", ("admin",)).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO users (username, password_hash) VALUES (%s, %s)",
                ("admin", hash_password("qwerty")),
            )


def validate_task(data, partial=False):
    if not isinstance(data, dict):
        raise TypeError("Ожидается объект задачи")
    result = {}
    if not partial or "title" in data:
        title = str(data.get("title", "")).strip()
        if not title or len(title) > 160:
            raise ValueError("Название должно содержать от 1 до 160 символов")
        result["title"] = title
    if not partial or "description" in data:
        result["description"] = str(data.get("description", "")).strip()[:4000]
    if not partial or "category" in data:
        category = data.get("category", "Личное")
        if category not in CATEGORIES:
            raise ValueError("Выберите категорию из списка")
        result["category"] = category
    if not partial or "priority" in data:
        priority = data.get("priority", "обычный")
        if priority not in PRIORITIES:
            raise ValueError("Выберите приоритет из списка")
        result["priority"] = priority
    if not partial or "due_date" in data:
        due = data.get("due_date") or None
        if due:
            try:
                due = date.fromisoformat(due)
            except (TypeError, ValueError):
                raise ValueError("Срок должен быть корректной датой")
        result["due_date"] = due
    if "completed" in data:
        if not isinstance(data["completed"], bool):
            raise ValueError("Статус выполнения должен быть true или false")
        result["completed"] = data["completed"]
    return result


def json_response(start_response, payload, status="200 OK", headers=None):
    body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
    extra = [("Content-Type", "application/json; charset=utf-8"), ("Content-Length", str(len(body)))]
    if headers:
        extra.extend(headers)
    start_response(status, extra)
    return [body]


def read_json(environ):
    try:
        length = min(int(environ.get("CONTENT_LENGTH") or 0), 64_000)
        data = environ["wsgi.input"].read(length)
        return json.loads(data or b"{}")
    except (ValueError, json.JSONDecodeError):
        raise ValueError("Некорректный JSON")


def session_token(user_id):
    expires = int(time.time()) + SESSION_TTL
    payload = f"{user_id}:{expires}".encode()
    encoded = base64.urlsafe_b64encode(payload).decode().rstrip("=")
    secret = os.environ.get("SESSION_SECRET", "local-development-secret-change-me").encode()
    signature = hmac.new(secret, encoded.encode(), hashlib.sha256).hexdigest()
    return f"{encoded}.{signature}"


def user_from_cookie(environ):
    cookie = cookies.SimpleCookie()
    cookie.load(environ.get("HTTP_COOKIE", ""))
    morsel = cookie.get(COOKIE_NAME)
    if not morsel:
        return None
    try:
        encoded, signature = morsel.value.rsplit(".", 1)
        secret = os.environ.get("SESSION_SECRET", "local-development-secret-change-me").encode()
        expected = hmac.new(secret, encoded.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            return None
        payload = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode()
        user_id, expires = payload.split(":", 1)
        if int(expires) < int(time.time()):
            return None
        return int(user_id)
    except (ValueError, UnicodeDecodeError):
        return None


class TaskApp:
    def __call__(self, environ, start_response):
        method = environ.get("REQUEST_METHOD", "GET").upper()
        path = environ.get("PATH_INFO", "/")
        if method == "GET" and path == "/":
            return self.serve_static("index.html", start_response)
        if method == "GET" and path in ("/app.js", "/styles.css"):
            return self.serve_static(path.lstrip("/"), start_response)
        if path == "/api/login" and method == "POST":
            return self.login(environ, start_response)
        if path == "/api/logout" and method == "POST":
            return json_response(start_response, {"ok": True}, headers=[("Set-Cookie", f"{COOKIE_NAME}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax")])

        user_id = user_from_cookie(environ)
        if user_id is None:
            return json_response(start_response, {"error": "Войдите в аккаунт"}, "401 Unauthorized")
        if path == "/api/me" and method == "GET":
            with get_connection() as conn:
                user = conn.execute("SELECT username FROM users WHERE id = %s", (user_id,)).fetchone()
            if user is None:
                return json_response(start_response, {"error": "Пользователь не найден"}, "401 Unauthorized")
            return json_response(start_response, user)
        if path == "/api/stats" and method == "GET":
            return self.stats(user_id, start_response)
        if path == "/api/tasks" and method == "GET":
            return self.list_tasks(user_id, environ, start_response)
        if path == "/api/tasks" and method == "POST":
            return self.create_task(user_id, environ, start_response)
        if path.startswith("/api/tasks/"):
            task_id = path.rsplit("/", 1)[-1]
            if not task_id.isdigit():
                return json_response(start_response, {"error": "Задача не найдена"}, "404 Not Found")
            if method == "PATCH":
                return self.update_task(user_id, int(task_id), environ, start_response)
            if method == "DELETE":
                return self.delete_task(user_id, int(task_id), start_response)
        return json_response(start_response, {"error": "Страница не найдена"}, "404 Not Found")

    def serve_static(self, filename, start_response):
        path = ROOT / "static" / filename
        content_type = "text/html; charset=utf-8" if filename.endswith(".html") else ("text/javascript; charset=utf-8" if filename.endswith(".js") else "text/css; charset=utf-8")
        body = path.read_bytes()
        start_response("200 OK", [("Content-Type", content_type), ("Content-Length", str(len(body)))])
        return [body]

    def login(self, environ, start_response):
        try:
            data = read_json(environ)
            if not isinstance(data, dict):
                raise TypeError("Ожидается объект с именем пользователя и паролем")
        except (TypeError, ValueError) as exc:
            return json_response(start_response, {"error": str(exc)}, "400 Bad Request")
        username = str(data.get("username", "")).strip()
        password = str(data.get("password", ""))
        with get_connection() as conn:
            user = conn.execute("SELECT id, username, password_hash FROM users WHERE username = %s", (username,)).fetchone()
        if not user or not verify_password(password, user["password_hash"]):
            auth_logger.warning("Неудачная попытка входа: пользователь=%r", username)
            return json_response(start_response, {"error": "Неверное имя пользователя или пароль"}, "401 Unauthorized")
        auth_logger.info("Успешный вход: пользователь=%r", user["username"])
        token = session_token(user["id"])
        cookie = f"{COOKIE_NAME}={token}; Path=/; Max-Age={SESSION_TTL}; HttpOnly; SameSite=Lax"
        return json_response(start_response, {"username": user["username"]}, headers=[("Set-Cookie", cookie)])

    def stats(self, user_id, start_response):
        with get_connection() as conn:
            row = conn.execute("""
                SELECT COUNT(*) AS total,
                       COUNT(*) FILTER (WHERE NOT completed) AS active,
                       COUNT(*) FILTER (WHERE NOT completed AND due_date < CURRENT_DATE) AS overdue,
                       COUNT(*) FILTER (WHERE completed) AS completed
                FROM tasks WHERE user_id = %s
            """, (user_id,)).fetchone()
        return json_response(start_response, row)

    def list_tasks(self, user_id, environ, start_response):
        query = parse_qs(environ.get("QUERY_STRING", ""))
        search = query.get("q", [""])[0].strip()
        category = query.get("category", [""])[0]
        status = query.get("status", ["all"])[0]
        if status not in STATUSES:
            status = "all"
        sql = "SELECT id, title, description, category, priority, due_date, completed, created_at FROM tasks WHERE user_id = %s"
        params = [user_id]
        if search:
            sql += " AND (title ILIKE %s OR description ILIKE %s)"
            params.extend([f"%{search}%", f"%{search}%"])
        if category in CATEGORIES:
            sql += " AND category = %s"
            params.append(category)
        if status == "active":
            sql += " AND NOT completed"
        elif status == "completed":
            sql += " AND completed"
        sql += " ORDER BY completed ASC, due_date ASC NULLS LAST, created_at DESC"
        with get_connection() as conn:
            rows = conn.execute(sql, params).fetchall()
        return json_response(start_response, rows)

    def create_task(self, user_id, environ, start_response):
        try:
            task = validate_task(read_json(environ))
        except (TypeError, ValueError) as exc:
            return json_response(start_response, {"error": str(exc)}, "400 Bad Request")
        with get_connection() as conn:
            row = conn.execute("""
                INSERT INTO tasks (user_id, title, description, category, priority, due_date)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id, title, description, category, priority, due_date, completed, created_at
            """, (user_id, task["title"], task["description"], task["category"], task["priority"], task["due_date"])).fetchone()
        return json_response(start_response, row, "201 Created")

    def update_task(self, user_id, task_id, environ, start_response):
        try:
            changes = validate_task(read_json(environ), partial=True)
        except (TypeError, ValueError) as exc:
            return json_response(start_response, {"error": str(exc)}, "400 Bad Request")
        if not changes:
            return json_response(start_response, {"error": "Нет изменений"}, "400 Bad Request")
        assignments = ", ".join(f"{key} = %s" for key in changes)
        values = list(changes.values()) + [user_id, task_id]
        with get_connection() as conn:
            row = conn.execute(f"""
                UPDATE tasks SET {assignments}, updated_at = NOW()
                WHERE user_id = %s AND id = %s
                RETURNING id, title, description, category, priority, due_date, completed, created_at
            """, values).fetchone()
        if row is None:
            return json_response(start_response, {"error": "Задача не найдена"}, "404 Not Found")
        return json_response(start_response, row)

    def delete_task(self, user_id, task_id, start_response):
        with get_connection() as conn:
            result = conn.execute("DELETE FROM tasks WHERE user_id = %s AND id = %s", (user_id, task_id))
        if result.rowcount == 0:
            return json_response(start_response, {"error": "Задача не найдена"}, "404 Not Found")
        return json_response(start_response, {"ok": True})


app = TaskApp()


if __name__ == "__main__":
    load_env_file()
    initialize_database()
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    print(f"Task manager is running at http://{host}:{port}")
    make_server(host, port, app).serve_forever()
