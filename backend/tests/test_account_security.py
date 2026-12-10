from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
import pyotp
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import main
from app import account_security
from app import mfa_policy
from pydantic import ValidationError
from starlette.requests import Request


@pytest.fixture
def account():
    with TestClient(main.app) as client:
        admin = client.post("/api/auth/login", json={"email": "admin@example.com", "password": "Admin-Test-Password-1"}).json()
        headers = {"Authorization": f"Bearer {admin['access_token']}"}
        email = f"security-{uuid4().hex}@example.com"
        created = client.post("/api/users", headers=headers, json={
            "name": "Kontotest", "email": email, "password": "Account-Test-Password-1", "role": "board",
        })
        assert created.status_code == 201
        yield client, headers, email, created.json()["id"]


def test_totp_enrollment_replay_recovery_and_admin_requirement(account, monkeypatch):
    client, headers, email, user_id = account
    login = client.post("/api/auth/login", json={"email": email, "password": "Account-Test-Password-1"}).json()
    user_headers = {"Authorization": f"Bearer {login['access_token']}"}
    setup = client.post("/api/auth/mfa/enroll", headers=user_headers, json={
        "current_password": "Account-Test-Password-1", "new_password": "not-a-password-change",
    })
    assert setup.status_code == 200
    challenge = setup.json()
    code = pyotp.TOTP(challenge["secret"]).now()
    response = client.post("/api/auth/mfa/verify", json={"challenge": challenge["challenge"], "code": code})
    assert response.status_code == 200, response.text
    assert len(response.json()["recovery_codes"]) == 10
    assert client.get("/api/auth/me", headers=user_headers).status_code == 401
    assert client.post("/api/auth/mfa/verify", json={"challenge": challenge["challenge"], "code": code}).status_code == 400
    second = client.post("/api/auth/login", json={"email": email, "password": "Account-Test-Password-1"}).json()
    assert second["mfa_required"]
    assert "access_token" not in second
    assert client.post("/api/auth/mfa/verify", json={"challenge": second["challenge"], "code": code}).status_code == 401
    recovery = response.json()["recovery_codes"][0]
    verified = client.post("/api/auth/mfa/verify", json={"challenge": second["challenge"], "code": recovery})
    assert verified.status_code == 200
    third = client.post("/api/auth/login", json={"email": email, "password": "Account-Test-Password-1"}).json()
    assert client.post("/api/auth/mfa/verify", json={"challenge": third["challenge"], "code": recovery}).status_code == 401
    with main.SessionLocal() as db:
        account_row = db.get(main.AccountSecurity, user_id)
        assert challenge["secret"] not in account_row.secret
        assert recovery not in account_row.recovery
    monkeypatch.setenv("MFA_REQUIRE_ADMINS", "true")
    admin_login = client.post("/api/auth/login", json={"email": "admin@example.com", "password": "Admin-Test-Password-1"}).json()
    assert admin_login["mfa_setup_required"] and "access_token" not in admin_login
    assert client.get("/api/users", headers=headers).status_code == 401


def test_reset_links_are_expiring_single_use_and_policy_applies(account, monkeypatch):
    client, headers, email, user_id = account
    monkeypatch.setenv("PUBLIC_URL", "https://beiratio.example.com")
    monkeypatch.setattr(account_security, "provider_status", lambda _: {"configured": True})
    sent = []
    monkeypatch.setattr(account_security, "send_mail", lambda *args: sent.append(args))
    original = client.post("/api/auth/login", json={"email": email, "password": "Account-Test-Password-1"}).json()
    result = client.post("/api/auth/forgot-password", json={"email": email})
    assert result.status_code == 200
    token = sent[0][3].split("#reset=")[1].splitlines()[0]
    assert token not in result.text
    rules = {"min_length": 18, "uppercase": True, "lowercase": True, "digit": True, "special": True}
    assert client.put("/api/settings/password-policy", headers=headers, json=rules).status_code == 200
    try:
        assert client.post("/api/auth/reset-password", json={"token": token, "password": "weak-password-12"}).status_code == 400
        new_password = "Strong-New-Password-123!"
        assert client.post("/api/auth/reset-password", json={"token": token, "password": new_password}).status_code == 204
        assert client.post("/api/auth/reset-password", json={"token": token, "password": new_password}).status_code == 400
        assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {original['access_token']}"}).status_code == 401
        assert client.post("/api/auth/login", json={"email": email, "password": new_password}).status_code == 200
        assert client.post("/api/auth/forgot-password", json={"email": email}).status_code == 200
        expired = sent[-1][3].split("#reset=")[1].splitlines()[0]
        with main.SessionLocal() as db:
            row = db.get(main.AuthChallenge, account_security.digest(expired))
            row.expires = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
            db.commit()
        assert client.post("/api/auth/reset-password", json={"token": expired, "password": new_password}).status_code == 400
    finally:
        assert client.put("/api/settings/password-policy", headers=headers, json={}).status_code == 200


def test_profile_logs_and_login_throttling(account):
    client, headers, email, user_id = account
    token = client.post("/api/auth/login", json={"email": email, "password": "Account-Test-Password-1"}).json()["access_token"]
    scoped = {"Authorization": f"Bearer {token}"}
    new_email = f"profile-{uuid4().hex}@example.com"
    response = client.put("/api/auth/profile", headers=scoped, json={
        "name": "Neuer Name", "email": new_email, "current_password": "Account-Test-Password-1",
    })
    assert response.status_code == 200 and response.json()["email"] == new_email
    assert client.get("/api/settings/login-events", headers=scoped).status_code == 403
    for _ in range(5):
        assert client.post("/api/auth/login", json={"email": new_email, "password": "wrong"}).status_code == 401
    assert client.post("/api/auth/login", json={"email": new_email, "password": "Account-Test-Password-1"}).status_code == 429
    logs = client.get("/api/settings/login-events", params={"email": new_email}, headers=headers).json()
    assert len(logs) == 5 and {entry["outcome"] for entry in logs} == {"password_failed"}


@pytest.fixture
def mfa_account(account):
    with main.SessionLocal() as db:
        row = db.get(main.AppSetting, "mfa_policy")
        original = row.value if row else None
    try:
        yield account
    finally:
        with main.SessionLocal() as db:
            row = db.get(main.AppSetting, "mfa_policy")
            if original is None and row:
                db.delete(row)
            elif row:
                row.value = original
            db.commit()


def required_enrollment(client, challenge):
    setup = client.post("/api/auth/mfa/setup", json={"challenge": challenge["challenge"]})
    assert setup.status_code == 200, setup.text
    verified = client.post("/api/auth/mfa/verify", json={
        "challenge": challenge["challenge"], "code": pyotp.TOTP(setup.json()["secret"]).now(),
    })
    assert verified.status_code == 200, verified.text
    return {"Authorization": f"Bearer {verified.json()['access_token']}"}


def test_selected_user_policy_enforces_existing_sessions_and_otp_proof(mfa_account):
    client, admin, email, user_id = mfa_account
    login = client.post("/api/auth/login", json={"email": email, "password": "Account-Test-Password-1"}).json()
    payload = main.jwt.decode(login["access_token"], main.SECRET_KEY, algorithms=[main.ALGORITHM])
    payload.pop("amr")
    legacy = {"Authorization": f"Bearer {main.jwt.encode(payload, main.SECRET_KEY, algorithm=main.ALGORITHM)}"}
    assert client.get("/api/auth/me", headers=legacy).status_code == 200
    for endpoint in ("mfa-policy", "mfa-groups"):
        assert client.get(f"/api/settings/{endpoint}", headers=legacy).status_code == 403
    assert client.put("/api/settings/mfa-policy", headers=legacy, json={}).status_code == 403
    assert client.put("/api/settings/mfa-policy", headers=admin, json={"user_ids": [user_id]}).status_code == 200
    assert client.get("/api/auth/me", headers=legacy).status_code == 401
    challenge = client.post("/api/auth/login", json={"email": email, "password": "Account-Test-Password-1"}).json()
    assert challenge["mfa_setup_required"] and "access_token" not in challenge
    strong = required_enrollment(client, challenge)
    assert client.get("/api/auth/me", headers=strong).status_code == 200
    communities = client.get("/api/communities", headers=strong)
    assert communities.status_code == 200, communities.text
    status = client.get("/api/auth/security", headers=strong).json()
    assert status["required"] and not status["local_exempt"]
    payload = main.jwt.decode(strong["Authorization"].split()[1], main.SECRET_KEY, algorithms=[main.ALGORITHM])
    payload["amr"] = ["pwd"]
    forged_strength = {"Authorization": f"Bearer {main.jwt.encode(payload, main.SECRET_KEY, algorithm=main.ALGORITHM)}"}
    assert client.get("/api/auth/me", headers=forged_strength).status_code == 401
    assert client.put("/api/settings/mfa-policy", headers=admin, json={}).status_code == 200
    assert client.post("/api/auth/login", json={"email": email, "password": "Account-Test-Password-1"}).json()["mfa_required"]


def test_group_policy_is_global_dynamic_and_protects_group_deletion(mfa_account):
    client, admin, email, user_id = mfa_account
    community = client.post("/api/communities", headers=admin, json={"name": f"OTP-WEG {uuid4().hex}"}).json()
    scoped = {**admin, "X-Community-ID": str(community["id"])}
    assert client.patch(f"/api/users/{user_id}", headers=admin, json={"community_ids": [community["id"]]}).status_code == 200
    group = client.post("/api/groups", headers=scoped, json={"name": "OTP-Gruppe", "user_ids": []}).json()
    assert client.put("/api/settings/mfa-policy", headers=admin, json={"group_ids": [group["id"]]}).status_code == 200
    choices = client.get("/api/settings/mfa-groups", headers=admin).json()
    assert any(row["id"] == group["id"] and row["community_name"] == community["name"] for row in choices)
    login = client.post("/api/auth/login", json={"email": email, "password": "Account-Test-Password-1"}).json()
    user = {"Authorization": f"Bearer {login['access_token']}"}
    assert client.get("/api/auth/me", headers=user).status_code == 200
    assert client.put(f"/api/groups/{group['id']}", headers=scoped, json={
        "name": "OTP-Gruppe", "user_ids": [user_id],
    }).status_code == 200
    assert client.get("/api/auth/me", headers=user).status_code == 401
    assert client.post("/api/auth/login", json={"email": email, "password": "Account-Test-Password-1"}).json()["mfa_setup_required"]
    assert client.delete(f"/api/groups/{group['id']}", headers=scoped).status_code == 409
    assert client.put(f"/api/groups/{group['id']}", headers=scoped, json={
        "name": "OTP-Gruppe", "user_ids": [],
    }).status_code == 200
    assert client.get("/api/auth/me", headers=user).status_code == 200
    assert client.put("/api/settings/mfa-policy", headers=admin, json={"user_ids": [user_id]}).status_code == 200
    assert client.delete(f"/api/groups/{group['id']}", headers=scoped).status_code == 204
    assert client.delete(f"/api/users/{user_id}", headers=admin).status_code == 204
    assert client.get("/api/settings/mfa-policy", headers=admin).json()["user_ids"] == []


@pytest.mark.parametrize("network,source", [("192.168.50.0/24", "192.168.50.23"), ("fd00:1234::/64", "fd00:1234::23")])
def test_local_sessions_cannot_be_reused_externally_and_policy_changes_apply(mfa_account, network, source):
    client, admin, email, user_id = mfa_account
    rules = {"user_ids": [user_id], "allow_local_network": True,
             "local_networks": [network], "trusted_proxies": ["172.18.0.2/32"]}
    assert client.put("/api/settings/mfa-policy", headers=admin, json=rules).status_code == 200
    with TestClient(main.app, client=("172.18.0.2", 50000)) as proxy:
        forwarded = {"X-Forwarded-For": source}
        result = proxy.post("/api/auth/login", headers=forwarded, json={
            "email": email, "password": "Account-Test-Password-1",
        }).json()
        local = {**forwarded, "Authorization": f"Bearer {result['access_token']}"}
        assert proxy.get("/api/auth/me", headers=local).status_code == 200
        status = proxy.get("/api/auth/security", headers=local).json()
        assert status["required"] and status["local_exempt"] and not status["enabled"]
        assert client.get("/api/auth/me", headers=local).status_code == 401
        outside = {**local, "X-Forwarded-For": "192.168.50.23, 198.51.100.9"}
        assert proxy.get("/api/auth/me", headers=outside).status_code == 401
        rules["allow_local_network"] = False
        assert client.put("/api/settings/mfa-policy", headers=admin, json=rules).status_code == 200
        assert proxy.get("/api/auth/me", headers=local).status_code == 401
        challenge = proxy.post("/api/auth/login", headers=forwarded, json={
            "email": email, "password": "Account-Test-Password-1",
        }).json()
        assert challenge["mfa_setup_required"]
        strong = required_enrollment(client, challenge)
        assert client.get("/api/auth/me", headers=strong).status_code == 200
        rules["allow_local_network"] = True
        assert client.put("/api/settings/mfa-policy", headers=admin, json=rules).status_code == 200
        bypass = proxy.post("/api/auth/login", headers=forwarded, json={
            "email": email, "password": "Account-Test-Password-1",
        }).json()
        assert "access_token" in bypass
        assert client.get("/api/auth/me", headers=strong).status_code == 200
        assert client.post("/api/auth/login", json={"email": email, "password": "Account-Test-Password-1"}).json()["mfa_required"]
        events = client.get("/api/settings/login-events", headers=admin, params={"email": email}).json()
        assert any(row["outcome"] == "success_local" for row in events)


def test_all_accounts_including_future_users_but_admins_never_exempt(mfa_account, monkeypatch):
    client, admin, email, user_id = mfa_account
    rules = {"required_for_all": True, "allow_local_network": True, "local_networks": ["192.168.50.0/24"]}
    assert client.put("/api/settings/mfa-policy", headers=admin, json=rules).status_code == 200
    monkeypatch.setenv("MFA_REQUIRE_ADMINS", "true")
    assert client.post("/api/auth/login", json={"email": email, "password": "Account-Test-Password-1"}).json()["mfa_setup_required"]
    with TestClient(main.app, client=("192.168.50.23", 50000)) as local:
        assert "access_token" in local.post("/api/auth/login", json={"email": email, "password": "Account-Test-Password-1"}).json()
        assert local.get("/api/users", headers=admin).status_code == 401
        challenge = local.post("/api/auth/login", json={"email": "admin@example.com", "password": "Admin-Test-Password-1"}).json()
        assert challenge["mfa_setup_required"] and "access_token" not in challenge
        try:
            strong = required_enrollment(local, challenge)
            assert not local.get("/api/auth/security", headers=strong).json()["local_exempt"]
            new_email = f"future-otp-{uuid4().hex}@example.com"
            created = client.post("/api/users", headers=strong, json={
                "name": "Neues Konto", "email": new_email, "password": "Future-Test-Password-1", "role": "viewer",
            })
            assert created.status_code == 201, created.text
            assert client.post("/api/auth/login", json={"email": new_email, "password": "Future-Test-Password-1"}).json()["mfa_setup_required"]
            assert local.post("/api/auth/login", json={"email": "admin@example.com", "password": "Admin-Test-Password-1"}).json()["mfa_required"]
        finally:
            with main.SessionLocal() as db:
                admin_user = db.scalar(select(main.User).where(main.User.email == "admin@example.com"))
                security = db.get(main.AccountSecurity, admin_user.id)
                if security:
                    db.delete(security)
                admin_user.token_version += 1
                db.commit()


def test_invalid_policy_references_and_networks_are_not_saved(mfa_account):
    client, admin, _, _ = mfa_account
    for body, status in [
        ({"user_ids": [99999999]}, 400), ({"group_ids": [99999999]}, 400),
        ({"allow_local_network": True}, 422),
        ({"local_networks": ["0.0.0.0/0"]}, 422), ({"trusted_proxies": ["::/0"]}, 422),
        ({"local_networks": ["192.168.1.23/24"]}, 422), ({"user_ids": [-1]}, 422),
        ({"required_for_all": "true"}, 422), ({"unknown_setting": True}, 422),
    ]:
        response = client.put("/api/settings/mfa-policy", headers=admin, json=body)
        assert response.status_code == status, response.text
    assert not client.get("/api/settings/mfa-policy", headers=admin).json()["required_for_all"]


@pytest.mark.parametrize("peer,headers,proxies,expected", [
    ("192.168.50.23", [], [], "192.168.50.23"),
    ("fd00:1234::23", [], [], "fd00:1234::23"),
    ("::ffff:192.168.50.23", [], [], "192.168.50.23"),
    ("testclient", [], [], None),
    ("192.168.50.23", [("x-forwarded-for", "192.168.50.5")], [], None),
    ("172.18.0.2", [("x-forwarded-for", "192.168.50.23")], [], None),
    ("172.18.0.2", [], ["172.18.0.2/32"], None),
    ("172.18.0.2", [("x-forwarded-for", "192.168.50.23")], ["172.18.0.2/32"], "192.168.50.23"),
    ("172.18.0.2", [("x-forwarded-for", "192.168.50.23, 198.51.100.9")], ["172.18.0.2/32"], "198.51.100.9"),
    ("172.18.0.2", [("x-forwarded-for", "fd00:1234::23, 172.18.0.3")], ["172.18.0.0/24"], "fd00:1234::23"),
    ("172.18.0.2", [("x-forwarded-for", "172.18.0.3")], ["172.18.0.0/24"], None),
    ("172.18.0.2", [("x-forwarded-for", "garbage, 192.168.50.23")], ["172.18.0.2/32"], None),
    ("172.18.0.2", [("x-forwarded-for", "192.168.50.23,")], ["172.18.0.2/32"], None),
    ("172.18.0.2", [("x-forwarded-for", "192.168.50.23:1234")], ["172.18.0.2/32"], None),
    ("172.18.0.2", [("x-forwarded-for", "fe80::23%eth0")], ["172.18.0.2/32"], None),
    ("172.18.0.2", [("x-forwarded-for", "192.168.50.23"), ("x-forwarded-for", "198.51.100.9")], ["172.18.0.2/32"], None),
    ("172.18.0.2", [("forwarded", "for=192.168.50.23"), ("x-forwarded-for", "192.168.50.23")], ["172.18.0.2/32"], None),
    ("192.168.50.23", [("forwarded", "")], [], None),
    ("172.18.0.2", [("x-forwarded-for", ", ".join(["192.168.50.23"] * 17))], ["172.18.0.2/32"], None),
])
def test_client_network_requires_a_valid_trusted_forwarding_chain(peer, headers, proxies, expected):
    request = Request({"type": "http", "client": (peer, 50000),
                       "headers": [(key.encode(), value.encode()) for key, value in headers]})
    result = mfa_policy.client_address(request, mfa_policy.MfaPolicy(trusted_proxies=proxies))
    assert (str(result) if result is not None else None) == expected


@pytest.mark.parametrize("body", [
    {"local_networks": ["0.0.0.0/1"]}, {"trusted_proxies": ["::/1"]},
    {"local_networks": ["224.0.0.0/24"]}, {"trusted_proxies": ["fe80::%eth0/64"]},
    {"local_networks": ["192.168.1.0/24", "192.168.1.0/24"]},
    {"user_ids": [1, 1]}, {"group_ids": [True]},
])
def test_mfa_policy_rejects_ambiguous_or_unrestricted_configuration(body):
    with pytest.raises(ValidationError):
        mfa_policy.MfaPolicy(**body)
