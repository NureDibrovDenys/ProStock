"""Тести авторизації: вхід, refresh-ротація, профіль, вихід, cookie."""
from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app
from tests.utils import ADMIN, API, WORKER, auth, login

import asyncio
from uuid import uuid4

async def test_login_returns_access_token_and_profile(client: AsyncClient):
    response = await client.post(
        f"{API}/auth/login",
        json={"email": ADMIN[0], "password": ADMIN[1]},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["token_type"] == "bearer"
    assert data["expires_in"] == 900
    assert data["user"]["user_email"] == ADMIN[0]
    assert data["user"]["role"] == "administrator"
    assert data["user"]["permissions"]["users_manage"] is True


async def test_login_sets_secure_refresh_cookie(client: AsyncClient):
    response = await client.post(
        f"{API}/auth/login",
        json={"email": ADMIN[0], "password": ADMIN[1]},
    )
    cookie_header = response.headers["set-cookie"]
    assert "prostock_refresh=" in cookie_header
    assert "HttpOnly" in cookie_header
    assert "Path=/api/v1/auth" in cookie_header
    assert "samesite=lax" in cookie_header.lower()
    assert response.headers["cache-control"] == "no-store"


async def test_login_rejects_wrong_password_and_unknown_email(client: AsyncClient):
    wrong = await client.post(
        f"{API}/auth/login", json={"email": ADMIN[0], "password": "WrongPass123"}
    )
    unknown = await client.post(
        f"{API}/auth/login", json={"email": "ghost@prostock.com", "password": "WrongPass123"}
    )
    assert wrong.status_code == 401
    assert unknown.status_code == 401
    assert wrong.json()["detail"] == unknown.json()["detail"]


async def test_login_validates_email_format(client: AsyncClient):
    response = await client.post(
        f"{API}/auth/login", json={"email": "not-an-email", "password": "x"}
    )
    assert response.status_code == 422


async def test_me_requires_token(client: AsyncClient):
    response = await client.get(f"{API}/auth/me")
    assert response.status_code == 401


async def test_me_returns_current_profile(client: AsyncClient):
    token = await login(client, ADMIN)
    response = await client.get(f"{API}/auth/me", headers=auth(token))
    assert response.status_code == 200
    assert response.json()["permissions"]["products_write"] is True


async def test_refresh_rotates_token(client: AsyncClient):
    await login(client, ADMIN)
    old_cookie = client.cookies.get("prostock_refresh")
    assert old_cookie

    response = await client.post(f"{API}/auth/refresh")
    assert response.status_code == 200
    new_cookie = client.cookies.get("prostock_refresh")
    assert new_cookie != old_cookie

    # Старий refresh уже відкликано
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as other:
        other.cookies.set("prostock_refresh", old_cookie, path="/api/v1/auth")
        reuse = await other.post(f"{API}/auth/refresh")
        assert reuse.status_code == 401


async def test_refresh_without_cookie_is_unauthorized(client: AsyncClient):
    response = await client.post(f"{API}/auth/refresh")
    assert response.status_code == 401


async def test_logout_revokes_session(client: AsyncClient):
    await login(client, ADMIN)
    response = await client.post(f"{API}/auth/logout")
    assert response.status_code == 200
    assert client.cookies.get("prostock_refresh") is None
    assert (await client.post(f"{API}/auth/refresh")).status_code == 401


async def test_blocked_user_cannot_login_or_use_old_token(client: AsyncClient):
    token = await login(client, ADMIN)

    users = await client.get(
        f"{API}/users", headers=auth(token), params={"search": WORKER[0]}
    )
    worker_id = users.json()["items"][0]["user_id"]

    worker_client = AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
    async with worker_client:
        worker_token = await login(worker_client, WORKER)

        blocked = await client.patch(
            f"{API}/users/{worker_id}",
            headers=auth(token),
            json={"status": "blocked"},
        )
        assert blocked.status_code == 200
        assert blocked.json()["status"] == "blocked"

        # Старий токен заблокованого користувача більше не працює
        denied = await worker_client.get(f"{API}/products", headers=auth(worker_token))
        assert denied.status_code == 403

        relogin = await worker_client.post(
            f"{API}/auth/login",
            json={"email": WORKER[0], "password": WORKER[1]},
        )
        assert relogin.status_code == 403

        # Повертаємо доступність для інших тестів
        restored = await client.patch(
            f"{API}/users/{worker_id}",
            headers=auth(token),
            json={"status": "active"},
        )
        assert restored.status_code == 200


@pytest.mark.parametrize(
    "payload",
    [
        {"email": "", "password": ""},
        {"email": ADMIN[0]},
        {"password": ADMIN[1]},
    ],
)
async def test_login_requires_both_fields(client: AsyncClient, payload: dict):
    response = await client.post(f"{API}/auth/login", json=payload)
    assert response.status_code == 422


async def create_password_test_user(client: AsyncClient):
    admin_token = await login(client, ADMIN)

    email = f"password-test-{uuid4().hex}@prostock.com"
    password = "OldPassword123"

    response = await client.post(
        f"{API}/users",
        headers=auth(admin_token),
        json={
            "user_email": email,
            "first_name": "Password",
            "last_name": "Tester",
            "password": password,
            "role": "administrator",
            "status": "active",
        },
    )

    assert response.status_code == 201, response.text

    return email, password


async def test_change_password_requires_authentication(
    client: AsyncClient,
):
    response = await client.post(
        f"{API}/auth/change-password",
        json={
            "current_password": "OldPassword123",
            "new_password": "NewPassword456",
        },
    )

    assert response.status_code == 401


async def test_change_password_rejects_wrong_password(
    client: AsyncClient,
):
    token = await login(client, ADMIN)

    response = await client.post(
        f"{API}/auth/change-password",
        headers=auth(token),
        json={
            "current_password": "WrongPassword123",
            "new_password": "NewPassword456",
        },
    )

    assert response.status_code == 400

    profile = await client.get(
        f"{API}/auth/me",
        headers=auth(token),
    )
    assert profile.status_code == 200


@pytest.mark.parametrize(
    "new_password",
    [
        "123",
        "password123",
        "PASSWORD123",
        "Password",
        "Aa1" + "x" * 70,
    ],
)
async def test_change_password_rejects_weak_password(
    client: AsyncClient,
    new_password: str,
):
    token = await login(client, ADMIN)

    response = await client.post(
        f"{API}/auth/change-password",
        headers=auth(token),
        json={
            "current_password": ADMIN[1],
            "new_password": new_password,
        },
    )

    assert response.status_code == 422


async def test_change_password_rejects_same_password(
    client: AsyncClient,
):
    token = await login(client, ADMIN)

    response = await client.post(
        f"{API}/auth/change-password",
        headers=auth(token),
        json={
            "current_password": ADMIN[1],
            "new_password": ADMIN[1],
        },
    )

    assert response.status_code == 400


async def test_cannot_change_own_password_via_users_patch(
    client: AsyncClient,
):
    token = await login(client, ADMIN)

    profile = await client.get(
        f"{API}/auth/me",
        headers=auth(token),
    )

    user_id = profile.json()["user_id"]

    response = await client.patch(
        f"{API}/users/{user_id}",
        headers=auth(token),
        json={"password": "NewPassword456"},
    )

    assert response.status_code == 403


async def test_change_password_revokes_previous_sessions(
    client: AsyncClient,
):
    email, old_password = await create_password_test_user(client)
    new_password = "NewPassword456"

    old_token = await login(client, (email, old_password))

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as other:
        other_token = await login(
            other, (email, old_password)
        )

        response = await client.post(
            f"{API}/auth/change-password",
            headers=auth(old_token),
            json={
                "current_password": old_password,
                "new_password": new_password,
            },
        )

        assert response.status_code == 200, response.text

        new_token = response.json()["access_token"]

        # New access token works.
        profile = await client.get(
            f"{API}/auth/me",
            headers=auth(new_token),
        )
        assert profile.status_code == 200

        # Previous access tokens no longer work.
        old_profile = await client.get(
            f"{API}/auth/me",
            headers=auth(old_token),
        )
        assert old_profile.status_code == 401

        other_profile = await other.get(
            f"{API}/auth/me",
            headers=auth(other_token),
        )
        assert other_profile.status_code == 401

        # Previous refresh token no longer works.
        refresh = await other.post(f"{API}/auth/refresh")
        assert refresh.status_code == 401

        # Current session can refresh.
        refresh = await client.post(f"{API}/auth/refresh")
        assert refresh.status_code == 200

        # Login with the old password fails.
        old_login = await other.post(
            f"{API}/auth/login",
            json={
                "email": email,
                "password": old_password,
            },
        )
        assert old_login.status_code == 401

        # Login with the new password works.
        new_login = await other.post(
            f"{API}/auth/login",
            json={
                "email": email,
                "password": new_password,
            },
        )
        assert new_login.status_code == 200


async def test_concurrent_refresh_cannot_reuse_token(
    client: AsyncClient,
):
    await login(client, ADMIN)
    old_cookie = client.cookies.get("prostock_refresh")

    assert old_cookie

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as other:
        other.cookies.set(
            "prostock_refresh",
            old_cookie,
            path="/api/v1/auth",
        )

        first, second = await asyncio.gather(
            client.post(f"{API}/auth/refresh"),
            other.post(f"{API}/auth/refresh"),
        )

        assert sorted([
            first.status_code,
            second.status_code,
        ]) == [200, 401]

async def test_change_password_rate_limit(
    client: AsyncClient,
    monkeypatch,
):
    from app.utils.rate_limit import login_rate_limiter

    email, password = await create_password_test_user(client)
    token = await login(client, (email, password))

    monkeypatch.setattr(login_rate_limiter, "max_attempts", 3)

    for _ in range(3):
        response = await client.post(
            f"{API}/auth/change-password",
            headers=auth(token),
            json={
                "current_password": "WrongPassword123",
                "new_password": "NewPassword456",
            },
        )
        assert response.status_code == 400

    response = await client.post(
        f"{API}/auth/change-password",
        headers=auth(token),
        json={
            "current_password": password,
            "new_password": "NewPassword456",
        },
    )

    assert response.status_code == 429
    assert "retry-after" in response.headers


async def test_concurrent_password_change_and_refresh(
    client: AsyncClient,
):
    email, old_password = await create_password_test_user(client)
    token = await login(client, (email, old_password))

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
    ) as other:
        await login(other, (email, old_password))

        changed, refreshed = await asyncio.gather(
            client.post(
                f"{API}/auth/change-password",
                headers=auth(token),
                json={
                    "current_password": old_password,
                    "new_password": "NewPassword456",
                },
            ),
            other.post(f"{API}/auth/refresh"),
        )

        assert changed.status_code == 200
        assert refreshed.status_code in (200, 401)

        if refreshed.status_code == 200:
            other_token = refreshed.json()["access_token"]

            denied = await other.get(
                f"{API}/auth/me",
                headers=auth(other_token),
            )
            assert denied.status_code == 401

        denied_refresh = await other.post(
            f"{API}/auth/refresh"
        )
        assert denied_refresh.status_code == 401

        profile = await client.get(
            f"{API}/auth/me",
            headers=auth(changed.json()["access_token"]),
        )
        assert profile.status_code == 200

        current_refresh = await client.post(
            f"{API}/auth/refresh"
        )
        assert current_refresh.status_code == 200
