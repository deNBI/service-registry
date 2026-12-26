"""Client IP resolution for django-axes behind the reverse proxy.

The proxy (nginx) connects from an internal address and passes the real
client address in X-Real-IP. Lockouts must be counted per real client, never
per proxy address.
"""

import pytest
from axes.helpers import get_client_ip_address
from axes.models import AccessAttempt
from django.conf import settings
from django.urls import reverse

PROXY_IP = "172.18.0.5"


def _login_url():
    return reverse("admin:login")


def _fail_login(client, client_ip, username="nobody", **extra):
    meta = {"REMOTE_ADDR": PROXY_IP}
    if client_ip is not None:
        meta["HTTP_X_REAL_IP"] = client_ip
    meta.update(extra)
    return client.post(
        _login_url(),
        {"username": username, "password": "wrong-password"},
        **meta,
    )


def test_ip_header_precedence_is_configured():
    assert settings.AXES_IPWARE_META_PRECEDENCE_ORDER == [
        "HTTP_X_REAL_IP",
        "HTTP_X_FORWARDED_FOR",
        "REMOTE_ADDR",
    ]


def test_real_ip_header_wins_over_proxy_address(rf):
    request = rf.get("/", REMOTE_ADDR=PROXY_IP, HTTP_X_REAL_IP="203.0.113.7")
    assert get_client_ip_address(request) == "203.0.113.7"


def test_real_ip_wins_over_forwarded_for_when_both_are_public(rf):
    # Documentation-range addresses are not globally routable, so ipware ranks
    # them below public ones; use public addresses to exercise the precedence.
    request = rf.get(
        "/",
        REMOTE_ADDR=PROXY_IP,
        HTTP_X_REAL_IP="8.8.4.4",
        HTTP_X_FORWARDED_FOR="9.9.9.9",
    )
    assert get_client_ip_address(request) == "8.8.4.4"


def test_forwarded_for_used_when_real_ip_missing(rf):
    request = rf.get("/", REMOTE_ADDR=PROXY_IP, HTTP_X_FORWARDED_FOR="203.0.113.8")
    assert get_client_ip_address(request) == "203.0.113.8"


def test_forwarded_for_chain_resolves_to_a_client_address(rf):
    request = rf.get(
        "/",
        REMOTE_ADDR=PROXY_IP,
        HTTP_X_FORWARDED_FOR="203.0.113.9, 198.51.100.4",
    )
    assert get_client_ip_address(request) == "203.0.113.9"


def test_remote_addr_used_without_proxy_headers(rf):
    request = rf.get("/", REMOTE_ADDR="203.0.113.10")
    assert get_client_ip_address(request) == "203.0.113.10"


@pytest.mark.django_db
def test_failed_logins_are_recorded_per_real_client_ip(client):
    _fail_login(client, "203.0.113.20")
    _fail_login(client, "203.0.113.21")
    recorded = set(AccessAttempt.objects.values_list("ip_address", flat=True))
    assert recorded == {"203.0.113.20", "203.0.113.21"}
    assert PROXY_IP not in recorded


@pytest.mark.django_db
def test_lockout_applies_per_client_not_per_proxy(client):
    # Usernames differ so the username lockout parameter cannot interfere.
    for i in range(settings.AXES_FAILURE_LIMIT):
        _fail_login(client, "203.0.113.30", username=f"first-{i}")

    locked = _fail_login(client, "203.0.113.30", username="first-last")
    other_client = _fail_login(client, "203.0.113.31", username="second")

    assert locked.status_code == 429
    assert other_client.status_code != 429
