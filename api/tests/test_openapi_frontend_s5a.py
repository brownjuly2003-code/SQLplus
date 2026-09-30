"""S5a consumers need typed OpenAPI bodies without automatic HTTP validation."""

from __future__ import annotations

import pytest

from sqlplus.app import JSON_MEDIA_TYPE, create_app


@pytest.mark.parametrize(
    ("path", "method", "name"),
    [
        ("/api/v1/auth/login", "post", "AuthSession"),
        ("/api/v1/auth/me", "get", "UserSelf"),
        ("/api/v1/auth/csrf", "get", "CsrfToken"),
        ("/api/v1/auth/password", "put", "AuthSession"),
        ("/api/v1/reports", "get", "ReportPage"),
        ("/api/v1/reports/{slug}", "get", "ReportView"),
    ],
)
def test_frontend_success_responses_have_named_schemas(
    path: str, method: str, name: str
) -> None:
    document = create_app().openapi()
    operation = document["paths"][path][method]
    schema = operation["responses"]["200"]["content"][JSON_MEDIA_TYPE]["schema"]
    assert schema == {"$ref": f"#/components/schemas/{name}"}
    assert name in document["components"]["schemas"]
    assert "422" not in operation["responses"]


def test_frontend_identity_and_catalog_keep_wire_ids_and_capabilities() -> None:
    schemas = create_app().openapi()["components"]["schemas"]
    user = schemas["UserSelf"]
    assert set(user["required"]) == {"user_id", "login", "display_name", "role"}
    assert user["properties"]["user_id"]["type"] == "string"
    assert set(user["properties"]["role"]["enum"]) == {"viewer", "author", "admin"}
    session = schemas["AuthSession"]
    assert set(session["required"]) == {
        "user",
        "csrf_token",
        "session_expires_at",
        "idle_expires_at",
    }
    card = schemas["ReportCard"]
    assert card["properties"]["report_id"]["type"] == "string"
    assert card["properties"]["owner_id"]["type"] == "string"
    assert set(card["properties"]["status"]["enum"]) == {
        "published",
        "draft",
        "retired",
    }
    capabilities = schemas["ReportCapabilities"]
    assert set(capabilities["required"]) == {
        "can_view",
        "can_view_pii",
        "can_export",
        "can_edit",
        "can_publish",
        "can_manage_acl",
    }
    assert all(
        value["type"] == "boolean" for value in capabilities["properties"].values()
    )
    page = schemas["ReportPage"]
    assert set(page["required"]) == {"items", "next_cursor"}
    assert page["properties"]["items"]["items"] == {
        "$ref": "#/components/schemas/ReportCard"
    }


@pytest.mark.parametrize(
    ("path", "method", "required"),
    [
        ("/api/v1/auth/login", "post", {"login", "password"}),
        ("/api/v1/auth/password", "put", {"current_password", "new_password"}),
        ("/api/v1/auth/password/reset", "post", {"token", "new_password"}),
    ],
)
def test_frontend_auth_request_bodies_describe_the_strict_contract(
    path: str, method: str, required: set[str]
) -> None:
    operation = create_app().openapi()["paths"][path][method]
    body = operation["requestBody"]
    assert body["required"] is True
    schema = body["content"]["application/json"]["schema"]
    assert set(schema["required"]) == required
    assert set(schema["properties"]) == required
    assert schema["additionalProperties"] is False
    assert "422" not in operation["responses"]
