"""Caixa de entrada, fila transacional e barreiras de envio no PostgreSQL."""

import os
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from . import providers


class StoreError(Exception):
    """Mensagem operacional adequada para exibição no painel."""


WINDOW_CLOSED = "Aguardando nova mensagem do cliente"
KINDS = {
    "audio": "Áudio", "image": "Imagem", "video": "Vídeo", "document": "Documento",
    "sticker": "Figurinha", "location": "Localização", "contacts": "Cartão de contato",
    "interactive": "Mensagem interativa", "reaction": "Reação", "button": "Botão",
    "order": "Pedido", "system": "Aviso de sistema",
}
RECEIPT_RANK = {"sent": 1, "failed": 2, "delivered": 3, "read": 4}
PROFILE_FIELDS = {"nome", "descricao", "servicos", "precos", "horarios", "endereco", "politicas", "faq", "tom"}
DEMO_PROFILE = {
    "nome": "Estúdio Aurora",
    "descricao": "Estúdio fictício de cerâmica artesanal.",
    "servicos": "Oficinas de cerâmica, peças sob encomenda e retirada no estúdio.",
    "precos": "Oficina de iniciação por R$ 120 por pessoa, com materiais inclusos.",
    "horarios": "Segunda a sexta, das 9h às 18h. Sábado, das 9h às 13h.",
    "endereco": "Rua das Nuvens, s/n, Vila das Cores (endereço fictício).",
    "politicas": "Remarcação de oficina até 48 horas antes do encontro.",
    "faq": "Preciso levar material? Todos os materiais da oficina estão inclusos.",
    "tom": "acolhedor, claro e objetivo",
}


def _demo():
    return os.getenv("DEMO_MODE", "true").strip().lower() != "false"


def _schema():
    return "atendimento_demo" if _demo() else "atendimento_real"


@contextmanager
def _db():
    url = os.getenv("DATABASE_URL")
    if not url:
        raise StoreError("Configure a conexão PostgreSQL em DATABASE_URL.")
    with psycopg.connect(url, row_factory=dict_row, connect_timeout=8, prepare_threshold=None) as conn:
        conn.execute(sql.SQL("SET LOCAL search_path TO {}, pg_catalog").format(sql.Identifier(_schema())))
        conn.execute("SET LOCAL TIME ZONE 'UTC'")
        yield conn


def migrate():
    folder = Path(__file__).resolve().parents[1] / "migrations"
    with _db() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", ("migracao:" + _schema(),))
        conn.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(_schema())))
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version text PRIMARY KEY)")
        for path in sorted(folder.glob("*.sql")):
            if not conn.execute("SELECT 1 FROM schema_migrations WHERE version=%s", (path.name,)).fetchone():
                conn.execute(path.read_text(encoding="utf-8"))
                conn.execute("INSERT INTO schema_migrations VALUES (%s)", (path.name,))


def settings():
    with _db() as conn:
        return conn.execute("SELECT profile, bot_enabled FROM settings WHERE id=1").fetchone()


def save_profile(profile):
    if not isinstance(profile, dict) or set(profile) != PROFILE_FIELDS:
        raise StoreError("Confira os campos da ficha da empresa.")
    if any(not isinstance(v, str) or len(v) > 4000 for v in profile.values()):
        raise StoreError("Use até 4.000 caracteres em cada campo da ficha.")
    if not profile["nome"].strip():
        raise StoreError("Preencha o nome da empresa.")
    with _db() as conn:
        conn.execute("UPDATE settings SET profile=%s WHERE id=1", (Jsonb(profile),))


def set_bot(enabled):
    with _db() as conn:
        conn.execute("""UPDATE settings SET bot_enabled=%s, generation=generation+1
                        ,enabled_since=CASE WHEN %s THEN clock_timestamp()
                                           ELSE enabled_since END
                        WHERE id=1 AND bot_enabled<>%s""", (enabled, enabled, enabled))


def _contact(conn, cid, lock=False):
    query = """SELECT *, COALESCE(last_inbound + interval '24 hours' > clock_timestamp(), false)
                       AS window_open FROM contacts WHERE id=%s"""
    item = conn.execute(query + (" FOR UPDATE" if lock else ""), (cid,)).fetchone()
    if not item:
        raise StoreError("Contato não encontrado.")
    return item


def contacts(q=""):
    with _db() as conn:
        # A busca é literal, inclusive quando o nome contém % ou _.
        return conn.execute("""
            SELECT c.id, c.name, c.phone, c.owner, c.reason, m.text AS preview, m.at AS last_at,
                   (SELECT count(*) FROM active_messages n
                    WHERE n.contact_id=c.id AND NOT n.seen) AS unread
            FROM contacts c CROSS JOIN LATERAL (
                SELECT text, at FROM active_messages WHERE contact_id=c.id
                ORDER BY at DESC, id DESC LIMIT 1
            ) m
            WHERE position(lower(%s) in lower(c.name))>0 OR position(lower(%s) in lower(c.phone))>0
            ORDER BY m.at DESC, c.id
        """, (q, q)).fetchall()


def conversation(cid):
    with _db() as conn:
        item = _contact(conn, cid, lock=True)
        messages = conn.execute("""
            SELECT m.id, m.role, m.kind, m.text, m.at, m.agent,
                   CASE r.rank WHEN 1 THEN 'Enviada' WHEN 2 THEN 'Falha na entrega'
                       WHEN 3 THEN 'Entregue' WHEN 4 THEN 'Lida' ELSE m.status END AS status
            FROM active_messages m LEFT JOIN receipts r ON r.meta_id=m.meta_id
            WHERE m.contact_id=%s ORDER BY m.at, m.id
        """, (cid,)).fetchall()
        conn.execute("UPDATE active_messages SET seen=true WHERE contact_id=%s AND NOT seen", (cid,))
        return {"contact": item, "messages": messages}


def _owner(conn, cid, owner, reason=""):
    conn.execute("UPDATE contacts SET owner=%s, reason=%s, generation=generation+1 WHERE id=%s",
                 (owner, reason, cid))


def assume(cid, username):
    with _db() as conn:
        _contact(conn, cid, lock=True)
        _owner(conn, cid, username)


def resume(cid):
    with _db() as conn:
        _contact(conn, cid, lock=True)
        _owner(conn, cid, "bot")
        conn.execute("UPDATE contacts SET bot_since=clock_timestamp() WHERE id=%s", (cid,))


def _handoff(conn, item, reason):
    # Preserva o nome de quem já assumiu a conversa.
    owner = "humano" if item["owner"] == "bot" else item["owner"]
    _owner(conn, item["id"], owner, reason)


def _timestamp(raw):
    try:
        return datetime.fromtimestamp(int(raw), timezone.utc)
    except (ValueError, OverflowError, OSError, TypeError):
        return None


def _accept_time(at, now):
    return at is not None and now - timedelta(days=55) < at <= now


def _receive(conn, cfg, names, message, now):
    phone, mid = message.get("from") or message.get("from_user_id"), message.get("id")
    at = _timestamp(message.get("timestamp"))
    if not phone or not mid or not _accept_time(at, now):
        return
    name = names.get(phone) or phone
    conn.execute("INSERT INTO contacts(phone,name) VALUES (%s,%s) ON CONFLICT(phone) DO NOTHING",
                 (phone, name))
    item = conn.execute("SELECT * FROM contacts WHERE phone=%s FOR UPDATE", (phone,)).fetchone()
    kind = str(message.get("type") or "unknown")
    label = KINDS.get(kind, "Formato sem suporte")
    body = message.get("text", {}).get("body", "") if kind == "text" else f"[{label}]"
    row = conn.execute("""
        INSERT INTO messages(contact_id,meta_id,role,kind,text,at,seen,status)
        VALUES (%s,%s,'cliente',%s,%s,%s,false,'Recebida')
        ON CONFLICT(meta_id) DO NOTHING RETURNING id
    """, (item["id"], mid, kind, body, at)).fetchone()
    if not row:
        return
    conn.execute("""UPDATE contacts SET name=COALESCE(%s,name), last_inbound=greatest(last_inbound,%s)
                    WHERE id=%s""", (names.get(phone), at, item["id"]))
    if kind != "text":
        _handoff(conn, item, f"{label}. Este formato precisa de atendimento humano.")
    elif (cfg["bot_enabled"] and item["owner"] == "bot" and at + timedelta(hours=24) > now
          and (cfg["enabled_since"] is None or at >= cfg["enabled_since"])
          and (item["bot_since"] is None or at >= item["bot_since"])):
        conn.execute("""INSERT INTO jobs(inbound_id,contact_id,global_generation,contact_generation)
                        VALUES (%s,%s,%s,%s)""", (row["id"], item["id"], cfg["generation"], item["generation"]))


def _receipt(conn, receipt, now):
    rank = RECEIPT_RANK.get(receipt.get("status"))
    at = _timestamp(receipt.get("timestamp"))
    mid = receipt.get("id")
    if not rank or not mid or not _accept_time(at, now):
        return
    conn.execute("""
        INSERT INTO receipts(meta_id,rank,at) VALUES (%s,%s,%s)
        ON CONFLICT(meta_id) DO UPDATE SET rank=EXCLUDED.rank, at=least(receipts.at,EXCLUDED.at)
        WHERE EXCLUDED.rank > receipts.rank
    """, (mid, rank, at))


def ingest(value):
    """Registra um value da Cloud API. O HTTP só confirma após o commit."""
    names = {}
    for profile in value.get("contacts", []):
        for reference in (profile.get("wa_id"), profile.get("user_id")):
            if reference:
                names[reference] = (profile.get("profile") or {}).get("name")
    with _db() as conn:
        cfg = conn.execute("SELECT * FROM settings WHERE id=1 FOR SHARE").fetchone()
        now = conn.execute("SELECT clock_timestamp() AS n").fetchone()["n"]
        for message in sorted(value.get("messages", []), key=lambda m: (m.get("from",""), m.get("timestamp",""))):
            _receive(conn, cfg, names, message, now)
        for receipt in sorted(value.get("statuses", []), key=lambda r: r.get("id", "")):
            _receipt(conn, receipt, now)


def _take():
    """Reivindica um item sem bloquear outro consumidor ou ultrapassar a fila do contato."""
    with _db() as conn:
        job = conn.execute("""
            SELECT j.* FROM jobs j
            WHERE (state='pending' OR lease_until<=clock_timestamp())
              AND NOT EXISTS (SELECT 1 FROM jobs earlier
                              WHERE earlier.contact_id=j.contact_id AND earlier.inbound_id<j.inbound_id)
            ORDER BY inbound_id LIMIT 1 FOR UPDATE OF j SKIP LOCKED
        """).fetchone()
        if job:
            job["token"] = uuid4()
            conn.execute("""UPDATE jobs SET token=%s, lease_until=clock_timestamp()+interval '2 minutes',
                            state=CASE WHEN state='sending' THEN state ELSE 'generating' END
                            WHERE inbound_id=%s""", (job["token"], job["inbound_id"]))
        return job


def _locked_job(conn, job):
    # Mesma ordem de travas em todas as vias de envio: configuração, contato, fila.
    cfg = conn.execute("SELECT * FROM settings WHERE id=1 FOR SHARE").fetchone()
    item = _contact(conn, job["contact_id"], lock=True)
    live = conn.execute("SELECT * FROM jobs WHERE inbound_id=%s AND token=%s FOR UPDATE",
                        (job["inbound_id"], job["token"])).fetchone()
    return cfg, item, live


def _allowed(conn, cfg, item, job):
    return (cfg["bot_enabled"] and item["owner"] == "bot"
            and cfg["generation"] == job["global_generation"]
            and item["generation"] == job["contact_generation"]
            and _window(conn, item["id"])
            and conn.execute("SELECT 1 FROM active_messages WHERE id=%s", (job["inbound_id"],)).fetchone())


def _window(conn, cid):
    return conn.execute("""SELECT last_inbound + interval '24 hours' > clock_timestamp() AS open
                           FROM contacts WHERE id=%s""", (cid,)).fetchone()["open"]


def _finish(conn, job):
    conn.execute("DELETE FROM jobs WHERE inbound_id=%s", (job["inbound_id"],))


def _snapshot(job):
    with _db() as conn:
        cfg, item, live = _locked_job(conn, job)
        if not live:
            return None
        if live["state"] == "sending":
            _uncertain(conn, item, live["outbound_id"], "Envio sem confirmação após interrupção. Confira a entrega.")
            _finish(conn, live)
            return None
        if not _allowed(conn, cfg, item, live):
            _finish(conn, live)
            return None
        incoming = conn.execute("SELECT text, at, id FROM active_messages WHERE id=%s",
                                (job["inbound_id"],)).fetchone()
        if not incoming:
            _finish(conn, live)
            return None
        history = conn.execute("""
            SELECT role, text FROM active_messages WHERE contact_id=%s AND (at,id)<(%s,%s)
                  AND status NOT IN ('Envio reservado','Sem confirmação')
            ORDER BY at DESC,id DESC LIMIT 20
        """, (item["id"], incoming["at"], incoming["id"])).fetchall()
        return cfg["profile"], history[::-1], incoming["text"]


def _hold_message(conn, cid, text, role, agent=None):
    return conn.execute("""
        INSERT INTO messages(contact_id,role,kind,text,at,status,agent)
        VALUES (%s,%s,'text',%s,clock_timestamp(),'Envio reservado',%s) RETURNING id
    """, (cid, role, text, agent)).fetchone()["id"]


def _reserve(job, profile, text, reason):
    with _db() as conn:
        cfg, item, live = _locked_job(conn, job)
        if not live:
            return None
        if not _allowed(conn, cfg, item, live):
            _finish(conn, live)
        elif cfg["profile"] != profile:
            conn.execute("UPDATE jobs SET state='pending', token=NULL, lease_until=NULL WHERE inbound_id=%s",
                         (job["inbound_id"],))
        elif reason:
            _handoff(conn, item, reason)
            _finish(conn, live)
        else:
            out_id = _hold_message(conn, item["id"], text, "bot")
            conn.execute("""UPDATE jobs SET state='sending', outbound_id=%s,
                         lease_until=clock_timestamp()+interval '2 minutes' WHERE inbound_id=%s""",
                         (out_id, live["inbound_id"]))
            return out_id


def _uncertain(conn, item, out_id, reason):
    conn.execute("UPDATE messages SET status='Sem confirmação' WHERE id=%s", (out_id,))
    _handoff(conn, item, reason)


def _send(conn, item, out_id, text):
    try:
        mid = "demo." + uuid4().hex if _demo() else providers.send_text(item["phone"], text)
    except providers.ProviderError as exc:
        _uncertain(conn, item, out_id, str(exc))
        return str(exc)
    conn.execute("UPDATE messages SET meta_id=%s, at=clock_timestamp(), status=%s WHERE id=%s",
                 (mid, "Simulada" if _demo() else "Enviada", out_id))
    return None


def process_one():
    job = _take()
    if not job:
        return False
    snapshot = _snapshot(job)
    if snapshot is None:
        return True
    try:
        text, human = providers.answer(*snapshot)
        reason = "A IA encaminhou a conversa para atendimento humano." if human else ""
    except providers.ProviderError as exc:
        text, reason = "", str(exc)
    out_id = _reserve(job, snapshot[0], text, reason)
    if out_id is not None:
        with _db() as conn:
            cfg, item, live = _locked_job(conn, job)
            if live:
                if not _allowed(conn, cfg, item, live):
                    conn.execute("DELETE FROM messages WHERE id=%s", (out_id,))
                elif cfg["profile"] != snapshot[0]:
                    conn.execute("DELETE FROM messages WHERE id=%s", (out_id,))
                    conn.execute("UPDATE jobs SET state='pending', token=NULL WHERE inbound_id=%s",
                                 (job["inbound_id"],))
                    return True
                else:
                    _send(conn, item, out_id, text)
                _finish(conn, live)
    return True


def manual(cid, text, username):
    text = text.strip()
    if not text or len(text)>4096:
        raise StoreError("Escreva uma mensagem de até 4.096 caracteres.")
    with _db() as conn:
        item = _contact(conn, cid, lock=True)
        if not _window(conn, cid):
            raise StoreError(WINDOW_CLOSED)
        _owner(conn, cid, username)
        out_id = _hold_message(conn, cid, text, "atendente", username)
    with _db() as conn:
        item = _contact(conn, cid, lock=True)
        if not _window(conn, cid):
            conn.execute("DELETE FROM messages WHERE id=%s", (out_id,))
            error = WINDOW_CLOSED
        else:
            error = _send(conn, item, out_id, text)
    if error:
        raise StoreError(error)
    return out_id


def cleanup():
    with _db() as conn:
        old = conn.execute("DELETE FROM messages WHERE at<=clock_timestamp()-interval '1320 hours'")
        receipts = conn.execute("DELETE FROM receipts WHERE at<=clock_timestamp()-interval '1320 hours'")
        gone = conn.execute("""DELETE FROM contacts WHERE
                               NOT EXISTS (SELECT 1 FROM messages m WHERE m.contact_id=contacts.id)""")
        # Uma queda após reservar um envio manual também deixa evidência no painel.
        conn.execute("""UPDATE messages SET status='Sem confirmação'
                        WHERE role='atendente' AND status='Envio reservado'
                        AND at < clock_timestamp()-interval '2 minutes'""")
        return {"messages": old.rowcount, "receipts": receipts.rowcount, "contacts": gone.rowcount}


def seed_demo():
    if not _demo():
        return
    # Fichas fictícias. Os identificadores nunca representam números discáveis.
    examples = [
        ("demo-marina", "Marina Alves", 2, [
            ("cliente", "Oi! Estou procurando uma oficina para fazer com minha irmã."),
            ("bot", "Olá, Marina! Temos uma oficina de iniciação à cerâmica. Vocês já tiveram contato com argila?"),
            ("cliente", "É a nossa primeira vez! Qual é o valor da oficina?"),
        ]),
        ("demo-caio", "Caio Nunes", 23, [
            ("cliente", "Posso retirar minha peça no sábado?"),
            ("bot", "Pode, sim! Aos sábados o estúdio abre das 9h às 13h."),
        ]),
        ("demo-lia", "Lia Moreira", 66, [
            ("cliente", "Queria falar com uma pessoa sobre uma encomenda."),
            ("atendente", "Olá, Lia! Sou da equipe do estúdio. Que tipo de peça você imaginou?"),
            ("cliente", "Uma caneca azul para presentear."),
        ]),
        ("demo-davi", "Davi Ramos", 1800, [
            ("cliente", "Muito obrigado pelas informações!"),
            ("bot", "Por nada, Davi! Será um prazer receber você."),
        ]),
    ]
    with _db() as conn:
        config = conn.execute("SELECT * FROM settings WHERE id=1 FOR UPDATE").fetchone()
        now = conn.execute("SELECT clock_timestamp() AS n").fetchone()["n"]
        if config["demo_seed_at"] is not None and now - config["demo_seed_at"] < timedelta(hours=20):
            return
        if config["demo_seed_at"] is None:
            conn.execute("UPDATE settings SET profile=%s WHERE id=1", (Jsonb(DEMO_PROFILE),))
        for phone, name, minutes, lines in examples:
            if config["demo_seed_at"] is not None:
                # Novas entradas sintéticas mantêm a vitrine navegável entre visitas;
                # cada mensagem anterior conserva seu próprio prazo.
                latest = next(text for role, text in reversed(lines) if role == "cliente")
                at = now - timedelta(minutes=minutes)
                _receive(conn, config, {phone: name}, {
                    "id": "demo." + uuid4().hex, "from": phone, "timestamp": int(at.timestamp()),
                    "type": "text", "text": {"body": latest},
                }, now)
                continue
            owner = "Equipe Aurora" if phone == "demo-lia" else "bot"
            cid = conn.execute("INSERT INTO contacts(phone,name,owner) VALUES (%s,%s,%s) RETURNING id",
                               (phone, name, owner)).fetchone()["id"]
            for i, (role, body) in enumerate(lines):
                at = now - timedelta(minutes=minutes + 3 * (len(lines) - i - 1))
                conn.execute("""
                    INSERT INTO messages(contact_id,meta_id,role,kind,text,at,seen,status,agent)
                    VALUES (%s,%s,%s,'text',%s,%s,%s,%s,%s)
                """, (cid, "demo." + uuid4().hex, role, body, at,
                      role != "cliente" or i < len(lines)-1, "Recebida" if role == "cliente" else "Simulada",
                      owner if role == "atendente" else None))
                if role == "cliente":
                    conn.execute("UPDATE contacts SET last_inbound=%s WHERE id=%s", (at, cid))
        conn.execute("UPDATE settings SET demo_seed_at=%s WHERE id=1", (now,))
