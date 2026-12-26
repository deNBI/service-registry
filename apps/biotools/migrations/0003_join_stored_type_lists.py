"""
Repair the stored ``type`` of bio.tools publications, documentation and links.

bio.tools sends these types as lists of strings. Earlier syncs stored the
Python text of the list (for example ``"['General']"``) instead of the entries
joined by ", ". This migration rewrites such values; anything else is left
as it is.
"""

import ast

from django.db import migrations

_FIELDS = ("publications", "documentation", "download", "links")


def repair_type(value):
    """Return ``value`` with a stored Python list text joined by ", "."""
    if not (isinstance(value, str) and value.startswith("[") and value.endswith("]")):
        return value
    try:
        parsed = ast.literal_eval(value)
    except (ValueError, SyntaxError):
        return value
    if not isinstance(parsed, list) or not all(isinstance(x, str) for x in parsed):
        return value
    return ", ".join(x.strip() for x in parsed if x.strip())


def repair_stored_types(apps, schema_editor):
    BioToolsRecord = apps.get_model("biotools", "BioToolsRecord")
    for record in BioToolsRecord.objects.all().iterator():
        changed = []
        for field in _FIELDS:
            entries = getattr(record, field) or []
            touched = False
            for entry in entries:
                if isinstance(entry, dict) and "type" in entry:
                    repaired = repair_type(entry["type"])
                    if repaired != entry["type"]:
                        entry["type"] = repaired
                        touched = True
            if touched:
                changed.append(field)
        if changed:
            record.save(update_fields=changed)


class Migration(migrations.Migration):
    dependencies = [
        ("biotools", "0002_alter_biotoolsrecord_edam_topic_uris_and_more"),
    ]

    operations = [
        migrations.RunPython(repair_stored_types, migrations.RunPython.noop),
    ]
