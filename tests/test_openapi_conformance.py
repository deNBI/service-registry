"""
The published OpenAPI schema must describe what the API actually returns.

Two checks:
  * every documented response field has a declared type (no "any" schemas,
    which Swagger UI renders as a plain string example), and
  * real responses, built from realistic data, validate against the schema.
    Objects are validated strictly: a field the API returns but the schema
    does not list is a failure too.
"""

import copy
import hashlib
import secrets
from unittest.mock import patch

import pytest
from drf_spectacular.generators import SchemaGenerator
from jsonschema import Draft202012Validator
from rest_framework.test import APIClient

from apps.edam.models import EdamTerm
from apps.submissions.models import ServiceSubmission
from tests.factories import (
    APIKeyFactory,
    PIFactory,
    ServiceCategoryFactory,
    ServiceCenterFactory,
    ServiceSubmissionFactory,
)

# ---------------------------------------------------------------------------
# Schema helpers
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def schema():
    return SchemaGenerator().get_schema(request=None, public=True)


def _to_json_schema(node):
    """Translate OpenAPI 3.0 schema objects into strict JSON Schema 2020-12."""
    if isinstance(node, list):
        return [_to_json_schema(n) for n in node]
    if not isinstance(node, dict):
        return node
    node = {k: _to_json_schema(v) for k, v in node.items()}
    nullable = node.pop("nullable", False)
    # Write-only fields appear in requests only, never in responses.
    props = node.get("properties")
    if isinstance(props, dict):
        hidden = {
            k for k, v in props.items() if isinstance(v, dict) and v.get("writeOnly")
        }
        node["properties"] = {k: v for k, v in props.items() if k not in hidden}
        if "required" in node:
            node["required"] = [r for r in node["required"] if r not in hidden]
    if node.get("type") == "object" and "properties" in node:
        node.setdefault("additionalProperties", False)
    # readOnly/writeOnly/example are annotations; JSON Schema ignores them.
    if nullable:
        return {"anyOf": [node, {"type": "null"}]}
    return node


def _response_schema(schema, method, path, status):
    op = schema["paths"][path][method]
    body = op["responses"][str(status)]["content"]["application/json"]["schema"]
    root = {"components": _to_json_schema(copy.deepcopy(schema["components"]))}
    return {**root, **_to_json_schema(copy.deepcopy(body))}


def _assert_conforms(schema, method, path, status, data):
    validator = Draft202012Validator(_response_schema(schema, method, path, status))
    errors = sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path))
    assert not errors, f"{method.upper()} {path} {status}:\n" + "\n".join(
        f"  at {'/'.join(map(str, e.absolute_path)) or '<root>'}: {e.message[:200]}"
        for e in errors[:15]
    )


def _untyped(node, where, seen, out, components):
    """Collect response properties whose schema declares no type at all."""
    if not isinstance(node, dict):
        return
    if "$ref" in node:
        name = node["$ref"].rsplit("/", 1)[-1]
        if name not in seen:
            seen.add(name)
            _untyped(components[name], name, seen, out, components)
        return
    for key in ("allOf", "anyOf", "oneOf"):
        for i, sub in enumerate(node.get(key, [])):
            _untyped(sub, f"{where}.{key}[{i}]", seen, out, components)
    if "items" in node:
        items = node["items"]
        if not items:
            out.append(f"{where}[] (array items untyped)")
        _untyped(items, f"{where}[]", seen, out, components)
    for prop, sub in node.get("properties", {}).items():
        if sub.get("writeOnly"):
            continue
        if not ({"type", "$ref", "allOf", "anyOf", "oneOf", "enum"} & set(sub)):
            out.append(f"{where}.{prop} (no type)")
        elif (
            sub.get("type") == "object"
            and not sub.get("properties")
            and not sub.get("additionalProperties")
        ):
            out.append(f"{where}.{prop} (object with no declared fields)")
        _untyped(sub, f"{where}.{prop}", seen, out, components)


def test_every_response_field_has_a_declared_type(schema):
    components = schema["components"]["schemas"]
    seen, problems = set(), []
    for path, ops in schema["paths"].items():
        for method, op in ops.items():
            for status, resp in op.get("responses", {}).items():
                body = resp.get("content", {}).get("application/json", {})
                if body:
                    _untyped(
                        body["schema"],
                        f"{method.upper()} {path} {status}",
                        seen,
                        problems,
                        components,
                    )
    assert not problems, "Untyped response fields:\n  " + "\n  ".join(
        sorted(set(problems))
    )


# ---------------------------------------------------------------------------
# Realistic data
# ---------------------------------------------------------------------------


def _edam(branch, n, label, **extra):
    acc = f"{branch}_{n:04d}"
    return EdamTerm.objects.create(
        uri=f"http://edamontology.org/{acc}",
        accession=acc,
        branch=branch,
        label=label,
        **extra,
    )


@pytest.fixture
def world(db):
    root = _edam("topic", 3070, "Biology")
    topic = _edam("topic", 102, "Genomics", synonyms=["Genome science"], parent=root)
    operation = _edam("operation", 2422, "Data retrieval")
    centre = ServiceCenterFactory()
    category = ServiceCategoryFactory()
    pi = PIFactory()
    sub = ServiceSubmissionFactory(status="approved", service_center=centre)
    sub.service_categories.set([category])
    sub.responsible_pis.set([pi])
    sub.edam_topics.set([topic])
    sub.edam_operations.set([operation])
    raw = {
        "biotoolsID": "examplegenome",
        "name": "Example Genome Browser",
        "description": "Browse example genomes.",
        "homepage": "https://example.org/tool",
        "version": ["1.2"],
        "toolType": ["Web application", "Database portal"],
        "operatingSystem": ["Linux", "Mac"],
        "license": "MIT",
        "maturity": "Mature",
        "cost": "Free of charge",
        "topic": [
            {"uri": topic.uri, "term": topic.label},
            {"uri": "http://edamontology.org/topic_9999", "term": "Not in snapshot"},
        ],
        "function": [
            {
                "operation": [{"uri": operation.uri, "term": operation.label}],
                "input": [
                    {
                        "data": {
                            "uri": "http://edamontology.org/data_2044",
                            "term": "Sequence",
                        },
                        "format": [
                            {
                                "uri": "http://edamontology.org/format_1929",
                                "term": "FASTA",
                            }
                        ],
                    }
                ],
                "output": [
                    {
                        "data": {
                            "uri": "http://edamontology.org/data_0863",
                            "term": "Sequence alignment",
                        },
                        "format": [],
                    }
                ],
                "cmd": "",
                "note": "Example function",
            }
        ],
        "publication": [
            {"doi": "10.1000/example", "pmid": "12345678", "type": ["Primary"]}
        ],
        "documentation": [{"url": "https://example.org/docs", "type": ["General"]}],
        "download": [
            {"url": "https://example.org/dl", "type": "Source code", "version": "1.2"}
        ],
        "link": [{"url": "https://example.org/repo", "type": ["Repository"]}],
    }
    from apps.biotools.client import BioToolsClient
    from apps.biotools.sync import sync_tool

    with patch.object(
        BioToolsClient, "get_tool", lambda self, _id: BioToolsClient._parse_tool(raw)
    ):
        assert sync_tool("examplegenome", str(sub.pk)).ok
    record = sub.biotoolsrecord
    from apps.api.models import AdminAPIKey

    admin_plain = secrets.token_urlsafe(48)
    AdminAPIKey.objects.create(
        label="schema test",
        key_hash=hashlib.sha256(admin_plain.encode()).hexdigest(),
        scope="full",
        is_active=True,
    )
    from apps.licenses.models import SpdxLicense

    licence = SpdxLicense.objects.create(license_id="MIT", name="MIT License")
    sub.licenses.set([licence])
    ServiceSubmission.objects.filter(pk=sub.pk).update(
        primary_maturity_tag="mature", secondary_maturity_tags=["unstable"]
    )
    plain = ServiceSubmissionFactory(status="approved", service_center=centre)
    ServiceSubmission.objects.filter(pk=plain.pk).update(secondary_maturity_tags=None)
    plain.service_categories.set([category])
    plain.responsible_pis.set([pi])
    _, owner_plain = APIKeyFactory.create_with_plaintext(submission=sub)
    _, plain_owner = APIKeyFactory.create_with_plaintext(submission=plain)
    return {
        "sub": sub,
        "record": record,
        "topic": topic,
        "category": category,
        "centre": centre,
        "pi": pi,
        "admin": admin_plain,
        "owner": owner_plain,
        "plain": plain,
        "plain_owner": plain_owner,
    }


def _client(key=None, kind="AdminKey"):
    c = APIClient()
    if key:
        c.credentials(HTTP_AUTHORIZATION=f"{kind} {key}")
    return c


# ---------------------------------------------------------------------------
# Responses must validate
# ---------------------------------------------------------------------------

GET_CASES = [
    # (schema path, how to build the URL, which credentials)
    ("/api/v1/submissions/", lambda w: "/api/v1/submissions/", "admin"),
    (
        "/api/v1/submissions/{id}/",
        lambda w: f"/api/v1/submissions/{w['sub'].pk}/",
        "owner",
    ),
    (
        "/api/v1/submissions/{id}/",
        lambda w: f"/api/v1/submissions/{w['sub'].pk}/",
        "admin",
    ),
    ("/api/v1/biotools/", lambda w: "/api/v1/biotools/", "admin"),
    (
        "/api/v1/biotools/{id}/",
        lambda w: f"/api/v1/biotools/{w['record'].biotools_id}/",
        "admin",
    ),
    ("/api/v1/categories/", lambda w: "/api/v1/categories/", "admin"),
    (
        "/api/v1/categories/{id}/",
        lambda w: f"/api/v1/categories/{w['category'].pk}/",
        "admin",
    ),
    ("/api/v1/service-centers/", lambda w: "/api/v1/service-centers/", "admin"),
    (
        "/api/v1/service-centers/{id}/",
        lambda w: f"/api/v1/service-centers/{w['centre'].pk}/",
        "admin",
    ),
    ("/api/v1/pis/", lambda w: "/api/v1/pis/", "admin"),
    ("/api/v1/pis/{id}/", lambda w: f"/api/v1/pis/{w['pi'].pk}/", "admin"),
    (
        "/api/v1/submissions/{id}/",
        lambda w: f"/api/v1/submissions/{w['plain'].pk}/",
        "plain_owner",
    ),
    ("/api/v1/edam/", lambda w: "/api/v1/edam/", None),
    ("/api/v1/edam/{id}/", lambda w: "/api/v1/edam/topic_3070/", None),
    ("/api/v1/edam/{id}/", lambda w: f"/api/v1/edam/{w['topic'].accession}/", None),
]


@pytest.mark.parametrize(
    "path,url,auth",
    GET_CASES,
    ids=[f"{p}[{a or 'anonymous'}]" for p, _, a in GET_CASES],
)
def test_get_response_matches_schema(schema, world, path, url, auth):
    key = {
        "admin": (world["admin"], "AdminKey"),
        "owner": (world["owner"], "ApiKey"),
        "plain_owner": (world["plain_owner"], "ApiKey"),
    }.get(auth)
    resp = (_client(*key) if key else _client()).get(url(world))
    assert resp.status_code == 200, (url(world), resp.status_code, resp.content[:300])
    _assert_conforms(schema, "get", path, 200, resp.json())


@pytest.mark.parametrize("which,key", [("sub", "owner"), ("plain", "plain_owner")])
def test_patch_response_matches_schema(schema, world, which, key):
    resp = _client(world[key], "ApiKey").patch(
        f"/api/v1/submissions/{world[which].pk}/",
        {"service_name": "Renamed service"},
        format="json",
    )
    assert resp.status_code == 200, resp.content[:300]
    _assert_conforms(schema, "patch", "/api/v1/submissions/{id}/", 200, resp.json())


# ---------------------------------------------------------------------------
# Published operations, parameters and security
# ---------------------------------------------------------------------------


def _security(schema, method, path):
    return schema["paths"][path][method].get("security")


def test_detail_path_parameters_describe_the_real_lookup(schema):
    biotools = schema["paths"]["/api/v1/biotools/{id}/"]["get"]["parameters"]
    edam = schema["paths"]["/api/v1/edam/{id}/"]["get"]["parameters"]
    (bt,) = [p for p in biotools if p["name"] == "id"]
    (ed,) = [p for p in edam if p["name"] == "id"]
    assert bt["schema"] == {"type": "string"}, bt
    assert "bio.tools ID" in bt["description"]
    assert ed["schema"] == {"type": "string"}, ed
    assert "accession" in ed["description"]


def test_put_on_submissions_is_not_published(schema):
    assert "put" not in schema["paths"]["/api/v1/submissions/{id}/"]


@pytest.mark.parametrize(
    "method,path",
    [
        ("get", "/api/v1/submissions/"),
        ("get", "/api/v1/biotools/"),
        ("get", "/api/v1/categories/"),
        ("post", "/api/v1/categories/"),
        ("get", "/api/v1/service-centers/{id}/"),
        ("delete", "/api/v1/pis/{id}/"),
    ],
)
def test_admin_only_operations_list_only_the_admin_key(schema, method, path):
    assert _security(schema, method, path) == [{"AdminKey": []}]


@pytest.mark.parametrize("method", ["get", "patch"])
def test_submission_detail_accepts_owner_or_admin_key(schema, method):
    found = _security(schema, method, "/api/v1/submissions/{id}/")
    assert {"SubmissionApiKey": []} in found and {"AdminKey": []} in found


@pytest.mark.parametrize(
    "method,path",
    [
        ("post", "/api/v1/submissions/"),
        ("get", "/api/v1/edam/"),
        ("get", "/api/v1/edam/{id}/"),
        ("get", "/api/v1/biotools/{id}/"),
    ],
)
def test_public_operations_need_no_key(schema, method, path):
    found = _security(schema, method, path)
    assert found in (None, [], [{}]), found


def test_create_schema_requires_data_protection_consent(schema):
    component = schema["components"]["schemas"]["SubmissionCreate"]
    assert "data_protection_consent" in component["required"]
    patched = schema["components"]["schemas"]["PatchedSubmissionDetail"]
    assert "data_protection_consent" not in patched.get("required", [])


def _one_of_nodes(node):
    if isinstance(node, dict):
        if "oneOf" in node:
            yield node["oneOf"]
        for value in node.values():
            yield from _one_of_nodes(value)
    elif isinstance(node, list):
        for value in node:
            yield from _one_of_nodes(value)


def test_optional_strings_are_not_published_as_exclusive_alternatives(schema):
    """An optional URL or e-mail is "a formatted string or an empty string".
    Formats are not asserted by default in JSON Schema, so as oneOf both
    alternatives match an empty string and validating clients reject it."""
    empty = {"type": "string", "maxLength": 0}
    offending = [alts for alts in _one_of_nodes(schema) if empty in alts]
    assert not offending, f"{len(offending)} oneOf with an empty-string alternative"
