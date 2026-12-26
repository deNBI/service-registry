"""Sentry client options: accepted by the installed SDK, no personal data."""

import logging

import pytest
import sentry_sdk
from django.http import HttpResponse
from django.urls import path
from django.views.decorators.csrf import csrf_exempt
from sentry_sdk.integrations.django import DjangoIntegration
from sentry_sdk.integrations.logging import LoggingIntegration
from sentry_sdk.transport import Transport

from config.sentry import build_sentry_options

DUMMY_DSN = "https://public@example.invalid/1"

COOKIE_VALUE = "cookie-marker-7f3a"
QUERY_VALUE = "query-marker-7f3a"
BODY_VALUE = "body-marker-7f3a"
CLIENT_IP = "203.0.113.77"
EMAIL = "marker-7f3a@example.invalid"
USERNAME = "marker7f3auser"
TOKEN = "token-marker-7f3a"
PASSWORD = "pw-marker-7f3a"


class CollectingTransport(Transport):
    def __init__(self, options=None):
        super().__init__(options)
        self.envelopes = []

    def capture_envelope(self, envelope):
        self.envelopes.append(envelope.serialize().decode("utf-8", "replace"))


@csrf_exempt
def _boom(request):
    logging.getLogger("tests.sentry").error("logged-error-marker")
    raise RuntimeError("view-error-marker")


def _ok(request):
    return HttpResponse("ok")


urlpatterns = [path("boom/", _boom), path("ok/", _ok)]


@pytest.fixture
def options():
    return build_sentry_options(DUMMY_DSN, 1.0)


@pytest.fixture
def collecting_client(options):
    transport = CollectingTransport()
    sentry_sdk.init(**{**options, "transport": transport})
    yield transport
    sentry_sdk.get_global_scope().client.close()
    sentry_sdk.get_global_scope().set_client(None)


def test_options_accepted_by_installed_sdk(options):
    client = sentry_sdk.Client(**{**options, "transport": CollectingTransport()})
    assert client.options["dsn"] == DUMMY_DSN
    assert client.options["traces_sample_rate"] == 1.0


def test_no_removed_options_passed(options):
    assert "send_default_pii" not in options
    assert "include_local_variables" not in options


def test_data_collection_options(options):
    client = sentry_sdk.Client(**{**options, "transport": CollectingTransport()})
    dc = client.options["data_collection"]
    assert dc["user_info"] is False
    assert dc["cookies"]["mode"] == "off"
    assert dc["url_query_params"]["mode"] == "off"
    assert dc["http_bodies"] == []
    assert dc["database_query_data"] is False
    assert dc["queues"] is False
    assert dc["graphql"] == {"document": False, "variables": False}
    assert dc["gen_ai"] == {"inputs": False, "outputs": False}
    assert dc["mcp"] == {"inputs": False, "outputs": False}
    assert dc["stack_frame_variables"] is False
    headers = dc["http_headers"]["request"]
    assert headers["mode"] == "denylist"
    for term in ("forwarded", "-ip", "remote-", "via", "-user"):
        assert term in headers["terms"]


def test_integration_defaults_match_previous_behaviour(options):
    by_type = {type(i): i for i in options["integrations"]}
    django = by_type[DjangoIntegration]
    assert django.cache_spans is False
    assert django.middleware_spans is True
    logging_integration = by_type[LoggingIntegration]
    assert logging_integration._event_handler.level == logging.ERROR
    assert logging_integration._breadcrumb_handler.level == logging.INFO
    assert logging_integration._logs_handler is None


def _call_wsgi(environ):
    """Run a request through Django's WSGI handler, where the SDK hooks in."""
    from django.core.handlers.wsgi import WSGIHandler

    status = []
    body = b"".join(
        WSGIHandler()(environ, lambda s, h, exc_info=None: status.append(s))
    )
    return status[0], body


@pytest.mark.django_db
def test_event_carries_no_personal_data(collecting_client, client, settings):
    from django.contrib.auth import get_user_model
    from django.test import RequestFactory

    settings.ROOT_URLCONF = __name__
    settings.ALLOWED_HOSTS = ["testserver"]
    user = get_user_model().objects.create_user(
        username=USERNAME, email=EMAIL, password=PASSWORD
    )
    client.force_login(user)
    session_id = client.cookies[settings.SESSION_COOKIE_NAME].value

    environ = (
        RequestFactory()
        .post(
            f"/boom/?q={QUERY_VALUE}",
            data=f"field={BODY_VALUE}",
            content_type="application/x-www-form-urlencoded",
            HTTP_COOKIE=f"{settings.SESSION_COOKIE_NAME}={session_id}; tracker={COOKIE_VALUE}",
            HTTP_X_FORWARDED_FOR=CLIENT_IP,
            HTTP_X_REAL_IP=CLIENT_IP,
            HTTP_AUTHORIZATION=f"Bearer {TOKEN}",
            REMOTE_ADDR=CLIENT_IP,
        )
        .environ
    )
    status, _ = _call_wsgi(environ)
    assert status.startswith("500")
    sentry_sdk.get_client().flush()

    payload = "\n".join(collecting_client.envelopes)
    # The error and the log record were reported, so the checks below are
    # not passing on an empty payload. Marker values are module constants
    # because the event carries source lines around each frame.
    assert "view-error-marker" in payload
    assert "logged-error-marker" in payload
    assert "/boom/" in payload
    for marker in (
        COOKIE_VALUE,
        QUERY_VALUE,
        BODY_VALUE,
        CLIENT_IP,
        EMAIL,
        USERNAME,
        session_id,
        TOKEN,
        PASSWORD,
    ):
        assert marker not in payload, marker
