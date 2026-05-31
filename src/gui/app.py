"""Dashboard điều khiển bot — setup login + start/stop."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import webbrowser
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from src.accounts import chatgpt_cdp_url, load_accounts
from src.anti_spam import AntiSpamConfig, AntiSpamGuard, BotState
from src.gui.log_bus import LogBus
from src.login_service import (
    LoginStatus,
    check_sessions,
    clear_setup,
    idle_login_hint,
    open_login_pages,
    verify_and_complete_setup,
)
from src.reset_data import reset_bot_data
from src.multi_browser import cdp_alive
from src.setup_state import is_setup_complete, load_setup, setup_path

TEMPLATES = Path(__file__).parent / "templates"
LOG_FILE = ROOT / "data" / "gui_session.jsonl"
STOP_FILE = ROOT / "data" / "bot.stop"
WORKER = ROOT / "src" / "bot_worker.py"
BOT_STATUS_FILE = ROOT / "data" / "bot_status.json"

app = FastAPI(title="TikTok Comment Bot", version="2.0")
log_bus = LogBus(persist_path=LOG_FILE)
log_bus.load_persisted(300)

_bot_proc: subprocess.Popen[str] | None = None
_reader_thread: threading.Thread | None = None
_status: dict[str, Any] = {"phase": "idle", "message": ""}
_status_lock = threading.Lock()
_check_lock = threading.Lock()
_login_cache: LoginStatus | None = None
_login_cache_lock = threading.Lock()


class StartRequest(BaseModel):
    ignore_active_hours: bool = False


def _update_status(**kwargs) -> None:
    with _status_lock:
        _status.update(kwargs)


def _is_running() -> bool:
    return _bot_proc is not None and _bot_proc.poll() is None


def _get_login_status(cfg: dict) -> LoginStatus:
    """Dùng cache — không connect Chrome mỗi 4 giây."""
    with _login_cache_lock:
        cached = _login_cache
    if cached is not None:
        acc = load_accounts(cfg, ROOT)
        if acc:
            cached.chrome_online = cdp_alive(acc[0].cdp_url)
        cached.setup_complete = is_setup_complete(setup_path(ROOT))
        return cached
    return idle_login_hint(cfg, ROOT)


def _set_login_cache(status: LoginStatus) -> None:
    global _login_cache
    with _login_cache_lock:
        _login_cache = status


def _read_bot_status() -> dict[str, Any]:
    if not _is_running() or not BOT_STATUS_FILE.exists():
        return {}
    try:
        return json.loads(BOT_STATUS_FILE.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
def _load_config() -> dict:
    with open(ROOT / "config.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _drain_bot_output(proc: subprocess.Popen[str]) -> None:
    global _bot_proc, _reader_thread
    try:
        assert proc.stdout
        for line in proc.stdout:
            text = line.rstrip()
            if text:
                log_bus.append(text)
    except Exception as exc:
        log_bus.append(f"⚠️ Đọc log bot lỗi: {exc}")
    finally:
        code = proc.wait()
        _bot_proc = None
        _reader_thread = None
        if code not in (0, None, -15):
            log_bus.append(f"⚠️ Bot thoát (code {code})")
        else:
            log_bus.append("👋 Bot đã dừng")
        _update_status(phase="idle")
        BOT_STATUS_FILE.unlink(missing_ok=True)


def _start_bot_process(ignore_active_hours: bool) -> None:
    global _bot_proc, _reader_thread
    STOP_FILE.unlink(missing_ok=True)
    env = os.environ.copy()
    env["BOT_IGNORE_HOURS"] = "1" if ignore_active_hours else "0"
    _bot_proc = subprocess.Popen(
        [sys.executable, str(WORKER)],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    _reader_thread = threading.Thread(target=_drain_bot_output, args=(_bot_proc,), daemon=True)
    _reader_thread.start()


def _load_state_snapshot() -> dict[str, Any]:
    cfg = _load_config()
    anti_cfg = AntiSpamConfig(**cfg["anti_spam"])
    accounts_cfg = load_accounts(cfg, ROOT)

    replies_today = 0
    recent_log: list[dict] = []
    per_account: list[dict] = []

    for acc in accounts_cfg:
        state_path = ROOT / acc.state_file
        inbox_path = ROOT / acc.inbox_queue
        state = BotState.load(state_path, inbox_path)
        guard = AntiSpamGuard(anti_cfg, state)
        n = len(state.comments_today)
        replies_today += n
        recent_log.extend(state.comments_log[-10:])
        per_account.append({
            "id": acc.id,
            "name": acc.name,
            "port": acc.cdp_port,
            "replies_today": n,
            "limit": guard._effective_daily_limit(),
            "chrome_ok": cdp_alive(acc.cdp_url),
        })

    recent_log.sort(key=lambda x: x.get("time", ""), reverse=True)
    login = _get_login_status(cfg)

    return {
        "replies_today": replies_today,
        "daily_limit": anti_cfg.max_comments_per_day * max(len(accounts_cfg), 1),
        "per_account_limit": anti_cfg.max_comments_per_day,
        "active_hours": f"{cfg['anti_spam']['active_hours_start']}h–{cfg['anti_spam']['active_hours_end']}h",
        "recent_log": recent_log[:30],
        "total_replies_all_time": sum(
            len(BotState.load(ROOT / a.state_file, ROOT / a.inbox_queue).comments_log) for a in accounts_cfg
        ),
        "accounts": per_account,
        "product": cfg.get("product", {}).get("site", ""),
        "setup_complete": is_setup_complete(setup_path(ROOT)),
        "setup_at": load_setup(setup_path(ROOT)).get("completed_at", ""),
        "login": login.to_dict(),
        "can_start": login.ready and is_setup_complete(setup_path(ROOT)) and not _is_running(),
    }


@app.get("/", response_class=HTMLResponse)
def index() -> HTMLResponse:
    return HTMLResponse((TEMPLATES / "index.html").read_text(encoding="utf-8"))


@app.get("/api/status")
def api_status() -> dict[str, Any]:
    snap = _load_state_snapshot()
    with _status_lock:
        merged = {**snap, **_status, "running": _is_running()}
    bot_live = _read_bot_status()
    if bot_live:
        merged.update({k: v for k, v in bot_live.items() if k != "ts"})
    merged["chrome_ok"] = snap["login"].get("chrome_online", False)
    merged["can_start"] = snap["login"].get("ready") and snap["setup_complete"] and not merged["running"]
    merged["now"] = datetime.now().strftime("%H:%M:%S")
    return merged


@app.get("/api/login/status")
def api_login_status() -> dict[str, Any]:
    cfg = _load_config()
    return check_sessions(cfg, ROOT).to_dict()


@app.post("/api/login/open")
def api_login_open() -> dict[str, Any]:
    cfg = _load_config()
    result = open_login_pages(cfg, ROOT)
    if result.get("ok"):
        log_bus.append("📑 Đã mở trang đăng nhập TikTok + ChatGPT")
    return result


@app.post("/api/login/check")
def api_login_check() -> dict[str, Any]:
    if not _check_lock.acquire(blocking=False):
        raise HTTPException(409, "Đang kiểm tra — chờ vài giây")
    try:
        cfg = _load_config()
        log_bus.append("🔍 Đang kiểm tra đăng nhập...")
        status = verify_and_complete_setup(cfg, ROOT)
        _set_login_cache(status)
        log_bus.append(status.message)
        return status.to_dict()
    finally:
        _check_lock.release()


@app.post("/api/login/reset")
def api_login_reset() -> dict[str, bool]:
    global _login_cache
    clear_setup(ROOT)
    with _login_cache_lock:
        _login_cache = None
    log_bus.append("🔄 Đã reset setup — login lại rồi bấm Kiểm tra")
    return {"ok": True}


@app.get("/api/logs")
def api_logs(limit: int = 200) -> dict[str, Any]:
    return {"logs": log_bus.snapshot(limit)}


@app.get("/api/logs/stream")
def api_logs_stream():
    def generate():
        ev = log_bus.subscribe()
        try:
            for item in log_bus.snapshot(50):
                yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
            while True:
                ev.wait(timeout=15)
                ev.clear()
                for item in log_bus.snapshot(5):
                    yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
                if not _is_running():
                    break
        finally:
            log_bus.unsubscribe(ev)

    return StreamingResponse(generate(), media_type="text/event-stream")


@app.post("/api/start")
def api_start(body: StartRequest) -> dict[str, Any]:
    if _is_running():
        raise HTTPException(409, "Bot đang chạy")

    cfg = _load_config()
    login = check_sessions(cfg, ROOT)
    _set_login_cache(login)
    if not is_setup_complete(setup_path(ROOT)):
        raise HTTPException(
            400,
            "Chưa setup — mở Chrome, đăng nhập TikTok + ChatGPT, bấm Kiểm tra đăng nhập",
        )
    if not login.ready:
        raise HTTPException(400, login.message or "Chưa đăng nhập — bấm Kiểm tra đăng nhập sau khi login")

    log_bus.append("▶️ Bắt đầu bot...")
    _update_status(phase="running", message="Bot đang chạy")
    STOP_FILE.unlink(missing_ok=True)
    env = os.environ.copy()
    env["BOT_IGNORE_HOURS"] = "1" if body.ignore_active_hours else "0"
    global _bot_proc, _reader_thread
    _bot_proc = subprocess.Popen(
        [sys.executable, str(WORKER)],
        cwd=str(ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    _reader_thread = threading.Thread(target=_drain_bot_output, args=(_bot_proc,), daemon=True)
    _reader_thread.start()
    return {"ok": True}


@app.post("/api/stop")
def api_stop() -> dict[str, Any]:
    if not _is_running():
        return {"ok": True, "message": "Bot không chạy"}
    log_bus.append("⏹ Đang dừng bot...")
    STOP_FILE.touch()
    if _bot_proc:
        try:
            _bot_proc.wait(timeout=25)
        except subprocess.TimeoutExpired:
            _bot_proc.kill()
    STOP_FILE.unlink(missing_ok=True)
    _update_status(phase="idle")
    return {"ok": True}


@app.get("/api/activity")
def api_activity(limit: int = 50) -> dict[str, Any]:
    snap = _load_state_snapshot()
    items = []
    for row in snap.get("recent_log", []):
        items.append({
            "time": row.get("time", "")[:19].replace("T", " "),
            "title": f"Reply @{row.get('username', '?')}",
            "detail": row.get("their_comment", ""),
            "result": row.get("our_reply", ""),
            "keyword": row.get("keyword", ""),
            "video_id": row.get("video_id", ""),
        })
    return {"items": items[:limit], "total": snap.get("total_replies_all_time", 0)}


@app.post("/api/reset-data")
def api_reset_data() -> dict[str, Any]:
    if _is_running():
        raise HTTPException(409, "Dừng bot trước khi xóa data")
    global _login_cache
    result = reset_bot_data(ROOT)
    log_bus.clear()
    LOG_FILE.unlink(missing_ok=True)
    with _login_cache_lock:
        _login_cache = None
    log_bus.append("🗑 Đã xóa log + data (giữ Chrome login) — bấm Kiểm tra đăng nhập rồi chạy lại")
    return {"ok": True, **result}


@app.post("/api/logs/clear")
def api_clear_logs() -> dict[str, bool]:
    log_bus.clear()
    LOG_FILE.unlink(missing_ok=True)
    return {"ok": True}


def main() -> None:
    import uvicorn

    cfg = _load_config()
    gui = cfg.get("gui", {})
    host = gui.get("host", "127.0.0.1")
    port = int(gui.get("port", 8787))
    url = f"http://{host}:{port}"
    print(f"🖥️  Dashboard: {url}")
    print("   1. bash scripts/start_chrome.sh")
    print("   2. Login TikTok + ChatGPT → bấm Kiểm tra đăng nhập trên web")
    print("   3. Bấm ▶ Bắt đầu bot")
    if gui.get("open_browser", True):
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
