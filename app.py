# main.py
import os
import json
import secrets
import string
from typing import Optional, Dict, Generator

from fastapi import FastAPI, Request, Form, HTTPException, status, Header
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware
from jinja2 import Environment, FileSystemLoader, select_autoescape

import httpx
from aiogram import Bot, Dispatcher, types
from sqlalchemy import create_engine, Column, Integer, String, Boolean, Text, select as sql_select
from sqlalchemy.orm import sessionmaker, declarative_base
from passlib.context import CryptContext

# ----------------------------
# Files & default config (no ENV)
# ----------------------------
DB_FILE = "webhookhub.db"
CONFIG_FILE = "config.json"
TEMPLATES_DIR = "templates"
STATIC_DIR = "static"

os.makedirs(TEMPLATES_DIR, exist_ok=True)
os.makedirs(STATIC_DIR, exist_ok=True)

def load_or_create_config():
    if os.path.exists(CONFIG_FILE):
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    cfg = {
        "session_secret": secrets.token_urlsafe(32),
        "base_url": "https://webhook.pyfot.uz",
        "ui_enabled": True  # if False -> UI returns maintenance page
    }
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    return cfg

config = load_or_create_config()

# ----------------------------
# FastAPI app
# ----------------------------
app = FastAPI(title="Webhook Hub - Multi Bot (Professional)")
app.add_middleware(SessionMiddleware, secret_key=config["session_secret"], session_cookie="webhookhub_sess")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

# ----------------------------
# Templates (create defaults)
# ----------------------------
env = Environment(loader=FileSystemLoader(TEMPLATES_DIR), autoescape=select_autoescape(["html","xml"]))

# minimal templates: login, manage, maintenance
if not os.path.exists(os.path.join(TEMPLATES_DIR, "login.html")):
    with open(os.path.join(TEMPLATES_DIR, "login.html"), "w", encoding="utf-8") as f:
        f.write("""<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<script src="https://cdn.tailwindcss.com"></script><title>Login</title></head>
<body class="bg-gray-50 min-h-screen flex items-center justify-center">
  <div class="bg-white p-6 rounded shadow w-full max-w-md">
    <h1 class="text-xl font-bold mb-4">Webhook Hub — Login</h1>
    {% if err %}<div class="mb-3 text-sm text-red-600">{{ err }}</div>{% endif %}
    <form method="post" action="/login" class="space-y-4">
      <label class="block text-sm">Username
        <input name="username" required class="mt-1 w-full border p-2 rounded" />
      </label>
      <label class="block text-sm">Password
        <input name="password" type="password" required class="mt-1 w-full border p-2 rounded" />
      </label>
      <button class="w-full py-2 rounded bg-black text-white">Login</button>
    </form>
    <p class="text-xs text-gray-500 mt-3">Admin account built-in: <strong>pyfot / parolsiz@007</strong></p>
  </div>
</body></html>""")

if not os.path.exists(os.path.join(TEMPLATES_DIR, "manage.html")):
    with open(os.path.join(TEMPLATES_DIR, "manage.html"), "w", encoding="utf-8") as f:
        f.write("""<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<script src="https://cdn.tailwindcss.com"></script><title>Manage</title></head>
<body class="bg-gray-50 text-gray-900">
  <div class="max-w-7xl mx-auto p-6">
    <div class="flex justify-between items-center mb-6">
      <div>
        <h1 class="text-2xl font-bold">Webhook Hub</h1>
        <div class="text-sm text-gray-500">Base URL: <span class="font-mono">{{ base_url }}</span></div>
      </div>
      <div class="flex gap-2">
        <form method="post" action="/logout"><button class="px-3 py-1 border rounded">Logout</button></form>
        <form method="post" action="/manage/toggle_ui"><button class="px-3 py-1 border rounded">{{ 'Disable UI' if ui_enabled else 'Enable UI' }}</button></form>
      </div>
    </div>

    <div class="grid md:grid-cols-3 gap-4 mb-6">
      <div class="md:col-span-1 bg-white p-4 rounded shadow">
        <h2 class="font-semibold mb-2">Add Bot</h2>
        <form method="post" action="/manage/add" class="space-y-3">
          <label class="block text-sm">Name<input name="name" class="mt-1 w-full border p-2 rounded" required/></label>
          <label class="block text-sm">Token<input name="token" class="mt-1 w-full border p-2 rounded" required/></label>
          <label class="block text-sm">Bot Key (url segment)<input name="bot_key" class="mt-1 w-full border p-2 rounded" required/></label>
          <label class="flex items-center gap-2"><input type="checkbox" name="use_secret"/> Use secret_token (recommended)</label>
          <button class="w-full py-2 bg-black text-white rounded">Add</button>
        </form>
        <hr class="my-3"/>
        <h3 class="font-semibold">Settings</h3>
        <form method="post" action="/manage/settings" class="space-y-2 mt-2">
          <label class="block text-sm">Base URL<input name="base_url" value="{{ base_url }}" class="mt-1 w-full border p-2 rounded"/></label>
          <button class="py-1 px-3 rounded border">Save</button>
        </form>
        <hr class="my-3"/>
        <h3 class="font-semibold">API Keys</h3>
        <form method="post" action="/manage/api_key_create" class="space-y-2 mt-2">
          <label class="block text-sm">Label<input name="label" class="mt-1 w-full border p-2 rounded"/></label>
          <button class="py-1 px-3 rounded border">Create API Key</button>
        </form>
      </div>

      <div class="md:col-span-2 bg-white p-4 rounded shadow">
        <h2 class="font-semibold mb-2">Bots</h2>
        {% if flash %}<div class="mb-3 text-sm text-green-700 bg-green-50 p-2 rounded">{{ flash }}</div>{% endif %}
        <div class="overflow-x-auto">
          <table class="min-w-full text-sm">
            <thead><tr class="border-b"><th>#</th><th>Name</th><th>Key</th><th>URL</th><th>Secret</th><th>Actions</th></tr></thead>
            <tbody>
              {% for b in bots %}
                <tr class="border-b">
                  <td class="py-2">{{ b.id }}</td>
                  <td class="py-2">{{ b.name }}</td>
                  <td class="py-2 font-mono">{{ b.bot_key }}</td>
                  <td class="py-2"><code class="bg-gray-100 rounded px-2 py-1">{{ base_url }}/webhook/{{ b.bot_key }}</code></td>
                  <td class="py-2 font-mono">{{ b.secret_token if b.secret_token else '-' }}</td>
                  <td class="py-2">
                    <div class="flex gap-2 flex-wrap">
                      <form method="post" action="/manage/{{ b.id }}/set"><button class="px-2 py-1 bg-emerald-600 text-white rounded">setWebhook</button></form>
                      <form method="post" action="/manage/{{ b.id }}/del"><button class="px-2 py-1 bg-rose-600 text-white rounded">deleteWebhook</button></form>
                      <form method="post" action="/manage/{{ b.id }}/info"><button class="px-2 py-1 border rounded">getInfo</button></form>
                      <form method="post" action="/manage/{{ b.id }}/regen"><button class="px-2 py-1 border rounded">regen secret</button></form>
                      <form method="post" action="/manage/{{ b.id }}/remove" onsubmit="return confirm('Delete?')"><button class="px-2 py-1 border rounded">remove</button></form>
                    </div>
                  </td>
                </tr>
              {% else %}
                <tr><td colspan="6" class="py-4">No bots</td></tr>
              {% endfor %}
            </tbody>
          </table>
        </div>

        <hr class="my-4"/>
        <h3 class="font-semibold">API Keys</h3>
        <div class="space-y-2">
          {% for k in keys %}
            <div class="flex items-center justify-between border p-2 rounded">
              <div>
                <div class="font-mono">{{ k.key_mask }}</div>
                <div class="text-xs text-gray-500">{{ k.label }}</div>
              </div>
              <div class="flex gap-2">
                <form method="post" action="/manage/api_key_revoke/{{ k.id }}" onsubmit="return confirm('Revoke key?')"><button class="px-2 py-1 border rounded">Revoke</button></form>
              </div>
            </div>
          {% else %}
            <div class="text-sm text-gray-500">No API keys</div>
          {% endfor %}
        </div>

      </div>
    </div>

    <div class="bg-white p-4 rounded shadow text-sm">
      <h3 class="font-semibold mb-2">How to use (quick)</h3>
      <ol class="list-decimal list-inside space-y-1">
        <li>Login: <strong>pyfot / parolsiz@007</strong></li>
        <li>Add bot: name, token, bot_key</li>
        <li>Click <strong>setWebhook</strong> — Telegram will send updates to <code>{{ base_url }}/webhook/&lt;bot_key&gt;</code></li>
        <li>If secret_token is set, incoming requests must include header <code>X-Telegram-Bot-Api-Secret-Token</code></li>
        <li>Use API keys to automate operations: send header <code>X-API-Key: &lt;key&gt;</code> to the API endpoints.</li>
      </ol>
      <p class="text-xs text-gray-500 mt-2">Important: Use HTTPS in production.</p>
    </div>
  </div>
</body></html>""")

if not os.path.exists(os.path.join(TEMPLATES_DIR, "maintenance.html")):
    with open(os.path.join(TEMPLATES_DIR, "maintenance.html"), "w", encoding="utf-8") as f:
        f.write("""<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<script src="https://cdn.tailwindcss.com"></script><title>Maintenance</title></head>
<body class="bg-gray-50 min-h-screen flex items-center justify-center">
  <div class="bg-white p-6 rounded shadow w-full max-w-md text-center">
    <h1 class="text-xl font-bold mb-2">Maintenance</h1>
    <p class="text-sm text-gray-600">The admin UI is temporarily disabled by the system administrator.</p>
  </div>
</body></html>""")

# ----------------------------
# DB (SQLite)
# ----------------------------
Base = declarative_base()
engine = create_engine(f"sqlite:///{DB_FILE}", connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)

class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    username = Column(String(150), unique=True, nullable=False)
    password_hash = Column(String(300), nullable=False)

class BotModel(Base):
    __tablename__ = "bots"
    id = Column(Integer, primary_key=True)
    name = Column(String(200), nullable=False)
    token = Column(Text, nullable=False)
    bot_key = Column(String(200), unique=True, nullable=False)
    active = Column(Boolean, default=True)
    secret_token = Column(String(200), nullable=True)

class ApiKey(Base):
    __tablename__ = "api_keys"
    id = Column(Integer, primary_key=True)
    label = Column(String(200), nullable=True)
    key_hash = Column(String(300), nullable=False)
    key_plain = Column(String(200), nullable=True)  # only shown once after creation
    revoked = Column(Boolean, default=False)

Base.metadata.create_all(engine)

# ----------------------------
# Password hashing
# ----------------------------
pwdctx = CryptContext(schemes=["bcrypt"], deprecated="auto")
def hash_password(p: str) -> str:
    return pwdctx.hash(p)
def verify_password(p: str, h: str) -> bool:
    return pwdctx.verify(p, h)

# ----------------------------
# Ensure default admin (pyfot / parolsiz@007)
# ----------------------------
def ensure_default_admin():
    db = SessionLocal()
    exists = db.execute(sql_select(User).where(User.username == "pyfot")).scalar_one_or_none()
    if not exists:
        db.add(User(username="pyfot", password_hash=hash_password("parolsiz@007")))
        db.commit()
    db.close()

ensure_default_admin()

# ----------------------------
# Dispatcher cache
# ----------------------------
dispatchers: Dict[str, Dispatcher] = {}
async def ensure_dispatcher(bot_key: str, token: str) -> Dispatcher:
    if bot_key in dispatchers:
        return dispatchers[bot_key]
    bot = Bot(token=token)
    dp = Dispatcher(bot)
    @dp.message_handler(commands=["start"])
    async def start_h(msg: types.Message):
        await msg.answer("Assalomu! Siz webhook hub orqali ulandingiz ✅")
    dispatchers[bot_key] = dp
    return dp

# ----------------------------
# Helpers
# ----------------------------
def get_db() -> Generator:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def is_logged_in(request: Request) -> bool:
    return bool(request.session.get("user") == "admin")

def require_login_redirect(request: Request):
    if not is_logged_in(request):
        raise HTTPException(status_code=303, headers={"Location": "/login"})

def gen_secret_token(n=40):
    alphabet = string.ascii_letters + string.digits + "-_"
    return "".join(secrets.choice(alphabet) for _ in range(n))

def gen_api_key_plain(n=48):
    return secrets.token_urlsafe(36)

def mask_key(s: str) -> str:
    if not s:
        return ""
    return s[:6] + "..." + s[-6:]

# ----------------------------
# Telegram HTTP helpers
# ----------------------------
async def tg_post(url: str, data: dict):
    async with httpx.AsyncClient(timeout=20) as client:
        r = await client.post(url, data=data)
        try:
            return r.json()
        except Exception:
            return {"ok": False, "status_code": r.status_code, "text": r.text}
async def tg_get(url: str):
    async with httpx.AsyncClient(timeout=20) as client:
        r = await client.get(url)
        try:
            return r.json()
        except Exception:
            return {"ok": False, "status_code": r.status_code, "text": r.text}

# ----------------------------
# ROUTES: Auth / Setup
# ----------------------------
@app.get("/login", response_class=HTMLResponse)
def login_get(request: Request):
    if not config.get("ui_enabled", True):
        tpl = env.get_template("maintenance.html")
        return HTMLResponse(tpl.render())
    if is_logged_in(request):
        return RedirectResponse("/manage")
    tpl = env.get_template("login.html")
    return HTMLResponse(tpl.render(err=None))

@app.post("/login")
def login_post(request: Request, username: str = Form(...), password: str = Form(...)):
    db = SessionLocal()
    user = db.execute(sql_select(User).where(User.username == username)).scalar_one_or_none()
    db.close()
    if not user or not verify_password(password, user.password_hash):
        tpl = env.get_template("login.html")
        return HTMLResponse(tpl.render(err="Invalid credentials"))
    request.session["user"] = "admin"
    return RedirectResponse("/manage", status_code=303)

@app.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login")

# ----------------------------
# MANAGE UI
# ----------------------------
@app.get("/manage", response_class=HTMLResponse)
def manage_page(request: Request):
    if not config.get("ui_enabled", True):
        tpl = env.get_template("maintenance.html")
        return HTMLResponse(tpl.render())
    require_login_redirect(request)
    db = SessionLocal()
    bots = db.execute(sql_select(BotModel).order_by(BotModel.id.desc())).scalars().all()
    keys = db.execute(sql_select(ApiKey).where(ApiKey.revoked == False)).scalars().all()
    # prepare key masks for UI
    keys_ui = []
    for k in keys:
        keys_ui.append({"id": k.id, "label": k.label, "key_mask": mask_key(k.key_plain if k.key_plain else "hidden")})
    db.close()
    tpl = env.get_template("manage.html")
    return HTMLResponse(tpl.render(bots=bots, base_url=config.get("base_url",""), flash=None, keys=keys_ui, ui_enabled=config.get("ui_enabled", True)))

@app.post("/manage/add")
def manage_add(request: Request, name: str = Form(...), token: str = Form(...), bot_key: str = Form(...), use_secret: Optional[str] = Form(None)):
    require_login_redirect(request)
    if "/" in bot_key or " " in bot_key:
        return HTMLResponse("Invalid bot_key", status_code=400)
    db = SessionLocal()
    exists = db.execute(sql_select(BotModel).where(BotModel.bot_key == bot_key)).scalar_one_or_none()
    if exists:
        db.close()
        return HTMLResponse("bot_key exists", status_code=400)
    secret = gen_secret_token() if use_secret else None
    m = BotModel(name=name.strip(), token=token.strip(), bot_key=bot_key.strip(), active=True, secret_token=secret)
    db.add(m)
    db.commit()
    db.close()
    return RedirectResponse("/manage", status_code=303)

@app.post("/manage/settings")
def manage_settings(request: Request, base_url: str = Form(...)):
    require_login_redirect(request)
    config["base_url"] = base_url.strip().rstrip("/")
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)
    return RedirectResponse("/manage", status_code=303)

@app.post("/manage/toggle_ui")
def manage_toggle_ui(request: Request):
    require_login_redirect(request)
    config["ui_enabled"] = not config.get("ui_enabled", True)
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)
    return RedirectResponse("/manage", status_code=303)

@app.post("/manage/api_key_create")
def manage_api_key_create(request: Request, label: str = Form(None)):
    require_login_redirect(request)
    db = SessionLocal()
    key_plain = gen_api_key_plain()
    key_hash = hash_password(key_plain)
    k = ApiKey(label=(label or ""), key_hash=key_hash, key_plain=key_plain, revoked=False)
    db.add(k)
    db.commit()
    db.close()
    # Show plain key once: flash via manage page not implemented complexly; simple redirect to manage (key stored with key_plain visible)
    return RedirectResponse("/manage", status_code=303)

@app.post("/manage/api_key_revoke/{key_id}")
def manage_api_key_revoke(request: Request, key_id: int):
    require_login_redirect(request)
    db = SessionLocal()
    k = db.get(ApiKey, key_id)
    if not k:
        db.close()
        return HTMLResponse("Not found", status_code=404)
    k.revoked = True
    db.add(k)
    db.commit()
    db.close()
    return RedirectResponse("/manage", status_code=303)

@app.post("/manage/{bot_id}/regen")
def manage_regen(request: Request, bot_id: int):
    require_login_redirect(request)
    db = SessionLocal()
    m = db.get(BotModel, bot_id)
    if not m:
        db.close()
        return HTMLResponse("Not found", status_code=404)
    m.secret_token = gen_secret_token()
    db.add(m)
    db.commit()
    db.close()
    return RedirectResponse("/manage", status_code=303)

@app.post("/manage/{bot_id}/remove")
def manage_remove(request: Request, bot_id: int):
    require_login_redirect(request)
    db = SessionLocal()
    m = db.get(BotModel, bot_id)
    if not m:
        db.close()
        return HTMLResponse("Not found", status_code=404)
    db.delete(m)
    db.commit()
    db.close()
    dispatchers.pop(m.bot_key, None)
    return RedirectResponse("/manage", status_code=303)

@app.post("/manage/{bot_id}/set")
async def manage_set(request: Request, bot_id: int):
    require_login_redirect(request)
    db = SessionLocal()
    m = db.get(BotModel, bot_id)
    if not m:
        db.close()
        return HTMLResponse("Not found", status_code=404)
    webhook_url = f"{config.get('base_url','').rstrip('/')}/webhook/{m.bot_key}"
    api = f"https://api.telegram.org/bot{m.token}/setWebhook"
    data = {"url": webhook_url, "drop_pending_updates": "true"}
    if m.secret_token:
        data["secret_token"] = m.secret_token
    res = await tg_post(api, data)
    await ensure_dispatcher(m.bot_key, m.token)
    db.close()
    db2 = SessionLocal()
    bots = db2.execute(sql_select(BotModel).order_by(BotModel.id.desc())).scalars().all()
    db2.close()
    tpl = env.get_template("manage.html")
    # show raw result in flash
    return HTMLResponse(tpl.render(bots=bots, base_url=config.get("base_url",""), flash=f"setWebhook -> {res}", keys=[] , ui_enabled=config.get("ui_enabled", True)))

@app.post("/manage/{bot_id}/del")
async def manage_del(request: Request, bot_id: int):
    require_login_redirect(request)
    db = SessionLocal()
    m = db.get(BotModel, bot_id)
    if not m:
        db.close()
        return HTMLResponse("Not found", status_code=404)
    api = f"https://api.telegram.org/bot{m.token}/deleteWebhook"
    res = await tg_get(api)
    db.close()
    db2 = SessionLocal()
    bots = db2.execute(sql_select(BotModel).order_by(BotModel.id.desc())).scalars().all()
    db2.close()
    tpl = env.get_template("manage.html")
    return HTMLResponse(tpl.render(bots=bots, base_url=config.get("base_url",""), flash=f"deleteWebhook -> {res}", keys=[], ui_enabled=config.get("ui_enabled", True)))

@app.post("/manage/{bot_id}/info")
async def manage_info(request: Request, bot_id: int):
    require_login_redirect(request)
    db = SessionLocal()
    m = db.get(BotModel, bot_id)
    if not m:
        db.close()
        return HTMLResponse("Not found", status_code=404)
    api = f"https://api.telegram.org/bot{m.token}/getWebhookInfo"
    res = await tg_get(api)
    db.close()
    db2 = SessionLocal()
    bots = db2.execute(sql_select(BotModel).order_by(BotModel.id.desc())).scalars().all()
    db2.close()
    tpl = env.get_template("manage.html")
    return HTMLResponse(tpl.render(bots=bots, base_url=config.get("base_url",""), flash=f"getWebhookInfo -> {res}", keys=[], ui_enabled=config.get("ui_enabled", True)))

# ----------------------------
# Webhook endpoint (Telegram)
# ----------------------------
@app.post("/webhook/{bot_key}")
async def webhook(bot_key: str, request: Request):
    db = SessionLocal()
    m = db.execute(sql_select(BotModel).where(BotModel.bot_key == bot_key)).scalar_one_or_none()
    db.close()
    if not m or not m.active:
        raise HTTPException(status_code=404, detail="Unknown bot")
    # check secret if set
    if m.secret_token:
        header = request.headers.get("X-Telegram-Bot-Api-Secret-Token")
        if not header or not secrets.compare_digest(header, m.secret_token):
            raise HTTPException(status_code=403, detail="Invalid secret token")
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON")
    dp = await ensure_dispatcher(m.bot_key, m.token)
    try:
        update = types.Update(**payload)
    except Exception:
        return JSONResponse({"ok": True})
    await dp.process_update(update)
    return JSONResponse({"ok": True})

# ----------------------------
# API endpoints (for automation) — require X-API-Key header
# ----------------------------
def check_api_key_header(api_key: Optional[str]):
    if not api_key:
        raise HTTPException(status_code=401, detail="Missing API key")
    db = SessionLocal()
    keys = db.execute(sql_select(ApiKey).where(ApiKey.revoked == False)).scalars().all()
    db.close()
    for k in keys:
        if k.key_plain and secrets.compare_digest(k.key_plain, api_key):
            return True
        # fallback to hash verify
        try:
            if verify_password(api_key, k.key_hash):
                return True
        except Exception:
            pass
    raise HTTPException(status_code=403, detail="Invalid API key")

@app.get("/api/bots")
def api_list_bots(x_api_key: Optional[str] = Header(None, alias="X-API-Key")):
    check_api_key_header(x_api_key)
    db = SessionLocal()
    bots = db.execute(sql_select(BotModel)).scalars().all()
    db.close()
    out = [{"id": b.id, "name": b.name, "bot_key": b.bot_key, "secret_token": bool(b.secret_token)} for b in bots]
    return JSONResponse(out)

@app.post("/api/bots/{bot_id}/setwebhook")
async def api_set_webhook(bot_id: int, x_api_key: Optional[str] = Header(None, alias="X-API-Key")):
    check_api_key_header(x_api_key)
    db = SessionLocal()
    m = db.get(BotModel, bot_id)
    if not m:
        db.close()
        raise HTTPException(status_code=404, detail="Not found")
    webhook_url = f"{config.get('base_url','').rstrip('/')}/webhook/{m.bot_key}"
    api = f"https://api.telegram.org/bot{m.token}/setWebhook"
    data = {"url": webhook_url, "drop_pending_updates": "true"}
    if m.secret_token:
        data["secret_token"] = m.secret_token
    res = await tg_post(api, data)
    db.close()
    return JSONResponse(res)

# ----------------------------
# Health / root
# ----------------------------
@app.get("/", response_class=HTMLResponse)
def root(request: Request):
    if not config.get("ui_enabled", True):
        tpl = env.get_template("maintenance.html")
        return HTMLResponse(tpl.render())
    return RedirectResponse("/login")

@app.get("/health")
def health():
    return JSONResponse({"status": "ok"})
