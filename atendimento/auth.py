"""Sessões opacas de oito horas e limitação persistente de tentativas de login."""

import hmac
import os
import secrets

from fastapi import HTTPException, Request

from .store import _db


COOKIE = "aurora_sessao"
TTL = 8 * 3600


def _keys():
    user = os.getenv("ADMIN_USER", "").strip()
    password = os.getenv("ADMIN_PASSWORD", "")
    key = os.getenv("SESSION_SECRET", "")
    if not user or len(password) < 16 or len(key) < 32:
        raise HTTPException(503, "Configure o usuário, a senha e o segredo de sessão do painel.")
    return user, password, key.encode()


def _digest(key, *fields):
    return hmac.digest(key, "\0".join(fields).encode(), "sha256")


def _remote(request):
    if os.getenv("VERCEL") == "1":
        return request.headers.get("x-vercel-forwarded-for", "origem").split(",")[0]
    return request.client.host if request.client else "local"


def login(request, user, password):
    expected_user, expected_password, key = _keys()
    source = _digest(key, "origem", _remote(request))
    matches_user = hmac.compare_digest(user.encode(), expected_user.encode())
    matches_password = hmac.compare_digest(password.encode(), expected_password.encode())
    with _db() as db:
        db.execute("DELETE FROM tentativas_login WHERE ate <= now()")
        attempts = db.execute("""
            INSERT INTO tentativas_login VALUES (%s, 1, now() + interval '10 minutes')
            ON CONFLICT (origem) DO UPDATE SET quantidade=tentativas_login.quantidade+1
            RETURNING quantidade
        """, (source,)).fetchone()["quantidade"]
        if attempts <= 12 and matches_user and matches_password:
            db.execute("DELETE FROM tentativas_login WHERE origem=%s", (source,))
            db.execute("DELETE FROM sessoes WHERE expira_em<=now()")
            token = secrets.token_urlsafe(40)
            db.execute("INSERT INTO sessoes VALUES (%s, now() + interval '8 hours')",
                       (_digest(key, expected_user, expected_password, token),))
            return token
    if attempts > 12:
        raise HTTPException(429, "Muitas tentativas. Tente novamente em dez minutos.")
    raise HTTPException(401, "Usuário ou senha incorretos.")


def session(request, revoke=False):
    token = request.cookies.get(COOKIE)
    if not token or len(token) > 128:
        return None
    user, password, key = _keys()
    digest = _digest(key, user, password, token)
    with _db() as db:
        if revoke:
            db.execute("DELETE FROM sessoes WHERE identificador=%s", (digest,))
            return None
        row = db.execute("SELECT 1 FROM sessoes WHERE identificador=%s AND expira_em>now()",
                         (digest,)).fetchone()
    return user if row else None
