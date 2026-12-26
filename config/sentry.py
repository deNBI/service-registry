"""Sentry client options, kept apart from settings.py so they can be tested."""

import logging

# Header, cookie and query parameter names that can identify a client or a
# proxy hop (forwarded addresses, remote address, user headers). They are
# filtered on top of the SDK's built-in list of sensitive names.
_IDENTIFYING_TERMS = ["forwarded", "-ip", "remote-", "via", "-user"]


def build_sentry_options(dsn, traces_sample_rate):
    """Return the keyword arguments for ``sentry_sdk.init``.

    ``data_collection`` collects user identity, request bodies, cookies,
    headers and query strings unless told otherwise, so every category is
    restricted here explicitly.
    """
    from sentry_sdk.integrations.celery import CeleryIntegration
    from sentry_sdk.integrations.django import DjangoIntegration
    from sentry_sdk.integrations.logging import LoggingIntegration

    return {
        "dsn": dsn,
        "integrations": [
            # Django cache spans are on by default; they stay off, and
            # middleware spans stay on, as before the SDK upgrade.
            DjangoIntegration(cache_spans=False, middleware_spans=True),
            CeleryIntegration(),
            # The logging integration is no longer enabled automatically and
            # no longer turns error logs into events or sends INFO logs as
            # Sentry logs. Keep: error logs as events, INFO breadcrumbs.
            LoggingIntegration(
                level=None,
                event_level=logging.ERROR,
                breadcrumb_level=logging.INFO,
            ),
        ],
        "traces_sample_rate": traces_sample_rate,
        "data_collection": {
            "user_info": False,
            "http_bodies": [],
            "cookies": {"mode": "off"},
            "url_query_params": {"mode": "off"},
            "http_headers": {
                "request": {"mode": "denylist", "terms": _IDENTIFYING_TERMS},
            },
            "database_query_data": False,
            "queues": False,
            "graphql": {"document": False, "variables": False},
            "gen_ai": {"inputs": False, "outputs": False},
            "mcp": {"inputs": False, "outputs": False},
            # Frame locals are not sent. The SDK only filters their top-level
            # names, so request and WSGI environ objects in the frames would
            # carry cookies, auth headers, forwarded addresses and the query
            # string into the event.
            "stack_frame_variables": False,
        },
    }
