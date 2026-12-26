"""
drf-spectacular authentication extensions
==========================================
Registers OpenAPI 3.0 security scheme definitions for both custom
authentication backends so Swagger UI shows the Authorize button.

These are auto-loaded via ApiConfig.ready() in apps.py.
"""

from drf_spectacular.extensions import OpenApiAuthenticationExtension


class AdminAPIKeyAuthenticationExtension(OpenApiAuthenticationExtension):
    """
    Maps AdminAPIKeyAuthentication → the "AdminKey" OpenAPI security scheme.
    Appears in Swagger UI as an apiKey header field pre-labelled AdminKey.
    """

    target_class = "apps.api.authentication.AdminAPIKeyAuthentication"
    name = "AdminKey"

    def get_security_definition(self, auto_schema):
        return {
            "type": "apiKey",
            "in": "header",
            "name": "Authorization",
            "description": (
                "Admin API key with **read** or **full** scope.  "
                "Create one in the Django admin under **API → Admin API Keys**.\n\n"
                "Enter the value as:\n```\nAdminKey <your-key>\n```"
            ),
        }


class SubmissionAPIKeyAuthenticationExtension(OpenApiAuthenticationExtension):
    """
    Maps SubmissionAPIKeyAuthentication → the "SubmissionApiKey" OpenAPI security scheme.
    Appears in Swagger UI as an apiKey header field pre-labelled ApiKey.
    """

    target_class = "apps.api.authentication.SubmissionAPIKeyAuthentication"
    name = "SubmissionApiKey"

    def get_security_definition(self, auto_schema):
        return {
            "type": "apiKey",
            "in": "header",
            "name": "Authorization",
            "description": (
                "Submission API key issued once when a service is registered.  "
                "Scopes: **read** (GET only) or **write** (GET + PATCH).\n\n"
                "Enter the value as:\n```\nApiKey <your-key>\n```"
            ),
        }


def mark_create_consent_required(result, generator, request, public):
    """Mark ``data_protection_consent`` as required in the create schema.

    The create serializer rejects a registration without consent in its
    ``validate()`` (so that all validation errors are reported together), which
    drf-spectacular cannot see. The field is write-only, so in OpenAPI terms
    "required" applies to requests only.
    """
    component = result.get("components", {}).get("schemas", {}).get("SubmissionCreate")
    if component and "data_protection_consent" in component.get("properties", {}):
        required = component.setdefault("required", [])
        if "data_protection_consent" not in required:
            required.append("data_protection_consent")
    return result


_EMPTY_STRING = {"type": "string", "maxLength": 0}


def publish_optional_strings_as_any_of(result, generator, request, public):
    """Publish "formatted string or empty string" alternatives as ``anyOf``.

    drf-spectacular describes an optional URL or e-mail field as ``oneOf`` a
    formatted string and an empty string. JSON Schema treats ``format`` as an
    annotation by default, so an empty string matches both alternatives and a
    client validating responses would reject it. ``anyOf`` allows the same
    values without that conflict.
    """

    def walk(node):
        if isinstance(node, dict):
            alternatives = node.get("oneOf")
            if isinstance(alternatives, list) and _EMPTY_STRING in alternatives:
                node["anyOf"] = node.pop("oneOf")
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(result)
    return result
