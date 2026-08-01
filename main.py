"""
══════════════════════════════════════════════════════════════
بوت استضافة Python — مدير المشاريع
══════════════════════════════════════════════════════════════
يتحكم في رفع بوت Python واستضافته وتشغيله بالكامل.
لا يعتمد على أسماء ملفات ثابتة — يكتشف نقطة الدخول تلقائياً.
"""

import ast
import io
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path
from typing import Optional

import psutil
import telebot
from telebot import types

# ══════════════════════════════════════════════
# الإعدادات
# ══════════════════════════════════════════════
# البوت المدير يستخدم MANAGER_BOT_TOKEN وMANAGER_ADMIN_ID الخاصين به.
# BOT_TOKEN وADMIN_ID مخصصة للبوت المستضاف وتُمرَّر إليه عند التشغيل.
BOT_TOKEN = os.environ.get("MANAGER_BOT_TOKEN", "8765968531:AAGSO-mLtFX1jyIDFTjY38E9_Tx1G0rUjN8")
ADMIN_ID  = int(os.environ.get("MANAGER_ADMIN_ID", os.environ.get("MANAGER_ADMIN_ID", "8654358490")))

if not BOT_TOKEN:
    raise RuntimeError("❌ MANAGER_BOT_TOKEN غير موجود في متغيرات البيئة")
if ADMIN_ID == 0:
    raise RuntimeError("❌ MANAGER_ADMIN_ID غير موجود في متغيرات البيئة")

BASE_DIR    = Path(__file__).resolve().parent
HOSTED_DIR  = BASE_DIR / "hosted"
STATE_FILE  = BASE_DIR / "bot_state.json"
LOG_FILE    = BASE_DIR / "runtime.log"
UPLOAD_DIR  = BASE_DIR / "uploads"

for _d in (HOSTED_DIR, UPLOAD_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# ══════════════════════════════════════════════
# Logging
# ══════════════════════════════════════════════
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger("hosting-manager")

bot = telebot.TeleBot(BOT_TOKEN, parse_mode="HTML")

# ══════════════════════════════════════════════
# State
# ══════════════════════════════════════════════
_state_lock = threading.Lock()

def load_state() -> dict:
    try:
        if STATE_FILE.exists():
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except Exception:
        pass
    return {"project": None, "entry_point": None, "waiting": None}

def save_state(state: dict) -> None:
    with _state_lock:
        STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

state = load_state()

# ══════════════════════════════════════════════
# إدارة العملية
# ══════════════════════════════════════════════
_proc: Optional[subprocess.Popen] = None
_proc_lock = threading.Lock()

def is_running() -> bool:
    with _proc_lock:
        return _proc is not None and _proc.poll() is None

def get_pid() -> Optional[int]:
    with _proc_lock:
        if _proc and _proc.poll() is None:
            return _proc.pid
    return None

def start_process() -> tuple[bool, str]:
    global _proc
    ep = state.get("entry_point")
    if not ep:
        return False, "لا توجد نقطة دخول محددة"
    ep_path = HOSTED_DIR / ep
    if not ep_path.exists():
        return False, f"الملف غير موجود: {ep}"
    if is_running():
        return False, "البوت يعمل بالفعل ▶️"
    with _proc_lock:
        try:
            log_file = open(LOG_FILE, "ab", buffering=0)
            ts = time.strftime("[%Y-%m-%d %H:%M:%S] ").encode()
            log_file.write(ts + "=== بدء التشغيل ===\n".encode("utf-8"))
            # ─────────────────────────────────────────────────────────────
            # عزل بيئة البوت المدير: نمنع تسرّب توكنات البوت المدير فقط.
            # BOT_TOKEN وADMIN_ID تُمرَّر للبوت المستضاف لأنه يحتاجهما.
            # ─────────────────────────────────────────────────────────────
            _BLOCKED_KEYS = {
                "MANAGER_BOT_TOKEN",
                "MANAGER_ADMIN_ID",
            }
            env = {k: v for k, v in os.environ.items() if k not in _BLOCKED_KEYS}
            env["PYTHONUNBUFFERED"] = "1"
            cmd = _build_command(ep_path)
            kwargs = {
                "cwd": str(HOSTED_DIR),
                "stdout": log_file,
                "stderr": subprocess.STDOUT,
                "env": env,
            }
            if hasattr(os, "setsid"):
                kwargs["start_new_session"] = True
            _proc = subprocess.Popen(cmd, **kwargs)
            log.info("بدأ التشغيل PID=%s CMD=%s", _proc.pid, cmd)
            return True, f"✅ تم التشغيل (PID: {_proc.pid})"
        except Exception as e:
            return False, f"❌ خطأ: {e}"

def stop_process() -> tuple[bool, str]:
    global _proc
    with _proc_lock:
        if _proc is None or _proc.poll() is not None:
            return False, "البوت متوقف بالفعل ⏹"
        try:
            try:
                os.killpg(os.getpgid(_proc.pid), signal.SIGTERM)
            except Exception:
                _proc.terminate()
            try:
                _proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(os.getpgid(_proc.pid), signal.SIGKILL)
                except Exception:
                    _proc.kill()
        except Exception as e:
            return False, f"❌ خطأ: {e}"
        finally:
            try:
                with open(LOG_FILE, "ab") as lf:
                    lf.write(time.strftime("[%Y-%m-%d %H:%M:%S] ").encode() + "=== إيقاف التشغيل ===\n".encode("utf-8"))
            except Exception:
                pass
        _proc = None
        return True, "✅ تم الإيقاف"

def restart_process() -> tuple[bool, str]:
    stop_process()
    time.sleep(1)
    return start_process()

def _build_command(ep_path: Path) -> list:
    name = ep_path.name.lower()
    if name.endswith(".py"):
        return [sys.executable, "-u", str(ep_path)]
    if name.endswith(".js"):
        for node in ("node", "nodejs"):
            if shutil.which(node):
                return [node, str(ep_path)]
    if name.endswith(".sh"):
        return ["/bin/bash", str(ep_path)]
    return [sys.executable, "-u", str(ep_path)]

# ══════════════════════════════════════════════
# كشف نقطة الدخول تلقائياً
# ══════════════════════════════════════════════
STDLIB_MODULES = {
    "os", "sys", "re", "io", "json", "time", "math", "random", "string",
    "datetime", "pathlib", "threading", "subprocess", "collections",
    "itertools", "functools", "typing", "abc", "enum", "dataclasses",
    "logging", "hashlib", "hmac", "base64", "struct", "socket", "ssl",
    "http", "urllib", "email", "html", "xml", "csv", "sqlite3", "pickle",
    "copy", "pprint", "traceback", "inspect", "ast", "dis", "gc",
    "signal", "queue", "multiprocessing", "concurrent", "asyncio",
    "shutil", "glob", "fnmatch", "tempfile", "stat", "zipfile", "tarfile",
    "configparser", "argparse", "getopt", "textwrap", "difflib",
    "contextlib", "weakref", "operator", "bisect", "heapq", "array",
    "__future__", "builtins", "warnings", "unittest", "doctest",
    "platform", "sysconfig", "site", "importlib", "pkgutil", "fcntl",
    "resource", "grp", "pwd", "pty", "tty", "termios", "curses",
}

PKG_MAP = {
    "telebot":        "pytelegrambotapi",
    "telegram":       "python-telegram-bot",
    "aiogram":        "aiogram",
    "pyrogram":       "pyrogram",
    "telethon":       "telethon",
    "flask":          "flask",
    "fastapi":        "fastapi",
    "django":         "django",
    "aiohttp":        "aiohttp",
    "requests":       "requests",
    "httpx":          "httpx",
    "psutil":         "psutil",
    "PIL":            "Pillow",
    "cv2":            "opencv-python",
    "numpy":          "numpy",
    "pandas":         "pandas",
    "scipy":          "scipy",
    "sklearn":        "scikit-learn",
    "matplotlib":     "matplotlib",
    "sqlalchemy":     "SQLAlchemy",
    "pymongo":        "pymongo",
    "redis":          "redis",
    "dotenv":         "python-dotenv",
    "yaml":           "PyYAML",
    "toml":           "toml",
    "bs4":            "beautifulsoup4",
    "lxml":           "lxml",
    "pydantic":       "pydantic",
    "uvicorn":        "uvicorn",
    "gunicorn":       "gunicorn",
    "celery":         "celery",
    "boto3":          "boto3",
    "google":         "google-api-python-client",
    "cryptography":   "cryptography",
    "paramiko":       "paramiko",
    "dropbox":        "dropbox",
    "stripe":         "stripe",
    "tweepy":         "tweepy",
    "discord":        "discord.py",
    "praw":           "praw",
    "instaloader":    "instaloader",
    "selenium":       "selenium",
    "playwright":     "playwright",
    "pyautogui":      "pyautogui",
    "pyperclip":      "pyperclip",
    "qrcode":         "qrcode",
    "barcode":        "python-barcode",
    "fpdf":           "fpdf2",
    "reportlab":      "reportlab",
    "openpyxl":       "openpyxl",
    "xlrd":           "xlrd",
    "xlwt":           "xlwt",
    "docx":           "python-docx",
    "pptx":           "python-pptx",
}

ENTRY_CANDIDATES = [
    "main.py", "app.py", "bot.py", "run.py", "start.py",
    "index.py", "__main__.py", "server.py", "launcher.py",
    "core.py", "handler.py", "manage.py",
]

def detect_entry_point(project_dir: Path) -> Optional[str]:
    """يكتشف نقطة الدخول بدون الاعتماد على أسماء ثابتة."""
    # 1) pyproject.toml — [project.scripts] أو name = "..."
    pp = project_dir / "pyproject.toml"
    if pp.exists():
        txt = pp.read_text(encoding="utf-8", errors="ignore")
        # [project.scripts]
        m = re.search(r'\[project\.scripts\][^\[]*?=\s*["\']([^"\']+):[^"\']+["\']', txt, re.S)
        if m:
            pkg = m.group(1).replace(".", "/")
            for candidate in [f"{pkg}.py", f"{pkg}/__main__.py", f"{pkg}/main.py"]:
                if (project_dir / candidate).exists():
                    return candidate
        # name = "zarbot" → zarbot/main.py أو zarbot/__main__.py
        name_m = re.search(r'^name\s*=\s*["\']([^"\']+)["\']', txt, re.M)
        if name_m:
            pkg_name = name_m.group(1).replace("-", "_")
            for candidate in [
                f"{pkg_name}/main.py",
                f"{pkg_name}/__main__.py",
                f"{pkg_name}/bot.py",
            ]:
                if (project_dir / candidate).exists():
                    return candidate

    # 2) .replit run command
    replit_f = project_dir / ".replit"
    if replit_f.exists():
        txt = replit_f.read_text(encoding="utf-8", errors="ignore")
        m = re.search(r'^run\s*=\s*["\'](.+)["\']', txt, re.M)
        if m:
            cmd = m.group(1).strip()
            parts = cmd.split()
            for p in parts:
                if p.endswith(".py"):
                    cand = Path(p)
                    if (project_dir / cand).exists():
                        return str(cand)

    # 3) ملفات مرشحة تحتوي على __name__ == "__main__"
    all_py = list(project_dir.rglob("*.py"))
    has_main = []
    for f in all_py:
        try:
            src = f.read_text(encoding="utf-8", errors="ignore")
            if '__name__' in src and '__main__' in src:
                rel = str(f.relative_to(project_dir))
                has_main.append(rel)
        except Exception:
            pass

    for name in ENTRY_CANDIDATES:
        if name in has_main:
            return name
        for hm in has_main:
            if Path(hm).name == name:
                return hm

    # 4) أي مرشح موجود (بدون فحص __main__)
    for name in ENTRY_CANDIDATES:
        if (project_dir / name).exists():
            return name

    # 5) أول ملف .py يحتوي على حارس __main__ (الجذر أولاً)
    if has_main:
        has_main.sort(key=lambda x: (x.count("/"), x))
        return has_main[0]

    # 6) أي ملف .py
    if all_py:
        all_py.sort(key=lambda x: (len(x.parts), x.name))
        return str(all_py[0].relative_to(project_dir))

    return None

def extract_imports(project_dir: Path) -> set:
    """يستخرج كل الاستيرادات من ملفات .py."""
    imports = set()
    for f in project_dir.rglob("*.py"):
        try:
            src = f.read_text(encoding="utf-8", errors="ignore")
            for line in src.splitlines():
                line = line.strip()
                m = re.match(r'^import\s+([\w,\s]+)', line)
                if m:
                    for pkg in m.group(1).split(","):
                        imports.add(pkg.strip().split(".")[0])
                m = re.match(r'^from\s+([\w.]+)\s+import', line)
                if m:
                    imports.add(m.group(1).split(".")[0])
        except Exception:
            pass
    return imports - STDLIB_MODULES

def _parse_pyproject_deps(project_dir: Path) -> list:
    """يقرأ dependencies من pyproject.toml ويعيدها كقائمة."""
    pp = project_dir / "pyproject.toml"
    if not pp.exists():
        return []
    try:
        txt = pp.read_text(encoding="utf-8", errors="ignore")
        # اقرأ كتلة [project] dependencies
        m = re.search(
            r'\[project\].*?dependencies\s*=\s*\[(.*?)\]',
            txt, re.S
        )
        if not m:
            return []
        raw = m.group(1)
        pkgs = []
        for item in re.findall(r'["\']([^"\']+)["\']', raw):
            # أزل محددات الإصدار كـ >=1.0 لكن احتفظ باسم الحزمة
            pkg_name = re.split(r'[>=<!~\s]', item.strip())[0].strip()
            if pkg_name:
                pkgs.append(pkg_name)
        return pkgs
    except Exception:
        return []

def auto_generate_requirements(project_dir: Path) -> str:
    """يولّد requirements.txt من pyproject.toml أولاً ثم من الاستيرادات."""
    # أولوية: pyproject.toml dependencies
    pyproject_pkgs = _parse_pyproject_deps(project_dir)
    if pyproject_pkgs:
        return "\n".join(sorted(set(pyproject_pkgs))) + "\n"

    # احتياطي: استخلاص من الاستيرادات
    found = extract_imports(project_dir)
    pkgs = []
    for imp in sorted(found):
        pip_name = PKG_MAP.get(imp, imp)
        pkgs.append(pip_name)
    return "\n".join(sorted(set(pkgs))) + "\n" if pkgs else ""

def get_requirements_path(project_dir: Path) -> Optional[Path]:
    """يجد requirements.txt في أي مستوى."""
    for f in project_dir.rglob("requirements*.txt"):
        return f
    return None

# ══════════════════════════════════════════════
# قياس الموارد
# ══════════════════════════════════════════════
def measure_resources() -> dict:
    pid = get_pid()
    result = {"cpu": 0.0, "ram_mb": 0.0, "threads": 0, "procs": 0}
    if pid is None:
        return result
    try:
        root = psutil.Process(pid)
        children = root.children(recursive=True)
        all_procs = [root] + children
        ram = 0.0
        cpu = 0.0
        threads = 0
        alive = 0
        for p in all_procs:
            try:
                ram += p.memory_info().rss
                cpu += p.cpu_percent(interval=0.1)
                threads += p.num_threads()
                alive += 1
            except Exception:
                pass
        result["cpu"]     = round(cpu, 1)
        result["ram_mb"]  = round(ram / (1024 * 1024), 1)
        result["threads"] = threads
        result["procs"]   = alive
    except Exception:
        pass
    return result

def host_resources() -> dict:
    """موارد الجهاز المضيف بالكامل."""
    try:
        vm = psutil.virtual_memory()
        return {
            "host_cpu":    round(psutil.cpu_percent(interval=0.5), 1),
            "host_ram_mb": round(vm.used / (1024 * 1024), 1),
            "host_ram_total_mb": round(vm.total / (1024 * 1024), 1),
            "host_ram_pct": round(vm.percent, 1),
        }
    except Exception:
        return {}

def get_dir_size(path: Path) -> int:
    """يحسب حجم مجلد بالبايت."""
    total = 0
    try:
        for f in path.rglob("*"):
            if f.is_file():
                try:
                    total += f.stat().st_size
                except Exception:
                    pass
    except Exception:
        pass
    return total

def fmt_size(size_bytes: int) -> str:
    """يحوّل الحجم لصيغة مقروءة."""
    if size_bytes < 1024:
        return f"{size_bytes} B"
    elif size_bytes < 1024 ** 2:
        return f"{size_bytes / 1024:.1f} KB"
    elif size_bytes < 1024 ** 3:
        return f"{size_bytes / (1024 ** 2):.2f} MB"
    else:
        return f"{size_bytes / (1024 ** 3):.2f} GB"

def disk_stats() -> dict:
    """إحصاءات المساحة — أحجام فعلية للمجلدات فقط."""
    result = {}
    mgr_size = 0
    try:
        for f in BASE_DIR.rglob("*"):
            if f.is_file() and not str(f).startswith(str(HOSTED_DIR)) and f != LOG_FILE:
                try:
                    mgr_size += f.stat().st_size
                except Exception:
                    pass
    except Exception:
        pass
    result["manager_size"] = mgr_size
    result["hosted_size"]  = get_dir_size(HOSTED_DIR)
    try:
        result["log_size"] = LOG_FILE.stat().st_size if LOG_FILE.exists() else 0
    except Exception:
        result["log_size"] = 0
    try:
        result["hosted_files"] = sum(1 for f in HOSTED_DIR.rglob("*") if f.is_file())
    except Exception:
        result["hosted_files"] = 0
    return result

# ══════════════════════════════════════════════
# قراءة السجل
# ══════════════════════════════════════════════
def read_log(lines: int = 50) -> str:
    if not LOG_FILE.exists():
        return "(لا توجد سجلات بعد)"
    try:
        content = LOG_FILE.read_bytes()
        decoded = content.decode("utf-8", errors="replace")
        all_lines = decoded.splitlines()
        tail = all_lines[-lines:]
        return "\n".join(tail) or "(سجل فارغ)"
    except Exception as e:
        return f"(خطأ في القراءة: {e})"

def clear_log() -> None:
    try:
        LOG_FILE.write_bytes(b"")
    except Exception:
        pass

# ══════════════════════════════════════════════
# لوحات المفاتيح
# ══════════════════════════════════════════════
def main_kb(project_loaded: bool, running: bool) -> types.InlineKeyboardMarkup:
    kb = types.InlineKeyboardMarkup(row_width=2)
    if not project_loaded:
        kb.add(types.InlineKeyboardButton("📤 رفع البوت (Upload Bot)", callback_data="upload_zip"))
        return kb

    if running:
        kb.add(
            types.InlineKeyboardButton("⏹ إيقاف",          callback_data="stop"),
            types.InlineKeyboardButton("🔄 إعادة تشغيل",   callback_data="restart"),
        )
    else:
        kb.add(
            types.InlineKeyboardButton("▶️ تشغيل",          callback_data="start"),
            types.InlineKeyboardButton("🔄 إعادة تشغيل",   callback_data="restart"),
        )

    kb.add(
        types.InlineKeyboardButton("📦 تثبيت المكتبات",  callback_data="install_libs"),
        types.InlineKeyboardButton("📜 السجلات",          callback_data="show_logs"),
    )
    kb.add(
        types.InlineKeyboardButton("📊 CPU & RAM",        callback_data="resources"),
        types.InlineKeyboardButton("💽 المساحة",          callback_data="disk_stats"),
    )
    kb.add(
        types.InlineKeyboardButton("📁 الملفات",          callback_data="list_files"),
    )
    kb.add(
        types.InlineKeyboardButton("📤 استبدال ZIP",      callback_data="replace_zip"),
        types.InlineKeyboardButton("🗑 حذف المشروع",      callback_data="delete_project"),
    )
    kb.add(types.InlineKeyboardButton("📄 تحديد ملف التشغيل", callback_data="select_entry"))
    kb.add(types.InlineKeyboardButton("🔄 تحديث الحالة",  callback_data="refresh"))
    return kb

def entry_files_kb(files: list) -> types.InlineKeyboardMarkup:
    kb = types.InlineKeyboardMarkup(row_width=1)
    for filename in files:
        kb.add(types.InlineKeyboardButton(
            f"▶️ {filename}",
            callback_data=f"entry_select|{filename}",
        ))
    kb.add(types.InlineKeyboardButton("🔙 رجوع", callback_data="back_main"))
    return kb

def files_kb(files: list, page: int = 0) -> types.InlineKeyboardMarkup:
    kb = types.InlineKeyboardMarkup(row_width=1)
    page_size = 10
    start = page * page_size
    chunk = files[start:start + page_size]
    for f in chunk:
        kb.add(types.InlineKeyboardButton(f"📄 {f}", callback_data=f"file_action|{f}"))
    nav = []
    if page > 0:
        nav.append(types.InlineKeyboardButton("⬅️ السابق", callback_data=f"files_page|{page-1}"))
    if start + page_size < len(files):
        nav.append(types.InlineKeyboardButton("➡️ التالي", callback_data=f"files_page|{page+1}"))
    if nav:
        kb.row(*nav)
    kb.add(types.InlineKeyboardButton("🔙 رجوع", callback_data="back_main"))
    return kb

def file_action_kb(filename: str) -> types.InlineKeyboardMarkup:
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton("📥 تنزيل", callback_data=f"file_download|{filename}"),
        types.InlineKeyboardButton("🗑 حذف",   callback_data=f"file_delete|{filename}"),
    )
    kb.add(types.InlineKeyboardButton("🔙 رجوع للملفات", callback_data="list_files"))
    return kb

def back_kb() -> types.InlineKeyboardMarkup:
    kb = types.InlineKeyboardMarkup()
    kb.add(types.InlineKeyboardButton("🔙 القائمة الرئيسية", callback_data="back_main"))
    return kb

def confirm_kb(yes_data: str, no_data: str) -> types.InlineKeyboardMarkup:
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton("✅ نعم", callback_data=yes_data),
        types.InlineKeyboardButton("❌ لا",  callback_data=no_data),
    )
    return kb

def logs_kb() -> types.InlineKeyboardMarkup:
    kb = types.InlineKeyboardMarkup(row_width=2)
    kb.add(
        types.InlineKeyboardButton("🔄 تحديث",          callback_data="show_logs"),
        types.InlineKeyboardButton("🗑 مسح السجل",      callback_data="clear_log"),
    )
    kb.add(
        types.InlineKeyboardButton("📜 آخر 100 سطر",    callback_data="logs_100"),
        types.InlineKeyboardButton("📜 آخر 200 سطر",    callback_data="logs_200"),
    )
    kb.add(types.InlineKeyboardButton("🔙 رجوع",        callback_data="back_main"))
    return kb

# ══════════════════════════════════════════════
# نص الحالة
# ══════════════════════════════════════════════
def status_text() -> str:
    proj = state.get("project")
    ep   = state.get("entry_point")
    run  = is_running()
    pid  = get_pid()

    if not proj:
        return (
            "🤖 <b>بوت استضافة Python</b>\n\n"
            "⚠️ لا يوجد مشروع مرفوع بعد.\n\n"
            "اضغط <b>📤 رفع البوت</b> لرفع ملف ZIP."
        )

    status_icon = "🟢 يعمل" if run else "🔴 متوقف"
    pid_str     = f" (PID: {pid})" if pid else ""

    return (
        f"🤖 <b>بوت استضافة Python</b>\n\n"
        f"📦 المشروع: <code>{he(proj)}</code>\n"
        f"📄 نقطة الدخول: <code>{he(ep or 'غير محددة')}</code>\n"
        f"⚡️ الحالة: {status_icon}{pid_str}\n\n"
        f"اختر عملية:"
    )

def he(txt) -> str:
    return str(txt).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

# ══════════════════════════════════════════════
# انتظار الرسائل
# ══════════════════════════════════════════════
_waiting: dict = {}  # uid → action_name
_waiting_lock = threading.Lock()

def set_waiting(uid: int, action: str) -> None:
    with _waiting_lock:
        _waiting[uid] = action

def pop_waiting(uid: int) -> Optional[str]:
    with _waiting_lock:
        return _waiting.pop(uid, None)

def get_waiting(uid: int) -> Optional[str]:
    with _waiting_lock:
        return _waiting.get(uid)

# ══════════════════════════════════════════════
# معالجات الأوامر
# ══════════════════════════════════════════════
def check_admin(uid: int) -> bool:
    return uid == ADMIN_ID

@bot.message_handler(commands=["start", "menu"])
def cmd_start(msg):
    if not check_admin(msg.from_user.id):
        bot.send_message(msg.chat.id, "❌ غير مصرح لك باستخدام هذا البوت.")
        return
    pop_waiting(msg.from_user.id)
    proj = state.get("project")
    bot.send_message(
        msg.chat.id,
        status_text(),
        reply_markup=main_kb(bool(proj), is_running()),
    )

@bot.message_handler(commands=["cancel"])
def cmd_cancel(msg):
    if not check_admin(msg.from_user.id):
        return
    pop_waiting(msg.from_user.id)
    bot.send_message(msg.chat.id, "❌ تم الإلغاء.", reply_markup=back_kb())

# ══════════════════════════════════════════════
# معالج استقبال الملفات
# ══════════════════════════════════════════════
@bot.message_handler(content_types=["document"])
def handle_document(msg):
    if not check_admin(msg.from_user.id):
        return
    uid = msg.from_user.id
    waiting = pop_waiting(uid)

    if waiting not in ("upload_zip", "replace_zip", "add_file"):
        bot.send_message(msg.chat.id, "⚠️ لا أتوقع ملفاً الآن.\n\nاضغط /start لعرض القائمة.")
        return

    doc = msg.document
    fname = doc.file_name or "upload.bin"

    # رفع ZIP
    if waiting in ("upload_zip", "replace_zip"):
        if not fname.lower().endswith(".zip"):
            bot.send_message(msg.chat.id, "❌ يجب أن يكون الملف بصيغة <b>ZIP</b>.", reply_markup=back_kb())
            set_waiting(uid, waiting)  # أعِد الانتظار
            return

        if doc.file_size and doc.file_size > 50 * 1024 * 1024:
            bot.send_message(msg.chat.id, "❌ حجم الملف كبير جداً (الحد 50MB).", reply_markup=back_kb())
            return

        progress_msg = bot.send_message(msg.chat.id, "⏳ جارٍ تنزيل الملف…")
        try:
            file_info = bot.get_file(doc.file_id)
            data = bot.download_file(file_info.file_path)
        except Exception as e:
            bot.edit_message_text(f"❌ فشل التنزيل: {he(e)}", msg.chat.id, progress_msg.message_id)
            return

        bot.edit_message_text("⏳ جارٍ فك الضغط وتحليل المشروع…", msg.chat.id, progress_msg.message_id)

        # إيقاف العملية إن كانت تعمل
        if is_running():
            stop_process()

        # حذف الملفات القديمة
        if HOSTED_DIR.exists():
            shutil.rmtree(HOSTED_DIR, ignore_errors=True)
        HOSTED_DIR.mkdir(parents=True, exist_ok=True)

        # فك الضغط
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                # تحقق من وجود مجلد جذري وحيد
                names = zf.namelist()
                top_dirs = set()
                for n in names:
                    parts = Path(n).parts
                    if parts:
                        top_dirs.add(parts[0])

                if len(top_dirs) == 1 and all(
                    n.startswith(list(top_dirs)[0] + "/") or n == list(top_dirs)[0]
                    for n in names
                ):
                    # استخرج المحتويات داخل المجلد مباشرة
                    root = list(top_dirs)[0] + "/"
                    for member in zf.infolist():
                        if member.filename.startswith(root) and member.filename != root:
                            member.filename = member.filename[len(root):]
                            zf.extract(member, HOSTED_DIR)
                else:
                    zf.extractall(HOSTED_DIR)
        except Exception as e:
            bot.edit_message_text(f"❌ فشل فك الضغط: {he(e)}", msg.chat.id, progress_msg.message_id)
            return

        # كشف نقطة الدخول
        ep = detect_entry_point(HOSTED_DIR)
        state["project"]     = fname
        state["entry_point"] = ep
        save_state(state)

        # إحصاءات الملفات
        all_files = list(HOSTED_DIR.rglob("*"))
        file_count = sum(1 for f in all_files if f.is_file())
        req_path   = get_requirements_path(HOSTED_DIR)
        # فحص pyproject.toml كمصدر بديل للمكتبات
        has_pyproject_deps = bool(_parse_pyproject_deps(HOSTED_DIR))
        if req_path:
            req_note = f"✅ يوجد <code>requirements.txt</code>"
        elif has_pyproject_deps:
            req_note = "✅ يوجد <code>pyproject.toml</code> بتبعيات — اضغط <b>📦 تثبيت المكتبات</b>"
        else:
            req_note = "⚠️ لا يوجد <code>requirements.txt</code> — يمكن توليده تلقائياً"

        text = (
            f"✅ <b>تم رفع المشروع بنجاح!</b>\n\n"
            f"📦 الملف: <code>{he(fname)}</code>\n"
            f"📁 عدد الملفات: <b>{file_count}</b>\n"
            f"📄 نقطة الدخول: <code>{he(ep or 'لم تُكتشف')}</code>\n"
            f"{req_note}\n\n"
            f"{'ℹ️ قد تحتاج لتحديد نقطة الدخول يدوياً عبر /setentry' if not ep else ''}"
        )
        clear_log()
        bot.edit_message_text(text, msg.chat.id, progress_msg.message_id, reply_markup=main_kb(True, False))
        return

    # إضافة ملف للمشروع
    if waiting == "add_file":
        if not state.get("project"):
            bot.send_message(msg.chat.id, "❌ لا يوجد مشروع مرفوع.", reply_markup=back_kb())
            return
        try:
            safe_name = Path(fname).name
            if not safe_name:
                safe_name = f"file_{int(time.time())}.bin"
            dest = HOSTED_DIR / safe_name
            file_info = bot.get_file(doc.file_id)
            data = bot.download_file(file_info.file_path)
            dest.write_bytes(data)

            if safe_name.lower() in ("requirements.txt", "requirements-dev.txt"):
                bot.send_message(
                    msg.chat.id,
                    f"✅ تم حفظ <code>{he(safe_name)}</code>.\n\n"
                    "💡 اضغط <b>📦 تثبيت المكتبات</b> لتثبيتها.",
                    reply_markup=main_kb(True, is_running()),
                )
            else:
                bot.send_message(
                    msg.chat.id,
                    f"✅ تمت إضافة الملف: <code>{he(safe_name)}</code>",
                    reply_markup=main_kb(True, is_running()),
                )
        except Exception as e:
            bot.send_message(msg.chat.id, f"❌ خطأ: {he(e)}", reply_markup=back_kb())

# ══════════════════════════════════════════════
# تثبيت المكتبات (في خيط منفصل)
# ══════════════════════════════════════════════
def install_libraries_async(chat_id: int, msg_id: int) -> None:
    def _run():
        req_path = get_requirements_path(HOSTED_DIR)
        generated = False

        if not req_path:
            # محاولة توليد من pyproject.toml أولاً ثم من الاستيرادات
            bot.edit_message_text(
                "⏳ لا يوجد requirements.txt — جارٍ توليده…",
                chat_id, msg_id
            )
            content = auto_generate_requirements(HOSTED_DIR)
            if not content.strip():
                bot.edit_message_text(
                    "ℹ️ لم يُعثر على مكتبات خارجية للتثبيت.\n\n"
                    "يمكنك رفع ملف <code>requirements.txt</code> يدوياً.",
                    chat_id, msg_id, reply_markup=back_kb()
                )
                return
            req_path = HOSTED_DIR / "requirements.txt"
            req_path.write_text(content, encoding="utf-8")
            generated = True
            source = "pyproject.toml" if _parse_pyproject_deps(HOSTED_DIR) else "الكود المصدري"
            bot.edit_message_text(
                f"✅ تم توليد requirements.txt من <b>{source}</b>:\n<code>{he(content[:300])}</code>\n\n"
                "⏳ جارٍ التثبيت…",
                chat_id, msg_id
            )
        else:
            bot.edit_message_text(
                f"⏳ جارٍ تثبيت المكتبات من:\n<code>{he(str(req_path.relative_to(HOSTED_DIR)))}</code>…",
                chat_id, msg_id
            )

        try:
            result = subprocess.run(
                [sys.executable, "-m", "pip", "install", "-r", str(req_path), "--quiet"],
                capture_output=True, text=True, timeout=300
            )
            out = (result.stdout + result.stderr).strip()[-1500:]
            if result.returncode == 0:
                note = "\n✅ (تم التوليد تلقائياً)" if generated else ""
                bot.edit_message_text(
                    f"✅ <b>تم تثبيت المكتبات بنجاح!{note}</b>\n\n"
                    f"<code>{he(out[:800]) if out else 'لا مخرجات'}</code>",
                    chat_id, msg_id, reply_markup=main_kb(True, is_running())
                )
            else:
                bot.edit_message_text(
                    f"⚠️ <b>انتهى التثبيت مع أخطاء:</b>\n\n<code>{he(out[:1000])}</code>",
                    chat_id, msg_id, reply_markup=main_kb(True, is_running())
                )
        except subprocess.TimeoutExpired:
            bot.edit_message_text(
                "❌ انتهت مهلة التثبيت (5 دقائق).", chat_id, msg_id, reply_markup=back_kb()
            )
        except Exception as e:
            bot.edit_message_text(f"❌ خطأ: {he(e)}", chat_id, msg_id, reply_markup=back_kb())

    t = threading.Thread(target=_run, daemon=True)
    t.start()

# ══════════════════════════════════════════════
# معالج Callbacks
# ══════════════════════════════════════════════
@bot.callback_query_handler(func=lambda c: True)
def handle_callback(call):
    if not check_admin(call.from_user.id):
        bot.answer_callback_query(call.id, "❌ غير مصرح", show_alert=True)
        return

    uid     = call.from_user.id
    chat_id = call.message.chat.id
    msg_id  = call.message.message_id
    data    = call.data

    # ── تحديث الحالة ──
    if data == "refresh" or data == "back_main":
        bot.answer_callback_query(call.id)
        proj = state.get("project")
        try:
            bot.edit_message_text(
                status_text(), chat_id, msg_id,
                reply_markup=main_kb(bool(proj), is_running())
            )
        except Exception:
            pass
        return

    # ── رفع ZIP ──
    if data in ("upload_zip", "replace_zip"):
        bot.answer_callback_query(call.id)
        action = data
        if action == "replace_zip" and is_running():
            stop_process()
        set_waiting(uid, action)
        lbl = "رفع" if action == "upload_zip" else "استبدال"
        try:
            bot.edit_message_text(
                f"📤 <b>{lbl} البوت</b>\n\n"
                "أرسل ملف <b>ZIP</b> يحتوي على مشروع Python.\n"
                "سيكتشف البوت نقطة الدخول تلقائياً.\n\n"
                "/cancel للإلغاء.",
                chat_id, msg_id, reply_markup=back_kb()
            )
        except Exception:
            pass
        return

    # ── تشغيل ──
    if data == "start":
        bot.answer_callback_query(call.id, "⏳ جارٍ التشغيل…")
        ok, msg_txt = start_process()
        try:
            bot.edit_message_text(
                f"{msg_txt}\n\n{status_text()}",
                chat_id, msg_id,
                reply_markup=main_kb(True, is_running())
            )
        except Exception:
            bot.send_message(chat_id, msg_txt)
        return

    # ── إيقاف ──
    if data == "stop":
        bot.answer_callback_query(call.id, "⏹ جارٍ الإيقاف…")
        ok, msg_txt = stop_process()
        try:
            bot.edit_message_text(
                f"{msg_txt}\n\n{status_text()}",
                chat_id, msg_id,
                reply_markup=main_kb(True, False)
            )
        except Exception:
            bot.send_message(chat_id, msg_txt)
        return

    # ── إعادة تشغيل ──
    if data == "restart":
        bot.answer_callback_query(call.id, "🔄 جارٍ إعادة التشغيل…")
        ok, msg_txt = restart_process()
        try:
            bot.edit_message_text(
                f"{msg_txt}\n\n{status_text()}",
                chat_id, msg_id,
                reply_markup=main_kb(True, is_running())
            )
        except Exception:
            bot.send_message(chat_id, msg_txt)
        return

    # ── تحديد ملف التشغيل ──
    if data == "select_entry":
        bot.answer_callback_query(call.id)
        if not state.get("project"):
            bot.answer_callback_query(call.id, "❌ لا يوجد مشروع", show_alert=True)
            return
        files = sorted(
            str(f.relative_to(HOSTED_DIR))
            for f in HOSTED_DIR.rglob("*")
            if f.is_file()
            and f.suffix.lower() in (".py", ".js", ".sh")
            and not f.name.startswith(".")
        )
        if not files:
            bot.answer_callback_query(call.id, "❌ لا توجد ملفات تشغيل متاحة", show_alert=True)
            return
        try:
            bot.edit_message_text(
                "📄 <b>حدد ملف التشغيل:</b>\n\n"
                "سيتم استخدام الملف الذي تختاره عند الضغط على زر «بدء».",
                chat_id,
                msg_id,
                reply_markup=entry_files_kb(files),
            )
        except Exception:
            pass
        return

    if data.startswith("entry_select|"):
        bot.answer_callback_query(call.id)
        filename = data[len("entry_select|"):]
        entry_path = (HOSTED_DIR / filename).resolve()
        hosted_root = HOSTED_DIR.resolve()
        if (
            hosted_root not in entry_path.parents
            or not entry_path.is_file()
            or entry_path.suffix.lower() not in (".py", ".js", ".sh")
        ):
            bot.answer_callback_query(call.id, "❌ ملف غير صالح", show_alert=True)
            return
        state["entry_point"] = str(entry_path.relative_to(hosted_root))
        save_state(state)
        try:
            bot.edit_message_text(
                f"✅ تم تحديد ملف التشغيل:\n<code>{he(state['entry_point'])}</code>\n\n"
                f"{status_text()}",
                chat_id,
                msg_id,
                reply_markup=main_kb(True, is_running()),
            )
        except Exception:
            pass
        return

    # ── تثبيت المكتبات ──
    if data == "install_libs":
        bot.answer_callback_query(call.id)
        if not state.get("project"):
            bot.answer_callback_query(call.id, "❌ لا يوجد مشروع", show_alert=True)
            return
        try:
            bot.edit_message_text("⏳ جارٍ التثبيت…", chat_id, msg_id)
        except Exception:
            pass
        install_libraries_async(chat_id, msg_id)
        return

    # ── السجلات ──
    if data in ("show_logs", "logs_100", "logs_200"):
        bot.answer_callback_query(call.id)
        n = {"show_logs": 50, "logs_100": 100, "logs_200": 200}.get(data, 50)
        log_text = read_log(n)
        if len(log_text) > 3800:
            log_text = "…(مقتطع)\n" + log_text[-3700:]
        try:
            bot.edit_message_text(
                f"📜 <b>آخر {n} سطر من السجل:</b>\n\n<code>{he(log_text)}</code>",
                chat_id, msg_id, reply_markup=logs_kb()
            )
        except Exception:
            bot.send_message(
                chat_id,
                f"📜 <b>السجل:</b>\n\n<code>{he(log_text[-3000:])}</code>",
                reply_markup=logs_kb()
            )
        return

    # ── مسح السجل ──
    if data == "clear_log":
        bot.answer_callback_query(call.id, "✅ تم مسح السجل")
        clear_log()
        try:
            bot.edit_message_text(
                "🗑 تم مسح السجل.\n\nالسجل فارغ الآن.",
                chat_id, msg_id, reply_markup=logs_kb()
            )
        except Exception:
            pass
        return

    # ── الموارد ──
    if data == "resources":
        bot.answer_callback_query(call.id, "⏳ جارٍ القياس…")
        res  = measure_resources()
        host = host_resources()
        pid  = get_pid()
        run  = is_running()

        def bar(pct, width=10) -> str:
            filled = round(pct / 100 * width)
            return "█" * filled + "░" * (width - filled)

        if run and pid:
            proc_section = (
                f"🤖 <b>البوت المُشغَّل (PID {pid}):</b>\n"
                f"  🖥 CPU: <b>{res['cpu']}%</b>  {bar(res['cpu'])}\n"
                f"  💾 RAM: <b>{res['ram_mb']} MB</b>\n"
                f"  🧵 Threads: <b>{res['threads']}</b>\n"
                f"  ⚙️ Processes: <b>{res['procs']}</b>\n\n"
            )
        else:
            proc_section = "🔴 البوت متوقف — لا توجد عملية للقياس.\n\n"

        host_section = ""
        if host:
            ram_pct = host.get("host_ram_pct", 0)
            host_section = (
                f"🖥 <b>الخادم المضيف:</b>\n"
                f"  🖥 CPU: <b>{host['host_cpu']}%</b>  {bar(host['host_cpu'])}\n"
                f"  💾 RAM: <b>{host['host_ram_mb']} MB</b> / {host['host_ram_total_mb']} MB"
                f"  ({ram_pct}%)  {bar(ram_pct)}"
            )

        try:
            bot.edit_message_text(
                f"📊 <b>استهلاك الموارد</b>\n\n{proc_section}{host_section}",
                chat_id, msg_id,
                reply_markup=types.InlineKeyboardMarkup().add(
                    types.InlineKeyboardButton("🔄 تحديث", callback_data="resources"),
                    types.InlineKeyboardButton("🔙 رجوع",  callback_data="back_main"),
                )
            )
        except Exception:
            pass
        return

    # ── إحصاءات المساحة ──
    if data in ("disk_stats", "clear_log_disk"):
        log_cleared = data == "clear_log_disk"
        if log_cleared:
            bot.answer_callback_query(call.id, "✅ تم مسح السجل")
            clear_log()
        else:
            bot.answer_callback_query(call.id, "⏳ جارٍ الحساب…")

        ds = disk_stats()

        lines = ["💽 <b>إحصاءات استخدام المساحة</b>\n"]
        lines.append(
            f"🤖 <b>بوت المدير:</b> <b>{fmt_size(ds['manager_size'])}</b>"
        )

        if state.get("project"):
            lines.append(
                f"📦 <b>المشروع المستضاف:</b> <b>{fmt_size(ds['hosted_size'])}</b>"
                f"  ({ds['hosted_files']} ملف)"
            )
            log_note = " ✅ (تم المسح للتو)" if log_cleared else ""
            lines.append(
                f"📜 <b>ملف السجل:</b> <b>{fmt_size(ds['log_size'])}</b>{log_note}"
            )
        else:
            lines.append("📦 <b>المشروع المستضاف:</b> لا يوجد مشروع")

        total = ds["manager_size"] + ds["hosted_size"] + ds["log_size"]
        lines.append(f"\n📊 <b>الإجمالي:</b> <b>{fmt_size(total)}</b>")

        kb_ds = types.InlineKeyboardMarkup(row_width=2)
        kb_ds.add(
            types.InlineKeyboardButton("🔄 تحديث",     callback_data="disk_stats"),
            types.InlineKeyboardButton("🗑 مسح السجل", callback_data="clear_log_disk"),
        )
        kb_ds.add(types.InlineKeyboardButton("🔙 رجوع", callback_data="back_main"))

        try:
            bot.edit_message_text(
                "\n".join(lines),
                chat_id, msg_id, reply_markup=kb_ds
            )
        except Exception:
            pass
        return

    # ── قائمة الملفات ──
    if data in ("list_files",) or data.startswith("files_page|"):
        bot.answer_callback_query(call.id)
        if not state.get("project"):
            bot.answer_callback_query(call.id, "❌ لا يوجد مشروع", show_alert=True)
            return
        page = 0
        if data.startswith("files_page|"):
            page = int(data.split("|")[1])

        files = sorted(
            str(f.relative_to(HOSTED_DIR))
            for f in HOSTED_DIR.rglob("*")
            if f.is_file() and not f.name.startswith(".")
        )
        try:
            bot.edit_message_text(
                f"📁 <b>ملفات المشروع</b> ({len(files)} ملف):",
                chat_id, msg_id,
                reply_markup=files_kb(files, page)
            )
        except Exception:
            pass
        return

    # ── إجراء على ملف ──
    if data.startswith("file_action|"):
        bot.answer_callback_query(call.id)
        filename = data[len("file_action|"):]
        size_bytes = 0
        fpath = HOSTED_DIR / filename
        if fpath.exists():
            size_bytes = fpath.stat().st_size
        try:
            bot.edit_message_text(
                f"📄 <b>الملف:</b> <code>{he(filename)}</code>\n"
                f"📦 الحجم: <b>{size_bytes:,} بايت</b>",
                chat_id, msg_id,
                reply_markup=file_action_kb(filename)
            )
        except Exception:
            pass
        return

    # ── تنزيل ملف ──
    if data.startswith("file_download|"):
        bot.answer_callback_query(call.id, "⏳ جارٍ الإرسال…")
        filename = data[len("file_download|"):]
        fpath = HOSTED_DIR / filename
        if not fpath.exists() or not fpath.is_file():
            bot.send_message(chat_id, "❌ الملف غير موجود.")
            return
        try:
            with open(fpath, "rb") as f:
                bot.send_document(chat_id, f, visible_file_name=fpath.name)
        except Exception as e:
            bot.send_message(chat_id, f"❌ فشل الإرسال: {he(e)}")
        return

    # ── حذف ملف ──
    if data.startswith("file_delete|"):
        bot.answer_callback_query(call.id)
        filename = data[len("file_delete|"):]
        try:
            bot.edit_message_text(
                f"⚠️ <b>تأكيد حذف الملف:</b>\n<code>{he(filename)}</code>",
                chat_id, msg_id,
                reply_markup=confirm_kb(
                    f"file_delete_confirm|{filename}", "list_files"
                )
            )
        except Exception:
            pass
        return

    if data.startswith("file_delete_confirm|"):
        filename = data[len("file_delete_confirm|"):]
        fpath = HOSTED_DIR / filename
        try:
            fpath.unlink(missing_ok=True)
            bot.answer_callback_query(call.id, f"✅ تم حذف {filename}")
        except Exception as e:
            bot.answer_callback_query(call.id, f"❌ {e}", show_alert=True)
            return
        files = sorted(
            str(f.relative_to(HOSTED_DIR))
            for f in HOSTED_DIR.rglob("*")
            if f.is_file() and not f.name.startswith(".")
        )
        try:
            bot.edit_message_text(
                f"🗑 تم حذف الملف.\n\n📁 <b>الملفات ({len(files)}):</b>",
                chat_id, msg_id,
                reply_markup=files_kb(files, 0)
            )
        except Exception:
            pass
        return

    # ── إضافة ملف ──
    if data == "add_file":
        bot.answer_callback_query(call.id)
        set_waiting(uid, "add_file")
        try:
            bot.edit_message_text(
                "📎 <b>إضافة ملف للمشروع</b>\n\nأرسل الملف الذي تريد إضافته.\n\n/cancel للإلغاء.",
                chat_id, msg_id, reply_markup=back_kb()
            )
        except Exception:
            pass
        return

    # ── حذف المشروع ──
    if data == "delete_project":
        bot.answer_callback_query(call.id)
        try:
            bot.edit_message_text(
                "⚠️ <b>تأكيد حذف المشروع</b>\n\nسيتم إيقاف البوت وحذف جميع الملفات.\n\n⛔ لا يمكن التراجع!",
                chat_id, msg_id,
                reply_markup=confirm_kb("delete_project_confirm", "back_main")
            )
        except Exception:
            pass
        return

    if data == "delete_project_confirm":
        bot.answer_callback_query(call.id, "🗑 جارٍ الحذف…")
        if is_running():
            stop_process()
        shutil.rmtree(HOSTED_DIR, ignore_errors=True)
        HOSTED_DIR.mkdir(parents=True, exist_ok=True)
        clear_log()
        state["project"]     = None
        state["entry_point"] = None
        save_state(state)
        try:
            bot.edit_message_text(
                "🗑 <b>تم حذف المشروع بنجاح.</b>\n\nاضغط <b>📤 رفع البوت</b> لرفع مشروع جديد.",
                chat_id, msg_id,
                reply_markup=main_kb(False, False)
            )
        except Exception:
            pass
        return

    # ── غير معروف ──
    bot.answer_callback_query(call.id)

# ══════════════════════════════════════════════
# أوامر إضافية (للمدير)
# ══════════════════════════════════════════════
@bot.message_handler(commands=["setentry"])
def cmd_setentry(msg):
    """تعيين نقطة الدخول يدوياً: /setentry main.py"""
    if not check_admin(msg.from_user.id):
        return
    parts = msg.text.split(maxsplit=1)
    if len(parts) < 2:
        files = sorted(
            str(f.relative_to(HOSTED_DIR))
            for f in HOSTED_DIR.rglob("*.py")
            if f.is_file()
        )
        if files:
            listing = "\n".join(f"• <code>{he(f)}</code>" for f in files[:20])
            bot.send_message(msg.chat.id,
                f"📄 <b>ملفات .py المتاحة:</b>\n{listing}\n\n"
                f"استخدم: <code>/setentry اسم_الملف.py</code>")
        else:
            bot.send_message(msg.chat.id, "ℹ️ لا توجد ملفات .py في المشروع.")
        return
    ep = parts[1].strip()
    ep_path = HOSTED_DIR / ep
    if not ep_path.exists():
        bot.send_message(msg.chat.id, f"❌ الملف غير موجود: <code>{he(ep)}</code>")
        return
    state["entry_point"] = ep
    save_state(state)
    bot.send_message(msg.chat.id, f"✅ تم تعيين نقطة الدخول: <code>{he(ep)}</code>",
                     reply_markup=main_kb(True, is_running()))

@bot.message_handler(commands=["addfile"])
def cmd_addfile(msg):
    """إضافة ملف للمشروع."""
    if not check_admin(msg.from_user.id):
        return
    if not state.get("project"):
        bot.send_message(msg.chat.id, "❌ لا يوجد مشروع مرفوع.")
        return
    set_waiting(msg.from_user.id, "add_file")
    bot.send_message(msg.chat.id, "📎 أرسل الملف الذي تريد إضافته.\n/cancel للإلغاء.")

@bot.message_handler(commands=["status"])
def cmd_status(msg):
    if not check_admin(msg.from_user.id):
        return
    bot.send_message(msg.chat.id, status_text(), reply_markup=main_kb(bool(state.get("project")), is_running()))

@bot.message_handler(commands=["logs"])
def cmd_logs(msg):
    if not check_admin(msg.from_user.id):
        return
    log_text = read_log(50)
    if len(log_text) > 3800:
        log_text = "…(مقتطع)\n" + log_text[-3700:]
    bot.send_message(msg.chat.id, f"📜 <b>السجل:</b>\n\n<code>{he(log_text)}</code>", reply_markup=logs_kb())

# ══════════════════════════════════════════════
# رسائل نصية عامة
# ══════════════════════════════════════════════
@bot.message_handler(content_types=["text"])
def handle_text(msg):
    if not check_admin(msg.from_user.id):
        return
    if get_waiting(msg.from_user.id):
        return
    bot.send_message(
        msg.chat.id,
        "💡 استخدم الأزرار أو /start لعرض القائمة.",
        reply_markup=main_kb(bool(state.get("project")), is_running())
    )

# ══════════════════════════════════════════════
# Watchdog: يراقب العملية ويُعيد تشغيلها
# ══════════════════════════════════════════════
_watchdog_active = False

def watchdog_loop():
    global _proc
    restart_count = 0
    while True:
        time.sleep(10)
        if not state.get("project") or not state.get("entry_point"):
            continue
        with _proc_lock:
            if _proc is None:
                continue
            if _proc.poll() is None:
                restart_count = 0
                continue
            exit_code = _proc.poll()
        log.warning("البوت توقف (exit=%s) — جارٍ إعادة التشغيل (#%d)…", exit_code, restart_count + 1)
        wait = min(30, 5 * max(1, restart_count))
        time.sleep(wait)
        ok, msg_txt = start_process()
        restart_count += 1
        log.info("إعادة التشغيل: %s", msg_txt)

# ══════════════════════════════════════════════
# نقطة الدخول الرئيسية
# ══════════════════════════════════════════════
def main():
    log.info("═══════════════════════════════════════")
    log.info("  بوت استضافة Python — ADMIN_ID=%s", ADMIN_ID)
    log.info("═══════════════════════════════════════")

    try:
        bot.set_my_commands([
            types.BotCommand("start", "رسالة البدء"),
        ])
    except Exception as e:
        log.warning("تعذر تسجيل أوامر تيليجرام: %s", type(e).__name__)

    # تشغيل الـ watchdog
    t = threading.Thread(target=watchdog_loop, daemon=True, name="watchdog")
    t.start()

    # إعادة تشغيل المشروع إن كان يعمل قبل
    if state.get("project") and state.get("entry_point"):
        log.info("مشروع محفوظ وجد: %s — محاولة إعادة التشغيل…", state.get("project"))
        ok, msg_txt = start_process()
        log.info("بدء تلقائي: %s", msg_txt)

    # تشغيل البوت
    log.info("جارٍ بدء Polling…")
    restart_count = 0
    while True:
        try:
            bot.remove_webhook()
            bot.infinity_polling(
                timeout=60,
                long_polling_timeout=60,
                skip_pending=True,
                logger_level=logging.WARNING,
            )
        except telebot.apihelper.ApiTelegramException as e:
            if getattr(e, "error_code", 0) == 409:
                log.error("خطأ 409: نسخة أخرى تعمل. انتظار 30ث…")
                time.sleep(30)
            else:
                restart_count += 1
                wait = min(30, 5 * restart_count)
                log.warning("API error (#%d): %s — إعادة المحاولة خلال %dث", restart_count, e, wait)
                time.sleep(wait)
        except Exception as e:
            restart_count += 1
            wait = min(30, 5 * restart_count)
            log.warning("خطأ polling (#%d): %s — إعادة المحاولة خلال %dث", restart_count, type(e).__name__, wait)
            time.sleep(wait)
        else:
            restart_count = 0


if __name__ == "__main__":
    main()
