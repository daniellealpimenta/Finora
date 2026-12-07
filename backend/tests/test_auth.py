import pyotp
import pytest

from app.core.security import encrypt_field, hash_password
from app.db.models import User

PASSWORD = "uma-senha-bem-longa"


@pytest.fixture
def totp_secret(db) -> str:
    secret = pyotp.random_base32()
    db.add(
        User(
            email="eu@exemplo.com",
            password_hash=hash_password(PASSWORD),
            totp_secret=encrypt_field(secret),
        )
    )
    db.commit()
    return secret


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_login_with_totp_and_me(client, totp_secret):
    resp = client.post(
        "/auth/login",
        json={
            "email": "EU@exemplo.com",
            "password": PASSWORD,
            "totp_code": pyotp.TOTP(totp_secret).now(),
        },
    )
    assert resp.status_code == 200
    token = resp.json()["access_token"]

    me = client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["email"] == "eu@exemplo.com"


@pytest.mark.parametrize(
    "password,code",
    [("senha-errada-123", None), (PASSWORD, None), (PASSWORD, "000000")],
)
def test_login_rejects_bad_credentials(client, totp_secret, password, code):
    resp = client.post(
        "/auth/login",
        json={"email": "eu@exemplo.com", "password": password, "totp_code": code},
    )
    assert resp.status_code == 401


def test_me_requires_token(client):
    assert client.get("/auth/me").status_code == 401
    bad = client.get("/auth/me", headers={"Authorization": "Bearer lixo"})
    assert bad.status_code == 401


def test_login_without_totp_code_asks_for_it(client, totp_secret):
    resp = client.post("/auth/login", json={"email": "eu@exemplo.com", "password": PASSWORD})
    assert resp.status_code == 401
    assert resp.json()["detail"] == "TOTP_REQUIRED"


def test_login_password_only_when_totp_disabled(client, db):
    db.add(User(email="semtotp@exemplo.com", password_hash=hash_password(PASSWORD)))
    db.commit()
    resp = client.post("/auth/login", json={"email": "semtotp@exemplo.com", "password": PASSWORD})
    assert resp.status_code == 200
    assert "access_token" in resp.json()


def test_login_with_username(client, db):
    db.add(User(email="dono@exemplo.com", username="dono", password_hash=hash_password(PASSWORD)))
    db.commit()
    for login in ("dono", "DONO ", "dono@exemplo.com"):
        res = client.post("/auth/login", json={"login": login, "password": PASSWORD})
        assert res.status_code == 200, login
    # O campo antigo (`email`) continua valendo
    assert (
        client.post("/auth/login", json={"email": "dono", "password": PASSWORD}).status_code == 200
    )
    assert (
        client.post("/auth/login", json={"login": "outro", "password": PASSWORD}).status_code == 401
    )
    assert client.post("/auth/login", json={"password": PASSWORD}).status_code == 422


def test_last_login_remembers_who_entered(client, db):
    from app.core.security import hash_password
    from app.db.models import User

    assert client.get("/auth/last-login").json() == {"login": None}
    db.add(User(email="dono@exemplo.com", username="dono", password_hash=hash_password("x" * 12)))
    db.commit()
    client.post("/auth/login", json={"login": "Dono@Exemplo.com", "password": "errada"})
    assert client.get("/auth/last-login").json() == {"login": None}  # só login certo conta

    client.post("/auth/login", json={"login": " Dono@Exemplo.com ", "password": "x" * 12})
    assert client.get("/auth/last-login").json() == {"login": "dono@exemplo.com"}
    client.post("/auth/login", json={"login": "dono", "password": "x" * 12})
    assert client.get("/auth/last-login").json() == {"login": "dono"}

    # Trocou o usuário no Perfil: não sugere mais o antigo
    db.query(User).update({User.username: "outro"})
    db.commit()
    assert client.get("/auth/last-login").json() == {"login": None}


def test_expired_token_says_session_expired(client, auth_headers):
    """O frontend reconhece este texto e volta para o login (frontend/src/lib/api.ts)."""
    from datetime import UTC, datetime, timedelta

    import jwt

    from app.api.deps import SESSION_EXPIRED
    from app.core.config import get_settings

    settings = get_settings()
    token = auth_headers["Authorization"].removeprefix("Bearer ")
    claims = jwt.decode(token, options={"verify_signature": False})
    claims["exp"] = int((datetime.now(UTC) - timedelta(minutes=1)).timestamp())
    expired = jwt.encode(claims, settings.jwt_secret, algorithm=settings.jwt_algorithm)

    r = client.get("/auth/me", headers={"Authorization": f"Bearer {expired}"})
    assert r.status_code == 401
    assert r.json()["detail"] == SESSION_EXPIRED
    # Senha errada continua com a mensagem própria (não manda para o login)
    r = client.post("/auth/login", json={"email": "dono@exemplo.com", "password": "errada-123456"})
    assert r.status_code == 401 and r.json()["detail"] != SESSION_EXPIRED
