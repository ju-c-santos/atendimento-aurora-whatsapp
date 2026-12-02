"""Entrada ASGI do painel e do webhook oficial do WhatsApp Business."""

import hashlib
import hmac
import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Annotated

import psycopg
from dotenv import load_dotenv
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from starlette.concurrency import run_in_threadpool

from atendimento import auth, providers, store, worker

load_dotenv()
app = FastAPI(title="Aurora Atendimento", docs_url=None, redoc_url=None, openapi_url=None)
WEB = Path(__file__).parent / "web"
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4096)]
ProfileValue = Annotated[str, StringConstraints(strip_whitespace=True, max_length=4000)]


class Login(BaseModel):
    usuario: str = Field(min_length=1, max_length=128)
    senha: str = Field(min_length=1, max_length=1024)


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nome: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
    descricao: ProfileValue
    servicos: ProfileValue
    precos: ProfileValue
    horarios: ProfileValue
    endereco: ProfileValue
    politicas: ProfileValue
    faq: ProfileValue
    tom: ProfileValue


class ProfileEdit(BaseModel):
    profile: Profile


class Preview(ProfileEdit):
    text: Text


class Message(BaseModel):
    text: Text


class Bot(BaseModel):
    enabled: bool = Field(strict=True)


def demo():
    value = os.getenv("DEMO_MODE", "true").strip().lower()
    if value not in {"true", "false"}:
        raise HTTPException(503, "Confira a configuração do modo de demonstração.")
    return value == "true"


@lru_cache(maxsize=1)
def initialize():
    demo_mode = demo()
    store.migrate()
    if demo_mode:
        store.seed_demo()


def current(request: Request):
    if not request.cookies.get(auth.COOKIE):
        raise HTTPException(401, "Entre para acessar o painel.")
    initialize()
    user = auth.session(request)
    if not user:
        raise HTTPException(401, "Sua sessão terminou. Entre novamente.")
    return user


User = Annotated[str, Depends(current)]


@app.middleware("http")
async def security(request: Request, call_next):
    if (request.url.path.startswith("/api/") and request.method not in {"GET", "HEAD"}
            and request.headers.get("X-Requested-With") != "painel"):
        response = JSONResponse({"detail": "Solicitação de painel inválida."}, 403)
    else:
        response = await call_next(request)
    response.headers["Cache-Control"] = "private, no-store, max-age=0"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
        "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
    return response


@app.exception_handler(RequestValidationError)
async def bad_input(request, exc):
    return JSONResponse({"detail": "Confira os campos informados e o tamanho do texto."}, 422)


@app.exception_handler(store.StoreError)
async def domain_error(request, exc):
    return JSONResponse({"detail": str(exc)}, 409)


@app.exception_handler(providers.ProviderError)
async def provider_error(request, exc):
    return JSONResponse({"detail": str(exc)}, 503)


@app.exception_handler(psycopg.Error)
async def database_error(request, exc):
    return JSONResponse({"detail": "Banco indisponível. Tente novamente em instantes."}, 503)


@app.get("/")
def home(request: Request):
    try:
        current(request)
    except HTTPException as error:
        if error.status_code == 401:
            return RedirectResponse("/login", status_code=303)
        raise
    return FileResponse(WEB / "painel.html")


@app.get("/login")
def login_page():
    return FileResponse(WEB / "login.html")


@app.get("/assets/{file}")
def asset(file: str):
    if file not in {"app.js", "style.css"}:
        raise HTTPException(404, "Arquivo não encontrado.")
    return FileResponse(WEB / file)


@app.post("/api/login")
def login(request: Request, data: Login):
    initialize()
    token = auth.login(request, data.usuario, data.senha)
    response = JSONResponse({"ok": True})
    response.set_cookie(auth.COOKIE, token, httponly=True, samesite="strict", max_age=auth.TTL,
                        secure=os.getenv("VERCEL") == "1" or request.url.scheme == "https")
    return response


@app.post("/api/logout")
def logout(request: Request, user: User):
    auth.session(request, revoke=True)
    response = JSONResponse({"ok": True})
    response.delete_cookie(auth.COOKIE)
    return response


@app.get("/api/settings")
def settings(user: User):
    return {**store.settings(), "demo": demo(), "user": user}


@app.put("/api/profile")
def save_profile(data: ProfileEdit, user: User):
    store.save_profile(data.profile.model_dump())
    return {"ok": True}


@app.post("/api/preview")
def preview(data: Preview, user: User):
    answer, handoff = providers.answer(data.profile.model_dump(), [], data.text)
    return {"text": answer or "Encaminhar ao atendimento humano.", "handoff": handoff}


@app.put("/api/bot")
def set_bot(data: Bot, user: User):
    store.set_bot(data.enabled)
    return {"ok": True}


@app.get("/api/contacts")
def contacts(user: User, q: str = Query(default="", max_length=128)):
    return store.contacts(q)


@app.get("/api/contacts/{contact_id}")
def conversation(contact_id: int, user: User):
    return store.conversation(contact_id)


@app.post("/api/contacts/{contact_id}/assume")
def assume(contact_id: int, user: User):
    store.assume(contact_id, user)
    return {"ok": True}


@app.post("/api/contacts/{contact_id}/resume")
def resume(contact_id: int, user: User):
    store.resume(contact_id)
    return {"ok": True}


@app.post("/api/contacts/{contact_id}/messages")
def manual(contact_id: int, data: Message, user: User):
    store.manual(contact_id, data.text, user)
    return {"ok": True}


@app.get("/webhook")
def verify(request: Request):
    params = request.query_params
    expected = os.getenv("META_VERIFY_TOKEN", "")
    received = params.get("hub.verify_token", "")
    if (demo() or not expected or params.get("hub.mode") != "subscribe"
            or not hmac.compare_digest(received.encode(), expected.encode())):
        raise HTTPException(403, "Verificação recusada.")
    return PlainTextResponse(params.get("hub.challenge", ""))


@app.post("/webhook")
async def webhook(request: Request, background: BackgroundTasks):
    if demo():
        raise HTTPException(403, "Webhook desativado na demonstração.")
    secret = os.getenv("META_APP_SECRET", "")
    number = os.getenv("META_PHONE_NUMBER_ID", "")
    if not secret or not number:
        raise HTTPException(503, "Configure a integração com a Meta.")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 4 * 1024 * 1024:
            raise HTTPException(413, "Notificação muito grande.")
        raw.extend(chunk)
    signature = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature.encode(), request.headers.get("X-Hub-Signature-256", "").encode()):
        raise HTTPException(403, "Assinatura inválida.")
    try:
        event = json.loads(raw)
        if event["object"] != "whatsapp_business_account":
            return {"ok": True}
        changes = [c["value"] for e in event["entry"] for c in e["changes"]
                   if c.get("field") == "messages" and c["value"].get("metadata", {}).get("phone_number_id") == number]
    except (KeyError, TypeError, ValueError, AttributeError):
        raise HTTPException(400, "Notificação inválida.") from None
    if changes:
        await run_in_threadpool(initialize)
        for value in changes:
            await run_in_threadpool(store.ingest, value)
        if any(value.get("messages") for value in changes):
            if os.getenv("VERCEL") == "1":
                try:
                    await worker.wake()
                except Exception:
                    raise HTTPException(503, "Fila indisponível. A notificação pode ser repetida.") from None
            else:
                background.add_task(worker.drain)
    return {"ok": True}


@app.get("/interno/manutencao")
def maintenance(request: Request):
    key = os.getenv("CRON_SECRET", "")
    if not key or not hmac.compare_digest(
        request.headers.get("Authorization", "").encode(), ("Bearer " + key).encode()
    ):
        raise HTTPException(403, "Acesso restrito.")
    initialize()
    counts = store.cleanup()
    if demo():
        store.seed_demo()
    worker.drain()
    return {"ok": True, "exclusao": counts}
