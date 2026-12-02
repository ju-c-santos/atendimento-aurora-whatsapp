"""Testes de integração em um schema descartável de um PostgreSQL real."""

import os
from datetime import datetime, timedelta, timezone
from threading import Event, Thread
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql

from atendimento import providers, store


def now():
    return datetime.now(timezone.utc)


@pytest.fixture
def db(monkeypatch):
    url = os.environ["TEST_DATABASE_URL"]
    schema = "teste_atendimento_" + uuid4().hex
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("DEMO_MODE", "false")
    monkeypatch.setattr(store, "_schema", lambda: schema)
    try:
        store.migrate()
        yield
    finally:
        with psycopg.connect(url) as conn:
            conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))


def receive(msg_id="primeira", text="Quanto custa?", phone="teste-a", at=None, kind="text"):
    value = {
        "contacts": [{"wa_id": phone, "profile": {"name": "Contato fictício"}}],
        "messages": [{
            "from": phone, "id": msg_id, "timestamp": str(int((at or now()).timestamp())),
            "type": kind, "text": {"body": text},
        }],
    }
    store.ingest(value)


def test_recebimento_empresa_assumir_e_manual(db, monkeypatch):
    profile = {**store.settings()["profile"], "nome": "Loja de teste", "precos": "R$ 28"}
    store.save_profile(profile)
    sent = []
    monkeypatch.setattr(providers, "answer", lambda company, history, text: (company["precos"], False))
    def send(phone, text):
        sent.append(text)
        return "saida-" + str(len(sent))
    monkeypatch.setattr(providers, "send_text", send)
    receive()
    receive()
    item, = store.contacts("teste-a")
    assert item["unread"] == 1
    assert item["preview"] == "Quanto custa?"
    assert store.process_one()
    assert not store.process_one()
    assert sent == ["R$ 28"]
    cid = item["id"]
    assert [m["role"] for m in store.conversation(cid)["messages"]] == ["cliente", "bot"]
    assert store.contacts()[0]["unread"] == 0
    store.assume(cid, "Operadora")
    receive("segunda")
    assert not store.process_one()
    store.set_bot(False)
    store.manual(cid, "Posso ajudar.", "Operadora")
    convo = store.conversation(cid)
    assert sent == ["R$ 28", "Posso ajudar."]
    assert convo["contact"]["owner"] == "Operadora"
    assert convo["messages"][-1]["role"] == "atendente"


@pytest.mark.parametrize("per_contact", [False, True])
def test_pausa_durante_geracao_e_reativacao(db, monkeypatch, per_contact):
    started, release = Event(), Event()
    sent = []
    def answer(*args):
        started.set()
        assert release.wait(15)
        return ("Resposta", False)
    monkeypatch.setattr(providers, "answer", answer)
    monkeypatch.setattr(providers, "send_text", lambda *args: sent.append(args) or "saida")
    receive()
    cid = store.contacts()[0]["id"]
    result = []
    worker = Thread(target=lambda: result.append(store.process_one()))
    worker.start()
    try:
        assert started.wait(15)
        if per_contact:
            store.assume(cid, "Operador")
        else:
            store.set_bot(False)
        receive("durante-a-pausa")
        if per_contact:
            store.resume(cid)
        else:
            store.set_bot(True)
    finally:
        release.set()
        worker.join(15)
    assert result == [True]
    assert not store.process_one()
    assert not sent
    # Avança a fronteira em relação à resolução de um segundo do relógio da Meta.
    with store._db() as conn:
        conn.execute("UPDATE settings SET enabled_since=enabled_since-interval '1 second'")
        conn.execute("UPDATE contacts SET bot_since=bot_since-interval '1 second'")
    receive("nova")
    assert store.process_one()
    assert len(sent) == 1


def test_janela_encerrada(db, monkeypatch):
    receive(at=now() - timedelta(hours=24, seconds=2))
    cid = store.contacts()[0]["id"]
    assert not store.conversation(cid)["contact"]["window_open"]
    with pytest.raises(store.StoreError, match="Aguardando nova mensagem do cliente"):
        store.manual(cid, "Olá", "Operador")
    assert not store.process_one()


def test_evento_atrasado_apos_reativar_fica_so_no_painel(db):
    store.set_bot(False)
    store.set_bot(True)
    receive("antiga", at=now() - timedelta(minutes=2))
    assert not store.process_one()
    assert store.contacts()[0]["unread"] == 1


def test_segundo_ambiguo_da_reativacao_nao_dispara(db):
    store.set_bot(False)
    store.set_bot(True)
    with store._db() as conn:
        limite = conn.execute("SELECT enabled_since FROM settings").fetchone()["enabled_since"]
    receive("mesmo-segundo", at=limite.replace(microsecond=0))
    assert not store.process_one()


def test_pedido_de_pessoa_interrompe_as_respostas(db):
    receive(text="Quero falar com uma pessoa")
    assert store.process_one()
    receipt = store.conversation(store.contacts()[0]["id"])
    assert receipt["contact"]["owner"] == "humano"
    assert len(receipt["messages"]) == 1
    receive("depois")
    assert not store.process_one()


def test_reserva_apos_queda_nao_vai_para_meta(db, monkeypatch):
    receive()
    job = store._take()
    snap = store._snapshot(job)
    assert store._reserve(job, snap[0], "Resposta preparada", "") is not None
    with store._db() as conn:
        conn.execute("UPDATE jobs SET lease_until=clock_timestamp()-interval '1 second'")
    monkeypatch.setattr(providers, "send_text", lambda *args: pytest.fail("reenvio após interrupção"))
    assert store.process_one()
    cid = store.contacts()[0]["id"]
    data = store.conversation(cid)
    assert data["contact"]["owner"] == "humano"
    assert data["messages"][-1]["status"] == "Sem confirmação"
    assert not store.process_one()


def test_janela_expira_durante_geracao(db, monkeypatch):
    receive()
    def answer(*args):
        with store._db() as conn:
            conn.execute("UPDATE contacts SET last_inbound=clock_timestamp()-interval '24 hours'")
        return "Atrasada", False
    monkeypatch.setattr(providers, "answer", answer)
    monkeypatch.setattr(providers, "send_text", lambda *args: pytest.fail("envio após expiração"))
    assert store.process_one()
    assert not store.process_one()
    assert len(store.conversation(store.contacts()[0]["id"])["messages"]) == 1


def test_expiracao_individual_painel_contexto_e_exclusao(db, monkeypatch):
    receive("antiga", text="texto expirado", at=now() - timedelta(days=54))
    with store._db() as conn:
        conn.execute("UPDATE messages SET at = at - interval '2 days' WHERE meta_id = 'antiga'")
    receive("nova", text="texto recente")
    receive("outro", text="texto privado de B", phone="teste-b")
    captured = []
    def answer(profile, history, text):
        captured.append((history, text))
        return ("Recebido", False)
    monkeypatch.setattr(providers, "answer", answer)
    monkeypatch.setattr(providers, "send_text", lambda *args: uuid4().hex)
    cid = store.contacts("teste-a")[0]["id"]
    assert [m["text"] for m in store.conversation(cid)["messages"]] == ["texto recente"]
    assert store.process_one()
    assert captured == [([], "texto recente")]
    store.cleanup()
    with store._db() as conn:
        assert not conn.execute("SELECT id FROM messages WHERE meta_id='antiga'").fetchone()
        assert conn.execute("SELECT id FROM messages WHERE meta_id='nova'").fetchone()


def test_midia_e_falha_provedor_encaminham(db, monkeypatch):
    receive(kind="audio")
    first = store.conversation(store.contacts()[0]["id"])
    assert first["contact"]["owner"] == "humano"
    assert first["messages"][0]["kind"] == "audio"
    assert not store.process_one()
    def fail(*args):
        raise providers.ProviderError("Cota de IA esgotada.")
    monkeypatch.setattr(providers, "answer", fail)
    receive("outra", phone="teste-b")
    assert store.process_one()
    cid = store.contacts("teste-b")[0]["id"]
    assert "Cota" in store.conversation(cid)["contact"]["reason"]
    assert not store.process_one()


def test_status_adiantado_repetido_e_fora_de_ordem(db, monkeypatch):
    def status(value):
        store.ingest({"statuses": [{"id": "saida", "timestamp": str(int(now().timestamp())), "status": value}]})
    status("read")
    status("read")
    receive()
    monkeypatch.setattr(providers, "answer", lambda *args: ("Sim.", False))
    monkeypatch.setattr(providers, "send_text", lambda *args: "saida")
    assert store.process_one()
    status("sent")
    status("delivered")
    cid = store.contacts()[0]["id"]
    assert store.conversation(cid)["messages"][-1]["status"] == "Lida"


def test_falha_incerta_da_meta_nao_reenvia(db, monkeypatch):
    attempts = []
    def send(*args):
        attempts.append(args)
        raise providers.ProviderError("Envio sem confirmação.")
    monkeypatch.setattr(providers, "send_text", send)
    monkeypatch.setattr(providers, "answer", lambda *args: ("Oi", False))
    receive()
    assert store.process_one()
    receive()
    assert not store.process_one()
    convo = store.conversation(store.contacts()[0]["id"])
    assert len(attempts) == 1
    assert convo["contact"]["owner"] == "humano"
    assert "confirmação" in convo["contact"]["reason"]


def test_demonstracao_idempotente_e_isolada(db, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "true")
    store.seed_demo()
    before = store.contacts()
    assert len(before) >= 4
    store.seed_demo()
    assert before == store.contacts()
    cid = next(c["id"] for c in before if store.conversation(c["id"])["contact"]["window_open"])
    monkeypatch.setattr(providers, "send_text", lambda *args: pytest.fail("envio externo em demo"))
    store.manual(cid, "Teste", "Operadora")
    assert store.conversation(cid)["messages"][-1]["text"] == "Teste"
