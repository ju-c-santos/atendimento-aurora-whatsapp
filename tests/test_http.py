"""Fluxos pela API pública, com PostgreSQL isolado e transportes simulados."""

import hashlib
import hmac
import json
import os
import secrets
import time
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg import sql

from atendimento import providers, store
from main import app, initialize


@pytest.fixture
def api(monkeypatch):
    url = os.environ["TEST_DATABASE_URL"]
    schema = "teste_http_" + uuid4().hex
    monkeypatch.setattr(store, "_schema", lambda: schema)
    senha = secrets.token_urlsafe()
    for name, value in {
        "DATABASE_URL": url, "DEMO_MODE": "false", "ADMIN_USER": "operadora",
        "ADMIN_PASSWORD": senha, "SESSION_SECRET": secrets.token_hex(32),
        "META_PHONE_NUMBER_ID": "numero-sintetico", "META_APP_SECRET": secrets.token_hex(32),
        "META_VERIFY_TOKEN": secrets.token_hex(20), "CRON_SECRET": secrets.token_hex(20),
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("VERCEL", raising=False)
    initialize.cache_clear()
    try:
        with TestClient(app, headers={"X-Requested-With": "painel"}) as client:
            yield client, senha
    finally:
        initialize.cache_clear()
        with psycopg.connect(url) as cn:
            cn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))


def notification(phone_id="numero-sintetico"):
    value = {"metadata": {"phone_number_id": phone_id},
             "contacts": [{"wa_id": "id-teste", "profile": {"name": "Cliente fictício"}}],
             "messages": [{"id": "wamid.sintetico", "from": "id-teste", "type": "text",
                           "text": {"body": "Quanto custa a oficina?"},
                           "timestamp": str(int(time.time()))}]}
    return json.dumps({"object": "whatsapp_business_account", "entry": [
        {"changes": [{"field": "messages", "value": value}]}]}, ensure_ascii=False).encode()


def signed(raw):
    digest = hmac.new(os.environ["META_APP_SECRET"].encode(), raw, hashlib.sha256).hexdigest()
    return {"X-Hub-Signature-256": "sha256=" + digest}


def test_login_conversa_ficha_e_manual(api, monkeypatch):
    client, senha = api
    assert client.get("/", follow_redirects=False).headers["location"] == "/login"
    assert client.get("/api/contacts").status_code == 401
    assert client.post("/api/login", json={"usuario": "operadora", "senha": senha}).status_code == 200
    assert client.get("/").status_code == 200
    profile = client.get("/api/settings").json()["profile"]
    profile.update(nome="Estúdio de teste", precos="A oficina custa R$ 80.")
    assert client.put("/api/profile", json={"profile": profile}).is_success
    monkeypatch.setattr(providers, "answer", lambda p, h, t: (p["precos"], False))
    sent = []
    def send(phone, text):
        sent.append((phone, text))
        return "saida-ficticia-" + str(len(sent))
    monkeypatch.setattr(providers, "send_text", send)
    raw = notification()
    for _ in range(2):
        assert client.post("/webhook", content=raw, headers=signed(raw)).status_code == 200
    contact, = client.get("/api/contacts", params={"q": "fictício"}).json()
    url = f"/api/contacts/{contact['id']}"
    assert [m["text"] for m in client.get(url).json()["messages"]] == [
        "Quanto custa a oficina?", "A oficina custa R$ 80."]
    assert client.post(url + "/assume").is_success
    assert client.post(url + "/messages", json={"text": "Posso agendar."}).is_success
    assert client.get(url).json()["contact"]["owner"] == "operadora"
    assert [text for _, text in sent] == ["A oficina custa R$ 80.", "Posso agendar."]
    assert client.post("/api/logout").is_success
    assert client.get("/api/settings").status_code == 401


def test_assinatura_desafio_e_destino(api):
    client, _ = api
    verify = {"hub.mode": "subscribe", "hub.verify_token": os.environ["META_VERIFY_TOKEN"],
              "hub.challenge": "001234"}
    assert client.get("/webhook", params=verify).text == "001234"
    verify["hub.verify_token"] = "incorreto"
    assert client.get("/webhook", params=verify).status_code == 403
    raw = notification()
    assert client.post("/webhook", content=raw + b" ", headers=signed(raw)).status_code == 403
    raw = notification("outro-numero")
    assert client.post("/webhook", content=raw, headers=signed(raw)).status_code == 200
    initialize()
    assert store.contacts() == []


def test_previas_privadas_e_csrf(api):
    client, senha = api
    login = {"usuario": "operadora", "senha": senha}
    assert client.post("/api/login", json=login, headers={"X-Requested-With": ""}).status_code == 403
    assert client.get("/interno/manutencao").status_code == 403
    assert client.get("/assets/painel.html").status_code == 404
    assert client.post("/api/login", json=login).is_success
    assert client.put("/api/bot", json={"enabled": False}, headers={"X-Requested-With": ""}).status_code == 403
