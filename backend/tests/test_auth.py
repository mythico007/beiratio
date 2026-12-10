from app.main import hash_password, verify_password


def test_password_hash_is_salted_and_verifiable():
    first = hash_password("correct horse battery staple")
    second = hash_password("correct horse battery staple")

    assert first != second
    assert verify_password("correct horse battery staple", first)
    assert not verify_password("wrong password", first)


def test_remember_me_sets_configured_token_expiry():
    from datetime import datetime, timezone
    from fastapi.testclient import TestClient
    from app.main import ALGORITHM, REMEMBER_ME_DAYS, SECRET_KEY, TOKEN_MINUTES, app, jwt

    with TestClient(app) as client:
        base = {"email": "admin@example.com", "password": "Admin-Test-Password-1"}
        regular = client.post("/api/auth/login", json=base).json()["access_token"]
        remembered = client.post("/api/auth/login", json={**base, "remember_me": True}).json()["access_token"]
        normal_exp = jwt.decode(regular, SECRET_KEY, algorithms=[ALGORITHM])["exp"]
        remembered_exp = jwt.decode(remembered, SECRET_KEY, algorithms=[ALGORITHM])["exp"]
        now = datetime.now(timezone.utc).timestamp()
        assert 0 < normal_exp - now <= TOKEN_MINUTES * 60
        assert REMEMBER_ME_DAYS * 86400 - 5 <= remembered_exp - now <= REMEMBER_ME_DAYS * 86400


def test_password_change_checks_current_password_and_revokes_existing_sessions():
    from uuid import uuid4
    from fastapi.testclient import TestClient
    from app.main import app

    with TestClient(app) as client:
        admin = client.post("/api/auth/login", json={"email": "admin@example.com", "password": "Admin-Test-Password-1"}).json()
        email = f"password-{uuid4().hex}@example.com"
        old_password = "Old-Password-For-Tests-1"
        new_password = "New-Password-For-Tests-2"
        assert client.post("/api/users", headers={"Authorization": f"Bearer {admin['access_token']}"}, json={
            "name": "Passworttest", "email": email, "password": old_password, "role": "viewer",
        }).status_code == 201
        def login(password):
            return client.post("/api/auth/login", json={"email": email, "password": password})

        first = login(old_password).json()["access_token"]
        second = login(old_password).json()["access_token"]
        headers = {"Authorization": f"Bearer {first}"}
        url = "/api/auth/password"
        assert client.put(url, json={"current_password": old_password, "new_password": new_password}).status_code == 401
        assert client.put(url, headers=headers, json={"current_password": "Wrong", "new_password": new_password}).status_code == 400
        assert client.put(url, headers=headers, json={"current_password": old_password, "new_password": "short"}).status_code == 422
        assert client.put(url, headers=headers, json={"current_password": old_password, "new_password": old_password}).status_code == 400
        assert client.get("/api/auth/me", headers=headers).status_code == 200
        assert client.put(url, headers=headers, json={"current_password": old_password, "new_password": new_password}).status_code == 204
        for token in (first, second):
            assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401
        assert login(old_password).status_code == 401
        renewed = login(new_password)
        assert renewed.status_code == 200
        assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {renewed.json()['access_token']}"}).status_code == 200
