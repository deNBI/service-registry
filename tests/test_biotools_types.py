"""
bio.tools sends ``type`` as a list of strings for publications, documentation
and links (for example ``["Primary"]``), and as a single string for
downloads. The stored value is plain text: the entries joined by ", ".
"""

import importlib

import pytest

from apps.biotools.client import BioToolsClient
from tests.factories import BioToolsRecordFactory

RAW = {
    "biotoolsID": "exampletool",
    "name": "Example tool",
    "publication": [
        {"doi": "10.1000/a", "type": ["Primary"]},
        {"doi": "10.1000/b", "type": ["Review", "Method"]},
        {"doi": "10.1000/c", "type": []},
    ],
    "documentation": [
        {"url": "https://example.org/docs", "type": ["General", "Manual"]}
    ],
    "link": [{"url": "https://example.org/repo", "type": ["Repository"]}],
    "download": [{"url": "https://example.org/dl", "type": "Source code"}],
}


def test_list_types_are_joined_as_text():
    entry = BioToolsClient._parse_tool(RAW)
    assert [p["type"] for p in entry.publications] == ["Primary", "Review, Method", ""]
    assert entry.documentation[0]["type"] == "General, Manual"
    assert entry.links[0]["type"] == "Repository"


def test_single_string_types_are_kept():
    entry = BioToolsClient._parse_tool(RAW)
    assert entry.download[0]["type"] == "Source code"
    legacy = BioToolsClient._parse_tool(
        {"biotoolsID": "x", "publication": [{"doi": "10.1000/d", "type": "Primary"}]}
    )
    assert legacy.publications[0]["type"] == "Primary"


# ---------------------------------------------------------------------------
# Data migration for records stored before the fix
# ---------------------------------------------------------------------------

migration = importlib.import_module(
    "apps.biotools.migrations.0003_join_stored_type_lists"
)


@pytest.mark.parametrize(
    "stored,expected",
    [
        ("['General']", "General"),
        ("['Review', 'Method']", "Review, Method"),
        ("[]", ""),
        ("Source code", "Source code"),
        ("", ""),
        ("[not a list", "[not a list"),
        ("[1, 2]", "[1, 2]"),
        ("['ok', 3]", "['ok', 3]"),
    ],
)
def test_stored_type_text_is_repaired(stored, expected):
    assert migration.repair_type(stored) == expected


@pytest.mark.django_db
def test_migration_repairs_stored_records():
    from django.apps import apps as django_apps

    record = BioToolsRecordFactory(
        publications=[{"doi": "10.1000/a", "type": "['Primary']", "note": ""}],
        documentation=[
            {"url": "https://example.org/docs", "type": "['General', 'Manual']"}
        ],
        links=[{"url": "https://example.org/repo", "type": "Repository"}],
        download=[
            {"url": "https://example.org/dl", "type": "Source code", "version": ""}
        ],
    )
    migration.repair_stored_types(django_apps, None)
    record.refresh_from_db()
    assert record.publications[0]["type"] == "Primary"
    assert record.documentation[0]["type"] == "General, Manual"
    assert record.links[0]["type"] == "Repository"
    assert record.download[0]["type"] == "Source code"
