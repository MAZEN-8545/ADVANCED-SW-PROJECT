"""Catalog route registration and OpenAPI contract."""

CATALOG_OPERATIONS = {
    ("GET", "/catalog/billers"),
    ("POST", "/catalog/billers"),
    ("PATCH", "/catalog/billers/{biller_code}"),
    ("PUT", "/catalog/billers/{biller_code}/active"),
    ("POST", "/catalog/billers/{biller_code}/services"),
    ("PATCH", "/catalog/services/{service_public_id}"),
    ("PUT", "/catalog/services/{service_public_id}/active"),
    ("POST", "/catalog/services/{service_public_id}/fields"),
    ("PATCH", "/catalog/input-fields/{field_id}"),
    ("DELETE", "/catalog/input-fields/{field_id}"),
}

WRITE_OPERATIONS = {operation for operation in CATALOG_OPERATIONS if operation[0] != "GET"}


def _route_counts(client) -> dict[tuple[str, str], int]:
    counts: dict[tuple[str, str], int] = {}
    for route in client.app.routes:
        path = getattr(route, "path", None)
        methods = getattr(route, "methods", None)
        if path is None or methods is None:
            continue
        for method in methods:
            key = (method, path)
            counts[key] = counts.get(key, 0) + 1
    return counts


def _bearer_schemes(client) -> set[str]:
    schemes = client.get("/openapi.json").json()["components"]["securitySchemes"]
    return {
        name
        for name, scheme in schemes.items()
        if scheme.get("type") == "http" and scheme.get("scheme") == "bearer"
    }


def test_catalog_router_is_registered_exactly_once(api_env):
    client, _, _ = api_env
    counts = _route_counts(client)

    assert {operation: counts.get(operation) for operation in CATALOG_OPERATIONS} == {
        operation: 1 for operation in CATALOG_OPERATIONS
    }


def test_openapi_lists_every_catalog_operation(api_env):
    client, _, _ = api_env
    paths = client.get("/openapi.json").json()["paths"]

    for method, path in CATALOG_OPERATIONS:
        assert path in paths
        assert method.lower() in paths[path]


def test_public_read_has_no_security_requirement(api_env):
    client, _, _ = api_env
    operation = client.get("/openapi.json").json()["paths"]["/catalog/billers"]["get"]

    assert operation.get("security", []) == []


def test_every_write_operation_requires_bearer_authentication(api_env):
    client, _, _ = api_env
    paths = client.get("/openapi.json").json()["paths"]
    bearer = _bearer_schemes(client)
    assert bearer

    for method, path in WRITE_OPERATIONS:
        operation = paths[path][method.lower()]
        assert any(bearer & set(requirement) for requirement in operation["security"])


def test_write_operations_document_auth_and_conflict_failures(api_env):
    client, _, _ = api_env
    paths = client.get("/openapi.json").json()["paths"]

    for method, path in WRITE_OPERATIONS:
        responses = paths[path][method.lower()]["responses"]
        assert "401" in responses
        assert "403" in responses
        assert "422" in responses

    assert "409" in paths["/catalog/billers"]["post"]["responses"]
    assert "404" in paths["/catalog/billers/{biller_code}"]["patch"]["responses"]
    assert "409" in paths["/catalog/billers/{biller_code}/services"]["post"]["responses"]
    assert "409" in paths["/catalog/services/{service_public_id}/fields"]["post"]["responses"]
    assert "404" in paths["/catalog/input-fields/{field_id}"]["delete"]["responses"]


def test_openapi_request_and_response_models(api_env):
    client, _, _ = api_env
    paths = client.get("/openapi.json").json()["paths"]

    def schema_ref(operation: dict, status: str) -> str:
        return operation["responses"][status]["content"]["application/json"]["schema"]["$ref"]

    def body_ref(operation: dict) -> str:
        return operation["requestBody"]["content"]["application/json"]["schema"]["$ref"]

    create_biller = paths["/catalog/billers"]["post"]
    assert body_ref(create_biller).endswith("/BillerCreate")
    assert schema_ref(create_biller, "201").endswith("/BillerDetailResponse")

    update_biller = paths["/catalog/billers/{biller_code}"]["patch"]
    assert body_ref(update_biller).endswith("/BillerUpdate")

    active = paths["/catalog/billers/{biller_code}/active"]["put"]
    assert body_ref(active).endswith("/ActiveUpdate")

    create_service = paths["/catalog/billers/{biller_code}/services"]["post"]
    assert body_ref(create_service).endswith("/ServiceCreate")
    assert schema_ref(create_service, "201").endswith("/ServiceDetailResponse")

    update_service = paths["/catalog/services/{service_public_id}"]["patch"]
    assert body_ref(update_service).endswith("/ServiceUpdate")

    add_field = paths["/catalog/services/{service_public_id}/fields"]["post"]
    assert body_ref(add_field).endswith("/InputFieldCreate")
    assert schema_ref(add_field, "201").endswith("/InputFieldDetailResponse")

    update_field = paths["/catalog/input-fields/{field_id}"]["patch"]
    assert body_ref(update_field).endswith("/InputFieldUpdate")

    list_billers = paths["/catalog/billers"]["get"]
    items = list_billers["responses"]["200"]["content"]["application/json"]["schema"]["items"]
    assert items["$ref"].endswith("/BillerResponse")

    remove_field = paths["/catalog/input-fields/{field_id}"]["delete"]
    assert "204" in remove_field["responses"]
    assert "content" not in remove_field["responses"]["204"]


def test_openapi_never_accepts_actor_or_server_managed_fields(api_env):
    client, _, _ = api_env
    schemas = client.get("/openapi.json").json()["components"]["schemas"]

    for name in ("BillerCreate", "BillerUpdate", "ServiceCreate", "ServiceUpdate"):
        properties = schemas[name]["properties"]
        assert "actor_id" not in properties
        assert "actor_role" not in properties
        assert "id" not in properties
        assert "created_at" not in properties
        assert "updated_at" not in properties

    assert "active" not in schemas["BillerCreate"]["properties"]
    assert "active" not in schemas["ServiceCreate"]["properties"]
    assert {
        "code",
        "name",
        "category",
    } <= set(schemas["BillerCreate"]["properties"])
    assert {
        "public_id",
        "name",
        "identifier_field",
        "min_amount",
        "max_amount",
        "customer_sets_amount",
    } <= set(schemas["ServiceCreate"]["properties"])


def test_existing_account_and_payment_routes_remain_registered(api_env):
    client, _, _ = api_env
    paths = client.get("/openapi.json").json()["paths"]

    assert "/accounts/customers" in paths
    assert "/wallet/balance" in paths
    assert "/api/payments" in paths
    assert "/api/payments/inquiries" in paths
