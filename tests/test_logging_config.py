"""The configured JSON log formatter emits valid JSON with the expected keys."""

import copy
import json
import logging
import logging.config

from django.conf import settings


def _json_formatter():
    config = copy.deepcopy(settings.LOGGING["formatters"]["json"])
    return logging.config.DictConfigurator({"version": 1}).configure_formatter(config)


def test_json_formatter_emits_valid_json_with_expected_keys():
    record = logging.LogRecord(
        name="apps.test",
        level=logging.WARNING,
        pathname=__file__,
        lineno=1,
        msg="hello %s",
        args=("world",),
        exc_info=None,
    )
    record.request_id = "req-123"

    payload = json.loads(_json_formatter().format(record))

    assert payload["message"] == "hello world"
    assert payload["levelname"] == "WARNING"
    assert payload["name"] == "apps.test"
    assert payload["request_id"] == "req-123"
    assert "asctime" in payload


def test_json_formatter_uses_non_deprecated_import_path():
    # pythonjsonlogger.jsonlogger is a deprecated alias that warns on import.
    assert (
        settings.LOGGING["formatters"]["json"]["()"]
        == "pythonjsonlogger.json.JsonFormatter"
    )
