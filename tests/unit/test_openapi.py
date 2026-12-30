"""Tests for APIWrapper class."""

from __future__ import annotations

import codecs
import json
import logging
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import requests
from tenacity import RetryError

from pynetappfoundry.clients.openapi import (
    APIWrapper,
    PaginationLimitError,
    ResponseValidationError,
    ontap_next_page_extractor,
)
from pynetappfoundry.core.models import PaginationConfig, RetryConfig, ValidationConfig


@pytest.fixture
def sample_openapi_spec() -> dict[str, Any]:
    """Sample OpenAPI specification for testing."""
    return {
        "swagger": "2.0",
        "basePath": "/api/v1",
        "paths": {
            "/users": {
                "get": {
                    "summary": "List users",
                    "description": "Get a list of all users",
                    "parameters": [
                        {
                            "name": "limit",
                            "in": "query",
                            "type": "integer",
                            "required": False,
                            "description": "Maximum number of results",
                        },
                        {
                            "name": "status",
                            "in": "query",
                            "type": "string",
                            "required": False,
                            "schema": {"type": "string", "enum": ["active", "inactive"]},
                        },
                    ],
                },
                "post": {
                    "summary": "Create user",
                    "requestBody": {
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["name"],
                                    "properties": {
                                        "name": {"type": "string", "description": "User name"},
                                        "email": {"type": "string", "description": "User email"},
                                        "age": {"type": "integer"},
                                        "active": {"type": "boolean"},
                                    },
                                }
                            }
                        }
                    },
                },
            },
            "/users/{id}": {
                "get": {
                    "summary": "Get user by ID",
                    "parameters": [
                        {"name": "id", "in": "path", "type": "string", "required": True}
                    ],
                },
                "delete": {"summary": "Delete user"},
            },
            "/items": {
                "get": {
                    "summary": "List items",
                },
            },
        },
        "definitions": {
            "User": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "name": {"type": "string"},
                },
            },
            "ItemList": {
                "type": "array",
                "items": {"$ref": "#/definitions/Item"},
            },
            "Item": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "value": {"type": "number"},
                },
            },
        },
    }


@pytest.fixture
def spec_file(tmp_path: Path, sample_openapi_spec: dict[str, Any]) -> Path:
    """Create a temporary spec file."""
    spec_path = tmp_path / "api_spec.json"
    spec_path.write_text(json.dumps(sample_openapi_spec))
    return spec_path


@pytest.fixture
def api_wrapper(spec_file: Path) -> APIWrapper:
    """Create an APIWrapper instance."""
    return APIWrapper(
        api_json_file=str(spec_file),
        base_url="https://api.example.com",
        timeout=10.0,
    )


class TestAPIWrapperInit:
    """Tests for APIWrapper initialization."""

    def test_loads_spec(self, api_wrapper: APIWrapper) -> None:
        """Test that the spec is loaded correctly."""
        assert "paths" in api_wrapper.api_spec
        assert "/users" in api_wrapper.api_spec["paths"]

    def test_log_prefix_with_name(self, spec_file: Path) -> None:
        """Test log_prefix format when name is provided."""
        wrapper = APIWrapper(
            api_json_file=str(spec_file),
            base_url="https://api.example.com",
            name="cluster1",
        )
        assert wrapper.log_prefix == "[cluster1:api]"
        assert wrapper.name == "cluster1"

    def test_log_prefix_without_name(self, api_wrapper: APIWrapper) -> None:
        """Test log_prefix format when name is not provided."""
        assert api_wrapper.log_prefix == "[api]"
        assert api_wrapper.name == ""

    def test_log_prefix_with_special_characters(self, spec_file: Path) -> None:
        """Test log_prefix with special characters in name."""
        wrapper = APIWrapper(
            api_json_file=str(spec_file),
            base_url="https://api.example.com",
            name="cluster-prod-01",
        )
        assert wrapper.log_prefix == "[cluster-prod-01:api]"

    def test_uses_base_path_from_spec(self, api_wrapper: APIWrapper) -> None:
        """Test that basePath is extracted from spec."""
        assert api_wrapper.base_api_path == "/api/v1"

    def test_custom_base_path_overrides_spec(self, spec_file: Path) -> None:
        """Test that custom base_api_path overrides spec."""
        wrapper = APIWrapper(
            api_json_file=str(spec_file),
            base_url="https://api.example.com",
            base_api_path="/custom/path",
        )
        assert wrapper.base_api_path == "/custom/path"

    def test_default_headers(self, api_wrapper: APIWrapper) -> None:
        """Test that default headers are set."""
        assert api_wrapper.session.headers["Content-Type"] == "application/json"

    def test_auth_header(self, spec_file: Path) -> None:
        """Test that auth headers are included."""
        wrapper = APIWrapper(
            api_json_file=str(spec_file),
            base_url="https://api.example.com",
            auth_header={"Authorization": "Bearer token123"},
        )
        assert wrapper.session.headers["Authorization"] == "Bearer token123"

    def test_connection_pool_configured(self, api_wrapper: APIWrapper) -> None:
        """Test that connection pool is configured for parallel requests."""
        # Get the adapter mounted for https://
        adapter = api_wrapper.session.get_adapter("https://example.com")
        # Verify pool is configured with increased size (stored as private attrs)
        assert adapter._pool_connections == 20  # type: ignore[attr-defined]
        assert adapter._pool_maxsize == 20  # type: ignore[attr-defined]


class TestReferenceResolution:
    """Tests for $ref resolution."""

    def test_resolve_simple_ref(self, api_wrapper: APIWrapper) -> None:
        """Test resolving a simple $ref."""
        resolved = api_wrapper._resolve_ref("#/definitions/User")
        assert resolved["type"] == "object"
        assert "id" in resolved["properties"]
        assert "name" in resolved["properties"]

    def test_resolve_nested_ref(self, api_wrapper: APIWrapper) -> None:
        """Test resolving nested $refs."""
        schema = {"items": {"$ref": "#/definitions/User"}}
        resolved = api_wrapper._resolve_refs(schema)
        assert resolved["items"]["type"] == "object"

    def test_resolve_array_with_refs(self, api_wrapper: APIWrapper) -> None:
        """Test resolving refs in arrays."""
        schema = [{"$ref": "#/definitions/User"}, {"$ref": "#/definitions/Item"}]
        resolved = api_wrapper._resolve_refs(schema)
        assert len(resolved) == 2
        assert resolved[0]["type"] == "object"
        assert "id" in resolved[0]["properties"]

    def test_resolve_non_ref_passthrough(self, api_wrapper: APIWrapper) -> None:
        """Test that non-ref schemas pass through unchanged."""
        schema = {"type": "string", "maxLength": 100}
        resolved = api_wrapper._resolve_refs(schema)
        assert resolved == schema

    def test_resolve_invalid_ref_returns_empty(self, api_wrapper: APIWrapper) -> None:
        """Test that invalid ref format returns empty dict."""
        resolved = api_wrapper._resolve_ref("definitions/User")  # Missing #
        assert resolved == {}


class TestPathFormatting:
    """Tests for path formatting."""

    def test_format_path_with_params(self, api_wrapper: APIWrapper) -> None:
        """Test path formatting with path parameters."""
        path = api_wrapper._format_path("/users/{id}", {"id": "123"})
        assert path == "/api/v1/users/123"

    def test_format_path_multiple_params(self, api_wrapper: APIWrapper) -> None:
        """Test path formatting with multiple parameters."""
        # Manually test with a template that has multiple params
        path = api_wrapper._format_path("/orgs/{org}/users/{id}", {"org": "acme", "id": "456"})
        assert path == "/api/v1/orgs/acme/users/456"

    def test_format_path_no_params(self, api_wrapper: APIWrapper) -> None:
        """Test path formatting without parameters."""
        path = api_wrapper._format_path("/users", None)
        assert path == "/api/v1/users"

    def test_format_path_double_braces(self, api_wrapper: APIWrapper) -> None:
        """Test path formatting replaces a double-brace placeholder entirely.

        The double-brace form is replaced before the single-brace form, so
        {{user_id}} becomes 789 with no leftover braces.
        """
        path = api_wrapper._format_path("/users/{{user_id}}", {"user_id": "789"})
        assert path == "/api/v1/users/789"

    def test_format_path_single_braces(self, api_wrapper: APIWrapper) -> None:
        """Test a single-brace placeholder is still replaced."""
        path = api_wrapper._format_path("/users/{user_id}", {"user_id": "789"})
        assert path == "/api/v1/users/789"

    def test_format_path_mixed_brace_styles(self, api_wrapper: APIWrapper) -> None:
        """Test one path holding the same parameter in both brace styles."""
        path = api_wrapper._format_path("/a/{{id}}/b/{id}", {"id": "7"})
        assert path == "/api/v1/a/7/b/7"

    def test_format_path_multiple_params_both_styles(self, api_wrapper: APIWrapper) -> None:
        """Test several parameters, each written in a different brace style."""
        path = api_wrapper._format_path(
            "/orgs/{{org}}/users/{id}/keys/{{key}}",
            {"org": "acme", "id": "456", "key": "k1"},
        )
        assert path == "/api/v1/orgs/acme/users/456/keys/k1"


class TestParameterExtraction:
    """Tests for parameter extraction."""

    def test_extract_query_params(self, api_wrapper: APIWrapper) -> None:
        """Test extracting query parameters."""
        path_params, query_params = api_wrapper._extract_parameters("/users", "GET")
        assert len(path_params) == 0
        assert len(query_params) == 2
        assert any(p["name"] == "limit" for p in query_params)
        assert any(p["name"] == "status" for p in query_params)

    def test_extract_path_params(self, api_wrapper: APIWrapper) -> None:
        """Test extracting path parameters."""
        path_params, _ = api_wrapper._extract_parameters("/users/{id}", "GET")
        assert len(path_params) == 1
        assert path_params[0]["name"] == "id"


class TestBodyValidation:
    """Tests for request body validation."""

    def test_validate_body_valid(self, api_wrapper: APIWrapper) -> None:
        """Test validation passes for valid body."""
        result = api_wrapper.validate_body(
            "/users", "POST", {"name": "John", "email": "john@example.com"}
        )
        assert result is True

    def test_validate_body_missing_required(self, api_wrapper: APIWrapper) -> None:
        """Test validation fails for missing required field."""
        result = api_wrapper.validate_body(
            "/users",
            "POST",
            {"email": "john@example.com"},  # Missing 'name'
        )
        assert result is False

    def test_validate_body_none_returns_true(self, api_wrapper: APIWrapper) -> None:
        """Test validation returns True when body is None."""
        result = api_wrapper.validate_body("/users", "GET", None)
        assert result is True

    def test_validate_body_no_schema_returns_true(self, api_wrapper: APIWrapper) -> None:
        """Test validation returns True when no schema exists."""
        result = api_wrapper.validate_body("/items", "GET", {"any": "data"})
        assert result is True


class TestListEndpoints:
    """Tests for endpoint listing."""

    def test_list_endpoints_returns_all(self, api_wrapper: APIWrapper) -> None:
        """Test listing all endpoints."""
        endpoints = api_wrapper.list_endpoints()
        paths = [e[0] for e in endpoints]
        assert "/users" in paths
        assert "/users/{id}" in paths
        assert "/items" in paths

    def test_list_endpoints_includes_methods(self, api_wrapper: APIWrapper) -> None:
        """Test that methods are included."""
        endpoints = api_wrapper.list_endpoints()
        user_endpoints = [e for e in endpoints if e[0] == "/users"]
        methods = [e[1] for e in user_endpoints]
        assert "GET" in methods
        assert "POST" in methods

    def test_list_endpoints_includes_summary(self, api_wrapper: APIWrapper) -> None:
        """Test that summaries are included."""
        endpoints = api_wrapper.list_endpoints()
        get_users = next(e for e in endpoints if e[0] == "/users" and e[1] == "GET")
        assert get_users[2] == "List users"


class TestSuggestParameters:
    """Tests for parameter suggestion."""

    def test_suggest_parameters_structure(self, api_wrapper: APIWrapper) -> None:
        """Test suggest_parameters returns expected structure."""
        suggestion = api_wrapper.suggest_parameters("/users", "GET")
        assert "path" in suggestion
        assert "method" in suggestion
        assert "summary" in suggestion
        assert "path_params" in suggestion
        assert "query_params" in suggestion
        assert "headers" in suggestion
        assert "body_sample" in suggestion

    def test_suggest_parameters_query_details(self, api_wrapper: APIWrapper) -> None:
        """Test query parameter details."""
        suggestion = api_wrapper.suggest_parameters("/users", "GET")
        query_params = suggestion["query_params"]
        limit_param = next(p for p in query_params if p["name"] == "limit")
        assert limit_param["in"] == "query"
        assert limit_param["required"] is False


class TestBuildSampleFromSchema:
    """Tests for sample generation."""

    def test_build_sample_object(self, api_wrapper: APIWrapper) -> None:
        """Test building sample from object schema."""
        schema = {
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "count": {"type": "integer"},
            },
        }
        sample = api_wrapper._build_sample_from_schema(schema)
        assert sample["name"] == "<name>"
        assert sample["count"] == 0

    def test_build_sample_with_enum(self, api_wrapper: APIWrapper) -> None:
        """Test building sample uses first enum value."""
        schema = {
            "type": "object",
            "properties": {"status": {"type": "string", "enum": ["active", "inactive"]}},
        }
        sample = api_wrapper._build_sample_from_schema(schema)
        assert sample["status"] == "active"

    def test_build_sample_array(self, api_wrapper: APIWrapper) -> None:
        """Test building sample from array schema."""
        schema = {"type": "array", "items": {"type": "string"}}
        sample = api_wrapper._build_sample_from_schema(schema)
        assert isinstance(sample, list)
        assert sample[0] == "<string>"


class TestCallEndpoint:
    """Tests for HTTP request making."""

    def test_call_endpoint_builds_url(self, api_wrapper: APIWrapper) -> None:
        """Test that call_endpoint builds correct URL."""
        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = {"data": []}
            mock_request.return_value = mock_response

            api_wrapper.call_endpoint("/users", "GET")

            call_args = mock_request.call_args
            assert call_args[0][0] == "GET"
            assert call_args[0][1] == "https://api.example.com/api/v1/users"

    def test_call_endpoint_with_query_params(self, api_wrapper: APIWrapper) -> None:
        """Test that query params are appended to URL."""
        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = {"data": []}
            mock_request.return_value = mock_response

            api_wrapper.call_endpoint("/users", "GET", query_params={"limit": 10})

            call_args = mock_request.call_args
            assert "limit=10" in call_args[0][1]

    def test_call_endpoint_with_path_params(self, api_wrapper: APIWrapper) -> None:
        """Test that path params are substituted."""
        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = {"id": "123"}
            mock_request.return_value = mock_response

            api_wrapper.call_endpoint("/users/{id}", "GET", path_params={"id": "123"})

            call_args = mock_request.call_args
            assert "/users/123" in call_args[0][1]

    def test_call_endpoint_with_body(self, api_wrapper: APIWrapper) -> None:
        """Test that body is sent correctly."""
        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_response = MagicMock()
            mock_response.status_code = 201
            mock_response.json.return_value = {"id": "new"}
            mock_request.return_value = mock_response

            body = {"name": "John"}
            api_wrapper.call_endpoint("/users", "POST", body=body)

            call_args = mock_request.call_args
            assert call_args[1]["json"] == body

    def test_call_endpoint_invalid_body_raises(self, api_wrapper: APIWrapper) -> None:
        """Test that invalid body raises ValueError."""
        with pytest.raises(ValueError, match="validation failed"):
            api_wrapper.call_endpoint("/users", "POST", body={"invalid": "data"})

    def test_call_endpoint_returns_json(self, api_wrapper: APIWrapper) -> None:
        """Test that JSON response is returned."""
        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = {"users": []}
            mock_request.return_value = mock_response

            result = api_wrapper.call_endpoint("/users", "GET")

            assert result == {"users": []}

    def test_call_endpoint_returns_text_on_json_error(self, api_wrapper: APIWrapper) -> None:
        """Test that text is returned when JSON parsing fails."""
        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.text = "plain text response"
            mock_response.json.side_effect = ValueError("No JSON")
            mock_request.return_value = mock_response

            result = api_wrapper.call_endpoint("/users", "GET")

            assert result == "plain text response"

    def test_call_endpoint_raises_on_http_error(self, api_wrapper: APIWrapper) -> None:
        """Test that HTTP errors are raised."""
        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_response = MagicMock()
            mock_response.status_code = 404
            mock_response.raise_for_status.side_effect = requests.HTTPError("Not Found")
            mock_request.return_value = mock_response

            with pytest.raises(requests.HTTPError):
                api_wrapper.call_endpoint("/users/{id}", "GET", path_params={"id": "999"})

    def test_call_endpoint_uses_verify_ssl_default(self, api_wrapper: APIWrapper) -> None:
        """Test that SSL verification is enabled by default."""
        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = {}
            mock_request.return_value = mock_response

            api_wrapper.call_endpoint("/users", "GET")

            call_args = mock_request.call_args
            # SSL verification is now enabled by default for security
            assert call_args[1]["verify"] is True

    def test_call_endpoint_verify_ssl_configurable(self, spec_file: Path) -> None:
        """Test that SSL verification can be disabled when needed."""
        wrapper = APIWrapper(
            api_json_file=str(spec_file),
            base_url="https://api.example.com",
            verify_ssl=False,
        )
        with patch.object(wrapper.session, "request") as mock_request:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = {}
            mock_request.return_value = mock_response

            wrapper.call_endpoint("/items", "GET")

            call_args = mock_request.call_args
            assert call_args[1]["verify"] is False

    def test_call_endpoint_uses_timeout(self, api_wrapper: APIWrapper) -> None:
        """Test that timeout is used."""
        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_response = MagicMock()
            mock_response.status_code = 200
            mock_response.json.return_value = {}
            mock_request.return_value = mock_response

            api_wrapper.call_endpoint("/users", "GET")

            call_args = mock_request.call_args
            assert call_args[1]["timeout"] == 10.0  # from fixture


class TestGetRequestSchemaForEndpoint:
    """Tests for schema retrieval."""

    def test_get_schema_human_readable(self, api_wrapper: APIWrapper) -> None:
        """Test human-readable schema format."""
        result = api_wrapper.get_request_schema_for_endpoint("/users", "POST")
        assert result is not None
        assert isinstance(result, dict)
        assert "fields" in result
        assert "sample" in result
        fields = result["fields"]
        assert isinstance(fields, dict)
        assert "name" in fields

    def test_get_schema_raw(self, api_wrapper: APIWrapper) -> None:
        """Test raw schema format."""
        result = api_wrapper.get_request_schema_for_endpoint("/users", "POST", human_readable=False)
        assert result is not None
        assert "properties" in result

    def test_get_schema_none_when_no_body(self, api_wrapper: APIWrapper) -> None:
        """Test None returned when no request body."""
        result = api_wrapper.get_request_schema_for_endpoint("/users", "GET")
        assert result is None


class TestRetryConfig:
    """Tests for RetryConfig model."""

    def test_default_values(self) -> None:
        """Test default configuration values."""
        config = RetryConfig()
        assert config.enabled is True
        assert config.max_attempts == 3
        assert config.initial_wait == 1.0
        assert config.max_wait == 60.0
        assert config.exponential_base == 2
        assert config.retryable_status_codes == [429, 500, 502, 503, 504]
        assert config.retry_on_connection_error is True

    def test_custom_values(self) -> None:
        """Test custom configuration values."""
        config = RetryConfig(
            enabled=False,
            max_attempts=5,
            initial_wait=0.5,
            max_wait=30.0,
            exponential_base=3,
            retryable_status_codes=[500, 503],
            retry_on_connection_error=False,
        )
        assert config.enabled is False
        assert config.max_attempts == 5
        assert config.initial_wait == 0.5
        assert config.max_wait == 30.0
        assert config.exponential_base == 3
        assert config.retryable_status_codes == [500, 503]
        assert config.retry_on_connection_error is False

    def test_max_attempts_bounds(self) -> None:
        """Test max_attempts validation bounds."""
        with pytest.raises(ValueError):
            RetryConfig(max_attempts=0)  # below minimum
        with pytest.raises(ValueError):
            RetryConfig(max_attempts=11)  # above maximum

    def test_initial_wait_minimum(self) -> None:
        """Test initial_wait validation minimum."""
        with pytest.raises(ValueError):
            RetryConfig(initial_wait=0.05)  # below 0.1

    def test_max_wait_minimum(self) -> None:
        """Test max_wait validation minimum."""
        with pytest.raises(ValueError):
            RetryConfig(max_wait=0.5)  # below 1.0

    def test_exponential_base_minimum(self) -> None:
        """Test exponential_base validation minimum."""
        with pytest.raises(ValueError):
            RetryConfig(exponential_base=1)  # below 2


class TestValidationConfig:
    """Tests for ValidationConfig model."""

    def test_default_values(self) -> None:
        """Test default configuration values."""
        config = ValidationConfig()
        assert config.enabled is False
        assert config.strict is False
        assert config.validate_success_only is True

    def test_custom_values(self) -> None:
        """Test custom configuration values."""
        config = ValidationConfig(
            enabled=True,
            strict=True,
            validate_success_only=False,
        )
        assert config.enabled is True
        assert config.strict is True
        assert config.validate_success_only is False


class TestResponseValidation:
    """Tests for response validation."""

    @pytest.fixture
    def spec_with_response_schema(self, tmp_path: Path) -> Path:
        """Create a spec with response schemas."""
        spec = {
            "swagger": "2.0",
            "basePath": "/api/v1",
            "paths": {
                "/users": {
                    "get": {
                        "summary": "List users",
                        "responses": {
                            "200": {
                                "content": {
                                    "application/json": {
                                        "schema": {
                                            "type": "object",
                                            "required": ["users"],
                                            "properties": {
                                                "users": {
                                                    "type": "array",
                                                    "items": {"type": "object"},
                                                },
                                                "count": {"type": "integer"},
                                            },
                                        }
                                    }
                                }
                            },
                            "default": {
                                "content": {
                                    "application/json": {
                                        "schema": {
                                            "type": "object",
                                            "properties": {"error": {"type": "string"}},
                                        }
                                    }
                                }
                            },
                        },
                    },
                },
            },
        }
        spec_path = tmp_path / "spec_with_response.json"
        spec_path.write_text(json.dumps(spec))
        return spec_path

    @pytest.fixture
    def wrapper_with_response_schema(self, spec_with_response_schema: Path) -> APIWrapper:
        """Create wrapper with response schema spec."""
        return APIWrapper(
            api_json_file=str(spec_with_response_schema),
            base_url="https://api.example.com",
            validation_config=ValidationConfig(enabled=True),
        )

    def test_validate_response_valid_data(self, wrapper_with_response_schema: APIWrapper) -> None:
        """Test validation passes for valid response data."""
        result = wrapper_with_response_schema.validate_response(
            "/users", "GET", 200, {"users": [], "count": 0}
        )
        assert result is True

    def test_validate_response_invalid_data_warning(
        self, wrapper_with_response_schema: APIWrapper
    ) -> None:
        """Test validation fails with warning for invalid data (non-strict)."""
        result = wrapper_with_response_schema.validate_response(
            "/users",
            "GET",
            200,
            {"invalid": "data"},  # missing required 'users'
        )
        assert result is False

    def test_validate_response_invalid_data_strict(self, spec_with_response_schema: Path) -> None:
        """Test validation raises exception for invalid data in strict mode."""
        wrapper = APIWrapper(
            api_json_file=str(spec_with_response_schema),
            base_url="https://api.example.com",
            validation_config=ValidationConfig(enabled=True, strict=True),
        )
        with pytest.raises(ResponseValidationError) as exc_info:
            wrapper.validate_response("/users", "GET", 200, {"invalid": "data"})
        assert exc_info.value.status_code == 200
        assert exc_info.value.method == "GET"
        assert exc_info.value.path_template == "/users"

    def test_validate_response_disabled(self, spec_with_response_schema: Path) -> None:
        """Test validation skipped when disabled."""
        wrapper = APIWrapper(
            api_json_file=str(spec_with_response_schema),
            base_url="https://api.example.com",
            validation_config=ValidationConfig(enabled=False),
        )
        result = wrapper.validate_response("/users", "GET", 200, {"invalid": "data"})
        assert result is True  # Skipped, returns True

    def test_validate_response_success_only(self, wrapper_with_response_schema: APIWrapper) -> None:
        """Test validation skips non-2xx when validate_success_only is True."""
        # 404 response should not be validated with validate_success_only=True (default)
        result = wrapper_with_response_schema.validate_response(
            "/users", "GET", 404, {"any": "data"}
        )
        assert result is True

    def test_validate_response_all_status_codes(self, spec_with_response_schema: Path) -> None:
        """Test validation applies to all status codes when validate_success_only=False."""
        wrapper = APIWrapper(
            api_json_file=str(spec_with_response_schema),
            base_url="https://api.example.com",
            validation_config=ValidationConfig(enabled=True, validate_success_only=False),
        )
        # Uses "default" schema for non-200 responses
        result = wrapper.validate_response("/users", "GET", 404, {"error": "not found"})
        assert result is True

    def test_validate_response_no_schema(self, api_wrapper: APIWrapper) -> None:
        """Test validation passes when no schema defined."""
        result = api_wrapper.validate_response("/items", "GET", 200, {"any": "data"})
        assert result is True

    def test_get_response_schema_exact_status(
        self, wrapper_with_response_schema: APIWrapper
    ) -> None:
        """Test getting response schema by exact status code."""
        schema = wrapper_with_response_schema._get_response_schema("/users", "GET", 200)
        assert schema is not None
        assert "properties" in schema
        assert "users" in schema["properties"]

    def test_get_response_schema_default(self, wrapper_with_response_schema: APIWrapper) -> None:
        """Test getting default response schema."""
        schema = wrapper_with_response_schema._get_response_schema("/users", "GET", 500)
        assert schema is not None
        assert "properties" in schema
        assert "error" in schema["properties"]


class TestRetryLogic:
    """Tests for retry logic."""

    def test_retry_on_503(self, spec_file: Path) -> None:
        """Test retry on 503 status code."""
        wrapper = APIWrapper(
            api_json_file=str(spec_file),
            base_url="https://api.example.com",
            retry_config=RetryConfig(max_attempts=3, initial_wait=0.1, max_wait=1.0),
        )
        with patch.object(wrapper.session, "request") as mock_request:
            # First two calls return 503, third succeeds
            mock_503 = MagicMock()
            mock_503.status_code = 503

            mock_200 = MagicMock()
            mock_200.status_code = 200
            mock_200.json.return_value = {"users": []}

            mock_request.side_effect = [mock_503, mock_503, mock_200]

            result = wrapper.call_endpoint("/users", "GET")

            assert result == {"users": []}
            assert mock_request.call_count == 3

    def test_retry_exhausted_on_status_raises_http_error(self, spec_file: Path) -> None:
        """A retryable status that survives every retry surfaces as HTTPError."""
        wrapper = APIWrapper(
            api_json_file=str(spec_file),
            base_url="https://api.example.com",
            retry_config=RetryConfig(max_attempts=2, initial_wait=0.1, max_wait=1.0),
        )
        with patch.object(wrapper.session, "request") as mock_request:
            mock_503 = MagicMock()
            mock_503.status_code = 503
            mock_503.raise_for_status.side_effect = requests.HTTPError("503 Server Error")

            mock_request.return_value = mock_503

            with pytest.raises(requests.HTTPError) as exc_info:
                wrapper.call_endpoint("/users", "GET")

            assert not isinstance(exc_info.value, RetryError)
            # Should have tried max_attempts times
            assert mock_request.call_count == 2

    def test_retry_exhausted_returns_last_response(self, spec_file: Path) -> None:
        """The retry wrapper returns the last response when retries run out."""
        wrapper = APIWrapper(
            api_json_file=str(spec_file),
            base_url="https://api.example.com",
            retry_config=RetryConfig(max_attempts=2, initial_wait=0.1, max_wait=1.0),
        )
        first, last = MagicMock(), MagicMock()
        first.status_code = last.status_code = 503
        with patch.object(wrapper.session, "request", side_effect=[first, last]):
            result = wrapper._execute_request_with_retry(
                "GET", "https://api.example.com/users", None, {}
            )

        assert result is last

    def test_retry_exhausted_on_connection_error_reraises_original(self, spec_file: Path) -> None:
        """A connection error that survives every retry is re-raised unchanged."""
        wrapper = APIWrapper(
            api_json_file=str(spec_file),
            base_url="https://api.example.com",
            retry_config=RetryConfig(max_attempts=2, initial_wait=0.1, max_wait=1.0),
        )
        error = requests.ConnectionError("down")
        with (
            patch.object(wrapper.session, "request", side_effect=error) as mock_request,
            pytest.raises(requests.ConnectionError) as exc_info,
        ):
            wrapper.call_endpoint("/users", "GET")

        assert exc_info.value is error
        assert mock_request.call_count == 2

    def test_retry_disabled(self, spec_file: Path) -> None:
        """Test that retry can be disabled."""
        wrapper = APIWrapper(
            api_json_file=str(spec_file),
            base_url="https://api.example.com",
            retry_config=RetryConfig(enabled=False),
        )
        with patch.object(wrapper.session, "request") as mock_request:
            mock_503 = MagicMock()
            mock_503.status_code = 503
            mock_503.raise_for_status.side_effect = requests.HTTPError("Service Unavailable")

            mock_request.return_value = mock_503

            with pytest.raises(requests.HTTPError):
                wrapper.call_endpoint("/users", "GET")

            # No retry, only one call
            assert mock_request.call_count == 1

    def test_retry_on_connection_error(self, spec_file: Path) -> None:
        """Test retry on connection error."""
        wrapper = APIWrapper(
            api_json_file=str(spec_file),
            base_url="https://api.example.com",
            retry_config=RetryConfig(
                max_attempts=3, initial_wait=0.1, max_wait=1.0, retry_on_connection_error=True
            ),
        )
        with patch.object(wrapper.session, "request") as mock_request:
            mock_200 = MagicMock()
            mock_200.status_code = 200
            mock_200.json.return_value = {"data": []}

            mock_request.side_effect = [
                requests.ConnectionError("Connection failed"),
                requests.ConnectionError("Connection failed"),
                mock_200,
            ]

            result = wrapper.call_endpoint("/users", "GET")

            assert result == {"data": []}
            assert mock_request.call_count == 3

    def test_no_retry_on_connection_error_when_disabled(self, spec_file: Path) -> None:
        """Test no retry on connection error when disabled."""
        wrapper = APIWrapper(
            api_json_file=str(spec_file),
            base_url="https://api.example.com",
            retry_config=RetryConfig(
                max_attempts=3, initial_wait=0.1, retry_on_connection_error=False
            ),
        )
        with patch.object(wrapper.session, "request") as mock_request:
            mock_request.side_effect = requests.ConnectionError("Connection failed")

            with pytest.raises(requests.ConnectionError):
                wrapper.call_endpoint("/users", "GET")

            # Only one call, no retry
            assert mock_request.call_count == 1

    def test_no_retry_on_success(self, spec_file: Path) -> None:
        """Test no retry on successful response."""
        wrapper = APIWrapper(
            api_json_file=str(spec_file),
            base_url="https://api.example.com",
            retry_config=RetryConfig(max_attempts=3),
        )
        with patch.object(wrapper.session, "request") as mock_request:
            mock_200 = MagicMock()
            mock_200.status_code = 200
            mock_200.json.return_value = {"users": []}

            mock_request.return_value = mock_200

            result = wrapper.call_endpoint("/users", "GET")

            assert result == {"users": []}
            assert mock_request.call_count == 1

    def test_no_retry_on_4xx(self, spec_file: Path) -> None:
        """Test no retry on 4xx client errors (not in default retryable list)."""
        wrapper = APIWrapper(
            api_json_file=str(spec_file),
            base_url="https://api.example.com",
            retry_config=RetryConfig(max_attempts=3, initial_wait=0.1),
        )
        with patch.object(wrapper.session, "request") as mock_request:
            mock_400 = MagicMock()
            mock_400.status_code = 400
            mock_400.raise_for_status.side_effect = requests.HTTPError("Bad Request")

            mock_request.return_value = mock_400

            with pytest.raises(requests.HTTPError):
                wrapper.call_endpoint("/users", "GET")

            # Only one call, no retry for 400
            assert mock_request.call_count == 1


class TestPerCallOverrides:
    """Tests for per-call configuration overrides."""

    def test_per_call_retry_config(self, spec_file: Path) -> None:
        """Test per-call retry configuration override."""
        # Instance-level: retry enabled
        wrapper = APIWrapper(
            api_json_file=str(spec_file),
            base_url="https://api.example.com",
            retry_config=RetryConfig(enabled=True, max_attempts=5),
        )
        with patch.object(wrapper.session, "request") as mock_request:
            mock_503 = MagicMock()
            mock_503.status_code = 503
            mock_503.raise_for_status.side_effect = requests.HTTPError("Service Unavailable")

            mock_request.return_value = mock_503

            # Per-call: disable retry
            with pytest.raises(requests.HTTPError):
                wrapper.call_endpoint("/users", "GET", retry_config=RetryConfig(enabled=False))

            # Only one call because per-call config disabled retry
            assert mock_request.call_count == 1

    def test_per_call_validation_config(self, tmp_path: Path) -> None:
        """Test per-call validation configuration override."""
        spec = {
            "swagger": "2.0",
            "basePath": "/api/v1",
            "paths": {
                "/users": {
                    "get": {
                        "summary": "List users",
                        "responses": {
                            "200": {
                                "content": {
                                    "application/json": {
                                        "schema": {
                                            "type": "object",
                                            "required": ["users"],
                                            "properties": {
                                                "users": {"type": "array"},
                                            },
                                        }
                                    }
                                }
                            }
                        },
                    }
                }
            },
        }
        spec_path = tmp_path / "spec.json"
        spec_path.write_text(json.dumps(spec))

        # Instance-level: validation disabled
        wrapper = APIWrapper(
            api_json_file=str(spec_path),
            base_url="https://api.example.com",
            validation_config=ValidationConfig(enabled=False),
            retry_config=RetryConfig(enabled=False),
        )
        with patch.object(wrapper.session, "request") as mock_request:
            mock_200 = MagicMock()
            mock_200.status_code = 200
            mock_200.json.return_value = {"invalid": "data"}

            mock_request.return_value = mock_200

            # Per-call: enable strict validation
            with pytest.raises(ResponseValidationError):
                wrapper.call_endpoint(
                    "/users",
                    "GET",
                    validation_config=ValidationConfig(enabled=True, strict=True),
                )


class TestAPIWrapperWithConfigs:
    """Tests for APIWrapper initialization with configs."""

    def test_default_retry_config(self, spec_file: Path) -> None:
        """Test default retry config is enabled."""
        wrapper = APIWrapper(
            api_json_file=str(spec_file),
            base_url="https://api.example.com",
        )
        assert wrapper.retry_config.enabled is True
        assert wrapper.retry_config.max_attempts == 3

    def test_default_validation_config(self, spec_file: Path) -> None:
        """Test default validation config is disabled."""
        wrapper = APIWrapper(
            api_json_file=str(spec_file),
            base_url="https://api.example.com",
        )
        assert wrapper.validation_config.enabled is False

    def test_custom_retry_config(self, spec_file: Path) -> None:
        """Test custom retry config."""
        config = RetryConfig(enabled=False, max_attempts=5)
        wrapper = APIWrapper(
            api_json_file=str(spec_file),
            base_url="https://api.example.com",
            retry_config=config,
        )
        assert wrapper.retry_config.enabled is False
        assert wrapper.retry_config.max_attempts == 5

    def test_custom_validation_config(self, spec_file: Path) -> None:
        """Test custom validation config."""
        config = ValidationConfig(enabled=True, strict=True)
        wrapper = APIWrapper(
            api_json_file=str(spec_file),
            base_url="https://api.example.com",
            validation_config=config,
        )
        assert wrapper.validation_config.enabled is True
        assert wrapper.validation_config.strict is True


class TestPaginationConfig:
    """Tests for PaginationConfig model."""

    def test_default_values(self) -> None:
        """Test default configuration values."""
        config = PaginationConfig()
        assert config.enabled is True
        assert config.max_pages == 100
        assert config.records_key == "records"

    def test_custom_values(self) -> None:
        """Test custom configuration values."""
        config = PaginationConfig(
            enabled=False,
            max_pages=50,
            records_key="items",
        )
        assert config.enabled is False
        assert config.max_pages == 50
        assert config.records_key == "items"

    def test_max_pages_minimum(self) -> None:
        """Test max_pages validation rejects 0."""
        with pytest.raises(ValueError):
            PaginationConfig(max_pages=0)

    def test_max_pages_maximum(self) -> None:
        """Test max_pages validation rejects values above 10000."""
        with pytest.raises(ValueError):
            PaginationConfig(max_pages=10001)

    def test_max_records_defaults_to_none(self) -> None:
        """Test max_records is uncapped by default."""
        assert PaginationConfig().max_records is None

    def test_max_records_minimum(self) -> None:
        """Test max_records validation rejects 0."""
        with pytest.raises(ValueError):
            PaginationConfig(max_records=0)

    def test_extra_fields_forbidden(self) -> None:
        """Test that extra fields are rejected."""
        with pytest.raises(ValueError):
            PaginationConfig(unknown_field="value")  # type: ignore[call-arg]


class TestOntapNextPageExtractor:
    """Tests for ontap_next_page_extractor function."""

    def test_extracts_next_href(self) -> None:
        """Test extraction of next href from _links.next.href."""
        response = {
            "records": [],
            "_links": {
                "self": {"href": "/api/storage/aggregates"},
                "next": {"href": "/api/storage/aggregates?start.name=aggr5&max_records=25"},
            },
        }
        result = ontap_next_page_extractor(response)
        assert result == "/api/storage/aggregates?start.name=aggr5&max_records=25"

    def test_returns_none_when_no_links(self) -> None:
        """Test returns None when _links key is missing."""
        response: dict[str, Any] = {"records": []}
        assert ontap_next_page_extractor(response) is None

    def test_returns_none_when_no_next(self) -> None:
        """Test returns None when _links has self but no next."""
        response: dict[str, Any] = {
            "records": [],
            "_links": {"self": {"href": "/api/storage/aggregates"}},
        }
        assert ontap_next_page_extractor(response) is None

    def test_returns_none_when_links_is_none(self) -> None:
        """Test returns None when _links value is None."""
        response: dict[str, Any] = {"records": [], "_links": None}
        assert ontap_next_page_extractor(response) is None

    def test_returns_none_for_empty_dict(self) -> None:
        """Test returns None for empty response dict."""
        assert ontap_next_page_extractor({}) is None

    def test_returns_none_when_next_has_no_href(self) -> None:
        """Test returns None when _links.next exists but has no href."""
        response: dict[str, Any] = {
            "records": [],
            "_links": {"next": {"self": "/api/storage/aggregates"}},
        }
        assert ontap_next_page_extractor(response) is None


class TestGetAllRecords:
    """Tests for APIWrapper.get_all_records method."""

    def _make_response(
        self,
        data: dict[str, Any],
        status_code: int = 200,
    ) -> MagicMock:
        """Helper to create a mock HTTP response."""
        mock_resp = MagicMock()
        mock_resp.status_code = status_code
        mock_resp.json.return_value = data
        mock_resp.raise_for_status.return_value = None
        return mock_resp

    def test_single_page_no_pagination_links(self, api_wrapper: APIWrapper) -> None:
        """Test single page response without pagination links returns as-is."""
        page_data = {
            "records": [{"name": "vol1"}, {"name": "vol2"}],
            "num_records": 2,
        }
        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_request.return_value = self._make_response(page_data)

            result = api_wrapper.get_all_records("/users", "GET")

            assert result["records"] == [{"name": "vol1"}, {"name": "vol2"}]
            assert result["num_records"] == 2
            assert mock_request.call_count == 1

    def test_two_pages(self, api_wrapper: APIWrapper) -> None:
        """Test following one next link and merging records."""
        page1 = {
            "records": [{"name": "vol1"}],
            "num_records": 1,
            "_links": {"next": {"href": "/api/v1/users?start=2&max_records=1"}},
        }
        page2 = {
            "records": [{"name": "vol2"}],
            "num_records": 1,
        }
        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_request.side_effect = [
                self._make_response(page1),
                self._make_response(page2),
            ]

            result = api_wrapper.get_all_records("/users", "GET")

            assert result["records"] == [{"name": "vol1"}, {"name": "vol2"}]
            assert result["num_records"] == 2
            assert "_links" not in result
            assert mock_request.call_count == 2

    def test_three_pages(self, api_wrapper: APIWrapper) -> None:
        """Test following two next links with correct total."""
        page1 = {
            "records": [{"name": "a"}],
            "num_records": 1,
            "_links": {"next": {"href": "/api/v1/users?start=2"}},
        }
        page2 = {
            "records": [{"name": "b"}],
            "num_records": 1,
            "_links": {"next": {"href": "/api/v1/users?start=3"}},
        }
        page3 = {
            "records": [{"name": "c"}],
            "num_records": 1,
        }
        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_request.side_effect = [
                self._make_response(page1),
                self._make_response(page2),
                self._make_response(page3),
            ]

            result = api_wrapper.get_all_records("/users", "GET")

            assert len(result["records"]) == 3
            assert result["num_records"] == 3
            assert mock_request.call_count == 3

    def test_subsequent_page_url_construction(self, api_wrapper: APIWrapper) -> None:
        """Test that subsequent page URLs use base_url + href (no duplicate /api)."""
        page1 = {
            "records": [{"name": "vol1"}],
            "_links": {"next": {"href": "/api/v1/users?start=2"}},
        }
        page2 = {"records": [{"name": "vol2"}]}

        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_request.side_effect = [
                self._make_response(page1),
                self._make_response(page2),
            ]

            api_wrapper.get_all_records("/users", "GET")

            # Second call should use base_url + href directly
            second_call = mock_request.call_args_list[1]
            assert second_call[0][1] == "https://api.example.com/api/v1/users?start=2"

    def test_absolute_url_in_next_link(self, api_wrapper: APIWrapper) -> None:
        """Test that absolute same-origin URLs in next links are used as-is."""
        page1 = {
            "records": [{"name": "vol1"}],
            "_links": {"next": {"href": "https://api.example.com/api/v1/users?start=2"}},
        }
        page2 = {"records": [{"name": "vol2"}]}

        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_request.side_effect = [
                self._make_response(page1),
                self._make_response(page2),
            ]

            api_wrapper.get_all_records("/users", "GET")

            second_call = mock_request.call_args_list[1]
            assert second_call[0][1] == "https://api.example.com/api/v1/users?start=2"

    def test_pagination_disabled(self, api_wrapper: APIWrapper) -> None:
        """Test that disabled pagination returns first page as-is with _links preserved."""
        page_data = {
            "records": [{"name": "vol1"}],
            "_links": {"next": {"href": "/api/v1/users?start=2"}},
        }
        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_request.return_value = self._make_response(page_data)

            result = api_wrapper.get_all_records(
                "/users",
                "GET",
                pagination_config=PaginationConfig(enabled=False),
            )

            assert "_links" in result
            assert mock_request.call_count == 1

    def test_max_pages_limit(self, api_wrapper: APIWrapper) -> None:
        """Reaching max_pages with a next link still present raises (#1303)."""

        def make_page(n: int) -> dict[str, Any]:
            return {
                "records": [{"name": f"vol{n}"}],
                "_links": {"next": {"href": f"/api/v1/users?start={n + 1}"}},
            }

        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_request.side_effect = [self._make_response(make_page(i)) for i in range(1, 5)]

            with pytest.raises(PaginationLimitError, match="max_pages") as exc_info:
                api_wrapper.get_all_records(
                    "/users",
                    "GET",
                    pagination_config=PaginationConfig(max_pages=3),
                )

            assert mock_request.call_count == 3
        assert exc_info.value.path == "/users"
        assert exc_info.value.max_pages == 3
        assert exc_info.value.records_fetched == 3

    def test_max_records_reached_at_cap_does_not_raise(self, api_wrapper: APIWrapper) -> None:
        """A deliberate max_records limit reached on the last allowed page is fine."""

        def make_page(n: int) -> dict[str, Any]:
            return {
                "records": [{"name": f"vol{n}"}],
                "_links": {"next": {"href": f"/api/v1/users?start={n + 1}"}},
            }

        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_request.side_effect = [self._make_response(make_page(i)) for i in range(1, 5)]

            result = api_wrapper.get_all_records(
                "/users",
                "GET",
                pagination_config=PaginationConfig(max_pages=3, max_records=3),
            )

        assert len(result["records"]) == 3

    def test_last_page_at_cap_without_next_does_not_raise(self, api_wrapper: APIWrapper) -> None:
        """The final page landing exactly on the cap, with no next link, is complete."""
        page1 = {"records": [{"name": "a"}], "_links": {"next": {"href": "/api/v1/users?s=2"}}}
        page2 = {"records": [{"name": "b"}]}

        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_request.side_effect = [self._make_response(page1), self._make_response(page2)]

            result = api_wrapper.get_all_records(
                "/users", "GET", pagination_config=PaginationConfig(max_pages=2)
            )

        assert len(result["records"]) == 2

    def test_larger_max_pages_avoids_error(self, api_wrapper: APIWrapper) -> None:
        """Passing a larger max_pages fetches everything instead of raising."""

        def make_page(n: int) -> dict[str, Any]:
            page: dict[str, Any] = {"records": [{"name": f"vol{n}"}]}
            if n < 4:
                page["_links"] = {"next": {"href": f"/api/v1/users?start={n + 1}"}}
            return page

        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_request.side_effect = [self._make_response(make_page(i)) for i in range(1, 5)]

            with pytest.raises(PaginationLimitError):
                api_wrapper.get_all_records(
                    "/users", "GET", pagination_config=PaginationConfig(max_pages=3)
                )

        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_request.side_effect = [self._make_response(make_page(i)) for i in range(1, 5)]

            result = api_wrapper.get_all_records(
                "/users", "GET", pagination_config=PaginationConfig(max_pages=4)
            )

        assert len(result["records"]) == 4

    def test_default_cap_with_total_records_raises(self, api_wrapper: APIWrapper) -> None:
        """Issue #1303: 20 per page, always a next link, total 3000, default config raises."""

        def make_page(n: int) -> dict[str, Any]:
            return {
                "records": [{"name": f"vol{n}-{i}"} for i in range(20)],
                "num_records": 20,
                "total_records": 3000,
                "_links": {"next": {"href": f"/api/v1/users?start={n + 1}"}},
            }

        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_request.side_effect = [self._make_response(make_page(i)) for i in range(1, 200)]

            with pytest.raises(PaginationLimitError) as exc_info:
                api_wrapper.get_all_records("/users", "GET")

            assert mock_request.call_count == 100
        assert exc_info.value.records_fetched == 2000

    def test_max_records_stops_paging_and_truncates(self, api_wrapper: APIWrapper) -> None:
        """Test pagination stops once max_records are collected (#872)."""

        def make_page(n: int) -> dict[str, Any]:
            return {
                "records": [{"name": f"vol{n}a"}, {"name": f"vol{n}b"}],
                "num_records": 2,
                "_links": {"next": {"href": f"/api/v1/users?start={n + 1}"}},
            }

        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_request.side_effect = [self._make_response(make_page(i)) for i in range(1, 10)]

            result = api_wrapper.get_all_records(
                "/users",
                "GET",
                pagination_config=PaginationConfig(max_records=3),
            )

            assert [r["name"] for r in result["records"]] == ["vol1a", "vol1b", "vol2a"]
            assert result["num_records"] == 3
            assert mock_request.call_count == 2

    def test_max_records_first_page_suffices(self, api_wrapper: APIWrapper) -> None:
        """Test no next link is followed when the first page reaches max_records."""
        page = {
            "records": [{"name": "vol1"}, {"name": "vol2"}],
            "_links": {"next": {"href": "/api/v1/users?start=3"}},
        }

        with (
            patch.object(api_wrapper.session, "request") as mock_request,
            patch("pynetappfoundry.clients.openapi.logging.warning") as mock_warning,
        ):
            mock_request.side_effect = [self._make_response(page)]

            result = api_wrapper.get_all_records(
                "/users",
                "GET",
                pagination_config=PaginationConfig(max_records=2, max_pages=1),
            )

            assert len(result["records"]) == 2
            assert mock_request.call_count == 1
            mock_warning.assert_not_called()

    def test_max_records_above_total_returns_all(self, api_wrapper: APIWrapper) -> None:
        """Test a cap above the total returns every record when pages run out."""
        page1 = {
            "records": [{"name": "vol1"}],
            "_links": {"next": {"href": "/api/v1/users?start=2"}},
        }
        page2 = {"records": [{"name": "vol2"}]}

        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_request.side_effect = [
                self._make_response(page1),
                self._make_response(page2),
            ]

            result = api_wrapper.get_all_records(
                "/users",
                "GET",
                pagination_config=PaginationConfig(max_records=10),
            )

            assert result["records"] == [{"name": "vol1"}, {"name": "vol2"}]

    def test_custom_records_key(self, api_wrapper: APIWrapper) -> None:
        """Test pagination with custom records_key."""
        page1 = {
            "items": [{"name": "vol1"}],
            "_links": {"next": {"href": "/api/v1/users?start=2"}},
        }
        page2 = {"items": [{"name": "vol2"}]}

        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_request.side_effect = [
                self._make_response(page1),
                self._make_response(page2),
            ]

            result = api_wrapper.get_all_records(
                "/users",
                "GET",
                pagination_config=PaginationConfig(records_key="items"),
            )

            assert result["items"] == [{"name": "vol1"}, {"name": "vol2"}]

    def test_non_dict_response_raises_type_error(self, api_wrapper: APIWrapper) -> None:
        """Test that non-dict response raises TypeError."""
        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.text = "plain text"
            mock_resp.json.side_effect = ValueError("No JSON")
            mock_resp.raise_for_status.return_value = None
            mock_request.return_value = mock_resp

            with pytest.raises(TypeError, match="Expected dict response"):
                api_wrapper.get_all_records("/users", "GET")

    def test_page2_json_parse_failure(self, api_wrapper: APIWrapper) -> None:
        """Test that page 2 JSON parse failure raises TypeError."""
        page1 = {
            "records": [{"name": "vol1"}],
            "_links": {"next": {"href": "/api/v1/users?start=2"}},
        }
        mock_page2 = MagicMock()
        mock_page2.status_code = 200
        mock_page2.json.side_effect = ValueError("No JSON")
        mock_page2.raise_for_status.return_value = None

        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_request.side_effect = [
                self._make_response(page1),
                mock_page2,
            ]

            with pytest.raises(TypeError, match="failed to parse JSON"):
                api_wrapper.get_all_records("/users", "GET")

    def test_page2_http_error(self, api_wrapper: APIWrapper) -> None:
        """Test that page 2 HTTP 500 raises HTTPError immediately."""
        page1 = {
            "records": [{"name": "vol1"}],
            "_links": {"next": {"href": "/api/v1/users?start=2"}},
        }
        mock_page2 = MagicMock()
        mock_page2.status_code = 500
        mock_page2.raise_for_status.side_effect = requests.HTTPError("Server Error")

        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_request.side_effect = [
                self._make_response(page1),
                mock_page2,
            ]

            with pytest.raises(requests.HTTPError, match="Server Error"):
                api_wrapper.get_all_records(
                    "/users",
                    "GET",
                    retry_config=RetryConfig(enabled=False),
                )

    def test_custom_next_page_extractor(self, api_wrapper: APIWrapper) -> None:
        """Test pagination with a custom next_page_extractor."""

        def custom_extractor(response: dict[str, Any]) -> str | None:
            return response.get("next_url")

        page1 = {
            "records": [{"name": "vol1"}],
            "next_url": "/api/v1/users?page=2",
        }
        page2 = {"records": [{"name": "vol2"}]}

        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_request.side_effect = [
                self._make_response(page1),
                self._make_response(page2),
            ]

            result = api_wrapper.get_all_records(
                "/users",
                "GET",
                next_page_extractor=custom_extractor,
            )

            assert result["records"] == [{"name": "vol1"}, {"name": "vol2"}]

    def test_headers_include_additional_headers(self, api_wrapper: APIWrapper) -> None:
        """Test that page 2 requests include additional_headers."""
        page1 = {
            "records": [{"name": "vol1"}],
            "_links": {"next": {"href": "/api/v1/users?start=2"}},
        }
        page2 = {"records": [{"name": "vol2"}]}

        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_request.side_effect = [
                self._make_response(page1),
                self._make_response(page2),
            ]

            api_wrapper.get_all_records(
                "/users",
                "GET",
                additional_headers={"X-Custom": "test-value"},
            )

            # Check page 2 headers include the custom header
            second_call = mock_request.call_args_list[1]
            assert second_call[1]["headers"]["X-Custom"] == "test-value"

    def test_retry_config_applies_to_subsequent_pages(self, spec_file: Path) -> None:
        """Test that per-call retry config is used for page 2."""
        wrapper = APIWrapper(
            api_json_file=str(spec_file),
            base_url="https://api.example.com",
            retry_config=RetryConfig(enabled=False),
        )
        page1 = {
            "records": [{"name": "vol1"}],
            "_links": {"next": {"href": "/api/v1/users?start=2"}},
        }
        # Page 2: first attempt 503, second attempt succeeds
        mock_503 = MagicMock()
        mock_503.status_code = 503

        page2_data = {"records": [{"name": "vol2"}]}

        with patch.object(wrapper.session, "request") as mock_request:
            mock_request.side_effect = [
                self._make_response(page1),
                mock_503,
                self._make_response(page2_data),
            ]

            result = wrapper.get_all_records(
                "/users",
                "GET",
                retry_config=RetryConfig(
                    enabled=True,
                    max_attempts=3,
                    initial_wait=0.1,
                    max_wait=1.0,
                ),
            )

            assert result["records"] == [{"name": "vol1"}, {"name": "vol2"}]
            assert mock_request.call_count == 3

    def test_validation_applies_to_subsequent_pages(self, tmp_path: Path) -> None:
        """Test that validation is applied to subsequent pages in strict mode."""
        spec = {
            "swagger": "2.0",
            "basePath": "/api/v1",
            "paths": {
                "/users": {
                    "get": {
                        "summary": "List users",
                        "responses": {
                            "200": {
                                "content": {
                                    "application/json": {
                                        "schema": {
                                            "type": "object",
                                            "required": ["records"],
                                            "properties": {
                                                "records": {"type": "array"},
                                            },
                                        }
                                    }
                                }
                            }
                        },
                    }
                }
            },
        }
        spec_path = tmp_path / "spec.json"
        spec_path.write_text(json.dumps(spec))

        wrapper = APIWrapper(
            api_json_file=str(spec_path),
            base_url="https://api.example.com",
            retry_config=RetryConfig(enabled=False),
        )

        page1 = {
            "records": [{"name": "vol1"}],
            "_links": {"next": {"href": "/api/v1/users?start=2"}},
        }
        # Page 2 has invalid data (missing required 'records')
        page2_invalid = {"invalid": "data"}

        with patch.object(wrapper.session, "request") as mock_request:
            mock_request.side_effect = [
                self._make_response(page1),
                self._make_response(page2_invalid),
            ]

            with pytest.raises(ResponseValidationError):
                wrapper.get_all_records(
                    "/users",
                    "GET",
                    validation_config=ValidationConfig(enabled=True, strict=True),
                )

    def test_validation_skipped_when_disabled(self, api_wrapper: APIWrapper) -> None:
        """Test that disabled validation does not raise on invalid data."""
        page1 = {
            "records": [{"name": "vol1"}],
            "_links": {"next": {"href": "/api/v1/users?start=2"}},
        }
        page2 = {"records": [{"name": "vol2"}]}

        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_request.side_effect = [
                self._make_response(page1),
                self._make_response(page2),
            ]

            # Default validation is disabled, should not raise
            result = api_wrapper.get_all_records("/users", "GET")

            assert len(result["records"]) == 2

    def test_empty_records_on_pages(self, api_wrapper: APIWrapper) -> None:
        """Test that empty pages with next links are handled correctly."""
        page1 = {
            "records": [],
            "_links": {"next": {"href": "/api/v1/users?start=2"}},
        }
        page2 = {
            "records": [],
            "_links": {"next": {"href": "/api/v1/users?start=3"}},
        }
        page3 = {"records": [{"name": "vol1"}]}

        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_request.side_effect = [
                self._make_response(page1),
                self._make_response(page2),
                self._make_response(page3),
            ]

            result = api_wrapper.get_all_records("/users", "GET")

            assert result["records"] == [{"name": "vol1"}]
            assert mock_request.call_count == 3

    def test_merged_response_preserves_other_keys(self, api_wrapper: APIWrapper) -> None:
        """Test that extra top-level keys from first page are preserved."""
        page1 = {
            "records": [{"name": "vol1"}],
            "extra_key": "preserved_value",
            "another_key": 42,
            "_links": {"next": {"href": "/api/v1/users?start=2"}},
        }
        page2 = {"records": [{"name": "vol2"}]}

        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_request.side_effect = [
                self._make_response(page1),
                self._make_response(page2),
            ]

            result = api_wrapper.get_all_records("/users", "GET")

            assert result["extra_key"] == "preserved_value"
            assert result["another_key"] == 42

    def test_num_records_not_present_in_source(self, api_wrapper: APIWrapper) -> None:
        """Test that num_records is not added if not in original response."""
        page1 = {
            "records": [{"name": "vol1"}],
            "_links": {"next": {"href": "/api/v1/users?start=2"}},
        }
        page2 = {"records": [{"name": "vol2"}]}

        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_request.side_effect = [
                self._make_response(page1),
                self._make_response(page2),
            ]

            result = api_wrapper.get_all_records("/users", "GET")

            assert "num_records" not in result

    def test_call_endpoint_params_forwarded(self, api_wrapper: APIWrapper) -> None:
        """Test that path_params and query_params reach page 1."""
        page_data = {"records": [{"name": "vol1"}]}

        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_request.return_value = self._make_response(page_data)

            api_wrapper.get_all_records(
                "/users/{id}",
                "GET",
                path_params={"id": "123"},
                query_params={"limit": 25},
            )

            call_args = mock_request.call_args
            url = call_args[0][1]
            assert "/users/123" in url
            assert "limit=25" in url


class TestLazyJsonschema:
    """jsonschema is imported where validation happens, not at package import (#903)."""

    @staticmethod
    def _run(code: str) -> str:
        import subprocess
        import sys

        result = subprocess.run(
            [sys.executable, "-c", code], check=True, capture_output=True, text=True
        )
        return result.stdout.strip()

    def test_import_package_does_not_load_jsonschema(self) -> None:
        out = self._run(
            "import sys, pynetappfoundry; "
            "print('jsonschema' in sys.modules, 'rfc3987_syntax' in sys.modules)"
        )
        assert out == "False False"

    def test_first_validate_body_loads_jsonschema_and_rejects(self, spec_file: Path) -> None:
        code = (
            "import sys\n"
            "from pynetappfoundry.clients.openapi import APIWrapper\n"
            f"api = APIWrapper(api_json_file={spec_file.as_posix()!r}, base_url='http://x')\n"
            "before = 'jsonschema' in sys.modules\n"
            "ok = api.validate_body('/users', 'POST', {'email': 'a'})\n"
            "print(before, ok, 'jsonschema' in sys.modules)\n"
        )
        assert self._run(code) == "False False True"


class TestAPIWrapperHttpsAdapter:
    """Tests for the optional https_adapter argument."""

    def test_custom_adapter_mounted_for_https_only(self, spec_file: Path) -> None:
        from requests.adapters import HTTPAdapter

        custom = HTTPAdapter()
        wrapper = APIWrapper(
            api_json_file=str(spec_file), base_url="https://api.example.com", https_adapter=custom
        )
        assert wrapper.session.get_adapter("https://api.example.com") is custom
        assert wrapper.session.get_adapter("http://api.example.com") is not custom

    def test_default_adapter_when_not_given(self, api_wrapper: APIWrapper) -> None:
        https = api_wrapper.session.get_adapter("https://api.example.com")
        assert https is api_wrapper.session.get_adapter("http://api.example.com")


def _servers_spec(**overrides: Any) -> dict[str, Any]:
    """Spec with a bare-host op, a prefixed op, a path-level server and no-server ops."""
    spec: dict[str, Any] = {
        "openapi": "3.0.0",
        "servers": [{"url": "https://top.example.com/top"}],
        "paths": {
            "/orgs": {
                "get": {
                    "servers": [{"url": "https://srv.example.com/v1/management/"}],
                },
            },
            "/bare": {"get": {"servers": [{"url": "https://srv.example.com"}]}},
            "/plain": {"get": {}},
            "/pathlevel": {
                "servers": [{"url": "https://srv.example.com/pl"}],
                "get": {},
                "post": {"servers": [{"url": "https://srv.example.com/op"}]},
            },
            "/var": {
                "get": {
                    "servers": [
                        {
                            "url": "https://{saas}/occm/api",
                            "variables": {"saas": {"default": "api.example.com"}},
                        }
                    ]
                }
            },
            "/rel": {"get": {"servers": [{"url": "/rel/prefix"}]}},
        },
    }
    spec.update(overrides)
    return spec


def _make_servers_wrapper(
    tmp_path: Path,
    spec: dict[str, Any],
    *,
    use_operation_servers: bool = True,
    base_url: str = "https://api.example.com",
    base_api_path: str = "/",
) -> APIWrapper:
    spec_path = tmp_path / "servers_spec.json"
    spec_path.write_text(json.dumps(spec))
    return APIWrapper(
        api_json_file=str(spec_path),
        base_url=base_url,
        base_api_path=base_api_path,
        use_operation_servers=use_operation_servers,
    )


def _called_url(wrapper: APIWrapper, path: str, method: str = "GET") -> str:
    """Call an endpoint with HTTP mocked and return the requested URL."""
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = {}
    with patch.object(wrapper, "_execute_request_with_retry", return_value=response) as mocked:
        wrapper.call_endpoint(path, method)
    url: str = mocked.call_args.kwargs["url"]
    return url


class TestOperationServers:
    """Tests for opt-in per-operation ``servers`` handling."""

    def test_off_by_default_ignores_servers(self, tmp_path: Path) -> None:
        wrapper = _make_servers_wrapper(
            tmp_path, _servers_spec(), use_operation_servers=False, base_api_path="/x"
        )
        assert _called_url(wrapper, "/orgs") == "https://api.example.com/x/orgs"

    def test_off_keeps_trailing_slash_join(self, tmp_path: Path) -> None:
        wrapper = _make_servers_wrapper(tmp_path, _servers_spec(), use_operation_servers=False)
        assert _called_url(wrapper, "/plain") == "https://api.example.com//plain"

    def test_operation_server_path_used_host_from_base_url(self, tmp_path: Path) -> None:
        wrapper = _make_servers_wrapper(tmp_path, _servers_spec())
        assert _called_url(wrapper, "/orgs") == "https://api.example.com/v1/management/orgs"

    def test_bare_host_server_has_no_prefix_or_double_slash(self, tmp_path: Path) -> None:
        wrapper = _make_servers_wrapper(tmp_path, _servers_spec())
        assert _called_url(wrapper, "/bare") == "https://api.example.com/bare"

    def test_path_level_servers_used_and_operation_wins(self, tmp_path: Path) -> None:
        wrapper = _make_servers_wrapper(tmp_path, _servers_spec())
        assert _called_url(wrapper, "/pathlevel", "GET") == "https://api.example.com/pl/pathlevel"
        assert _called_url(wrapper, "/pathlevel", "POST") == "https://api.example.com/op/pathlevel"

    def test_no_servers_falls_back_to_base_api_path(self, tmp_path: Path) -> None:
        wrapper = _make_servers_wrapper(tmp_path, _servers_spec(), base_api_path="/fb/")
        assert _called_url(wrapper, "/plain") == "https://api.example.com/fb/plain"

    def test_no_servers_with_root_base_api_path_has_no_double_slash(self, tmp_path: Path) -> None:
        wrapper = _make_servers_wrapper(tmp_path, _servers_spec())
        assert _called_url(wrapper, "/plain") == "https://api.example.com/plain"

    def test_configured_workaround_path_is_replaced_not_duplicated(self, tmp_path: Path) -> None:
        wrapper = _make_servers_wrapper(tmp_path, _servers_spec(), base_api_path="/v1/management")
        assert _called_url(wrapper, "/orgs") == "https://api.example.com/v1/management/orgs"

    def test_base_url_path_prefix_is_kept(self, tmp_path: Path) -> None:
        wrapper = _make_servers_wrapper(
            tmp_path, _servers_spec(), base_url="https://proxy.example.com/gw/"
        )
        assert _called_url(wrapper, "/orgs") == "https://proxy.example.com/gw/v1/management/orgs"

    def test_server_variable_default_substituted(self, tmp_path: Path) -> None:
        wrapper = _make_servers_wrapper(tmp_path, _servers_spec())
        assert _called_url(wrapper, "/var") == "https://api.example.com/occm/api/var"

    def test_relative_server_url(self, tmp_path: Path) -> None:
        wrapper = _make_servers_wrapper(tmp_path, _servers_spec())
        assert _called_url(wrapper, "/rel") == "https://api.example.com/rel/prefix/rel"

    def test_top_level_servers_ignored(self, tmp_path: Path) -> None:
        wrapper = _make_servers_wrapper(tmp_path, _servers_spec())
        assert _called_url(wrapper, "/plain") == "https://api.example.com/plain"

    def test_unknown_path_falls_back_without_exception(self, tmp_path: Path) -> None:
        wrapper = _make_servers_wrapper(tmp_path, _servers_spec(), base_api_path="/fb")
        assert wrapper._format_path("/nope", None) == "/fb/nope"
        assert wrapper._operation_server_path("/nope", "GET") is None


# ---------------------------------------------------------------------------
# Mutation triage tests (#1280)
#
# Compare samples with json.dumps(sort_keys=True): 0.0 == False == 0 in Python,
# so a plain dict compare would let type-changing mutants through.
# ---------------------------------------------------------------------------


def _js(value: Any) -> str:
    """Type-strict canonical form for comparing JSON-like values."""
    return json.dumps(value, sort_keys=True)


def _spec_wrapper(
    tmp_path: Path, spec: dict[str, Any], name: str = "triage_spec.json", **kwargs: Any
) -> APIWrapper:
    """Write ``spec`` under ``tmp_path`` and wrap it."""
    spec_path = tmp_path / name
    spec_path.write_text(json.dumps(spec))
    kwargs.setdefault("base_url", "https://api.example.com")
    return APIWrapper(api_json_file=str(spec_path), **kwargs)


def _ok_response(data: Any = None, status_code: int = 200) -> MagicMock:
    """Mock HTTP response whose json() returns ``data``."""
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = {} if data is None else data
    resp.text = "{}"
    resp.content = b"{}"
    resp.raise_for_status.return_value = None
    return resp


def _messages(caplog: pytest.LogCaptureFixture, level: int) -> list[str]:
    """Messages of the records logged at exactly ``level``."""
    return [r.getMessage() for r in caplog.records if r.levelno == level]


def _responses_spec() -> dict[str, Any]:
    """Spec whose GET /users returns an object that requires ``users``."""
    schema = {
        "type": "object",
        "required": ["users"],
        "properties": {"users": {"type": "array", "items": {"type": "object"}}},
    }
    return {
        "swagger": "2.0",
        "basePath": "/api/v1",
        "paths": {
            "/users": {
                "get": {
                    "responses": {
                        "200": {"content": {"application/json": {"schema": schema}}},
                        "default": {
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {"error": {"type": "string"}},
                                    }
                                }
                            }
                        },
                    }
                }
            }
        },
    }


class TestTriageValidationText:
    """Exact text of response validation errors."""

    def _strict(self, tmp_path: Path) -> APIWrapper:
        return _spec_wrapper(
            tmp_path,
            _responses_spec(),
            validation_config=ValidationConfig(enabled=True, strict=True),
        )

    def test_required_failure_text(self, tmp_path: Path) -> None:
        wrapper = self._strict(tmp_path)
        with pytest.raises(ResponseValidationError) as info:
            wrapper.validate_response("/users", "GET", 200, {"invalid": "data"})
        assert info.value.validation_error == "'required' failed at (root)"
        assert str(info.value) == (
            "[api] Response validation failed for GET /users status 200: "
            "'required' failed at (root)"
        )

    def test_nested_path_failure_text(self, tmp_path: Path) -> None:
        wrapper = self._strict(tmp_path)
        with pytest.raises(ResponseValidationError) as info:
            wrapper.validate_response("/users", "GET", 200, {"users": [1]})
        assert info.value.validation_error == "'type' failed at users/0"


class TestTriageLoadSpec:
    """The spec file is decoded as UTF-8."""

    def test_spec_opened_as_utf8(self, tmp_path: Path) -> None:
        spec = {"paths": {"/u": {"get": {"summary": "Café ☃ list"}}}}
        spec_path = tmp_path / "unicode_spec.json"
        spec_path.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        with patch("pynetappfoundry.clients.openapi.open", wraps=open, create=True) as spy:
            wrapper = APIWrapper(api_json_file=str(spec_path), base_url="https://api.example.com")
        assert codecs.lookup(spy.call_args.kwargs["encoding"]).name == "utf-8"
        assert wrapper.api_spec["paths"]["/u"]["get"]["summary"] == "Café ☃ list"


class TestTriageInit:
    """Constructor defaults and warnings."""

    def test_default_timeout_is_30(self, spec_file: Path) -> None:
        session = requests.Session()
        wrapper = APIWrapper(
            api_json_file=str(spec_file), base_url="https://api.example.com", session=session
        )
        with patch.object(session, "request", return_value=_ok_response()) as mock_request:
            wrapper.call_endpoint("/items")
        assert mock_request.call_args.kwargs["timeout"] == 30.0

    def test_operation_servers_off_by_default(self, tmp_path: Path) -> None:
        wrapper = _spec_wrapper(tmp_path, _servers_spec(), base_api_path="/x")
        assert wrapper._format_path("/orgs", None) == "/x/orgs"

    def test_no_base_path_anywhere_warns(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        wrapper = _spec_wrapper(tmp_path, {"paths": {}})
        assert wrapper.base_api_path == ""
        assert _messages(caplog, logging.WARNING) == [
            "[api] No base api path found for base_url: https://api.example.com"
        ]

    def test_given_base_path_does_not_warn(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        _spec_wrapper(tmp_path, {"paths": {}}, base_api_path="/given")
        assert _messages(caplog, logging.WARNING) == []

    def test_spec_base_path_does_not_warn(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        wrapper = _spec_wrapper(tmp_path, {"paths": {}, "basePath": "/from/spec"})
        assert wrapper.base_api_path == "/from/spec"
        assert _messages(caplog, logging.WARNING) == []

    def test_base_url_keeps_non_slash_trailing_chars(self, tmp_path: Path) -> None:
        wrapper = _make_servers_wrapper(
            tmp_path, _servers_spec(), base_url="https://api.example.com/gwX/"
        )
        assert _called_url(wrapper, "/orgs") == ("https://api.example.com/gwX/v1/management/orgs")

    def test_suggest_parameters_default_headers(self, api_wrapper: APIWrapper) -> None:
        headers = api_wrapper.suggest_parameters("/users")["headers"]
        assert headers["Content-Type"] == "application/json"


class TestTriageGetOperation:
    """_get_operation error logging."""

    def test_unknown_path(self, api_wrapper: APIWrapper, caplog: pytest.LogCaptureFixture) -> None:
        caplog.set_level(logging.DEBUG)
        assert api_wrapper._get_operation("/nope", "GET") == {}
        assert "[api] _get_operation: did not find /nope" in _messages(caplog, logging.ERROR)

    def test_unknown_method(
        self, api_wrapper: APIWrapper, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        assert api_wrapper._get_operation("/users", "PATCH") == {}
        errors = _messages(caplog, logging.ERROR)
        assert len(errors) == 1
        assert "_get_operation" in errors[0]
        assert "/users" in errors[0]
        assert "did not find" not in errors[0]

    def test_known_operation_logs_nothing(
        self, api_wrapper: APIWrapper, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        assert api_wrapper._get_operation("/users", "GET")["summary"] == "List users"
        assert _messages(caplog, logging.ERROR) == []


class TestTriageOperationServers:
    """Edge cases of per-operation servers."""

    def test_spec_without_paths(self, tmp_path: Path) -> None:
        wrapper = _make_servers_wrapper(tmp_path, {"openapi": "3.0.0"}, base_api_path="/fb")
        assert wrapper._operation_server_path("/x", "GET") is None
        assert wrapper._format_path("/x", None) == "/fb/x"

    @pytest.mark.parametrize(
        "servers",
        [[], {"url": "/s"}, ["/s"]],
        ids=["empty-list", "dict", "non-dict-entry"],
    )
    def test_malformed_path_level_servers(self, tmp_path: Path, servers: Any) -> None:
        spec = {"paths": {"/a": {"servers": servers, "get": {}}}}
        wrapper = _make_servers_wrapper(tmp_path, spec, base_api_path="/fb")
        assert wrapper._operation_server_path("/a", "GET") is None
        assert wrapper._format_path("/a", None) == "/fb/a"

    def test_variable_in_server_path(self, tmp_path: Path) -> None:
        spec = {
            "paths": {
                "/p": {
                    "get": {
                        "servers": [
                            {
                                "url": "https://srv.example.com/{ver}/api/",
                                "variables": {"ver": {"default": "v2"}},
                            }
                        ]
                    },
                    "post": {
                        "servers": [
                            {
                                "url": "https://srv.example.com/{a}/{b}",
                                "variables": {
                                    "a": {"default": "x"},
                                    "b": {"default": 3},
                                    "c": "junk",
                                },
                            }
                        ]
                    },
                }
            }
        }
        wrapper = _make_servers_wrapper(tmp_path, spec)
        assert _called_url(wrapper, "/p") == "https://api.example.com/v2/api/p"
        assert _called_url(wrapper, "/p", "POST") == "https://api.example.com/x/3/p"

    def test_variable_without_default_is_left_alone(self, tmp_path: Path) -> None:
        spec = {
            "paths": {
                "/p": {
                    "get": {
                        "servers": [
                            {
                                "url": "https://srv.example.com/{ver}/x",
                                "variables": {"ver": {"enum": ["a"]}},
                            }
                        ]
                    }
                }
            }
        }
        wrapper = _make_servers_wrapper(tmp_path, spec)
        assert wrapper._operation_server_path("/p", "GET") == "/{ver}/x"

    def test_only_slashes_are_stripped(self, tmp_path: Path) -> None:
        spec = {
            "paths": {
                "/p": {"get": {"servers": [{"url": "https://srv.example.com/apiX/"}]}},
                "/plain": {"get": {}},
            }
        }
        wrapper = _make_servers_wrapper(tmp_path, spec, base_api_path="/fbX/")
        assert wrapper._operation_server_path("/p", "GET") == "/apiX"
        assert wrapper._format_path("/plain", None) == "/fbX/plain"

    def test_format_path_default_method(self, tmp_path: Path) -> None:
        wrapper = _make_servers_wrapper(tmp_path, _servers_spec())
        assert wrapper._format_path("/orgs", None) == "/v1/management/orgs"


class TestTriageRequestSchema:
    """Request schema lookups and their error logs."""

    def test_missing_content_logs_for_default_method(
        self, api_wrapper: APIWrapper, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        expected = "[api] _get_request_schema: no content for /items:GET"
        assert api_wrapper.get_request_schema_for_endpoint("/items") is None
        assert _messages(caplog, logging.ERROR) == [expected]
        caplog.clear()
        assert api_wrapper.validate_body("/items", body={"a": 1}) is True
        assert _messages(caplog, logging.ERROR) == [expected]

    def test_present_content_logs_nothing(
        self, api_wrapper: APIWrapper, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        assert api_wrapper.get_request_schema_for_endpoint("/users", "POST") is not None
        assert _messages(caplog, logging.ERROR) == []

    def test_human_readable_fields_and_sample(self, tmp_path: Path) -> None:
        def body(schema: dict[str, Any]) -> dict[str, Any]:
            return {"requestBody": {"content": {"application/json": {"schema": schema}}}}

        spec = {
            "basePath": "/v",
            "paths": {
                "/widgets": {
                    "post": body(
                        {
                            "type": "object",
                            "required": ["name"],
                            "properties": {
                                "name": {"type": "string", "description": "Widget name"},
                                "status": {"type": "string", "enum": ["on", "off"]},
                                "meta": {"properties": {"k": {"type": "integer"}}},
                                "blob": {},
                            },
                        }
                    )
                },
                "/widgets/bulk": {"put": body({"type": "array", "items": {"type": "string"}})},
                "/widgets/loose": {"patch": body({"properties": {"a": {"type": "integer"}}})},
            },
        }
        wrapper = _spec_wrapper(tmp_path, spec)
        result = wrapper.get_request_schema_for_endpoint("/widgets", "POST")
        assert isinstance(result, dict)
        assert result["type"] == "object"
        assert _js(result["fields"]) == _js(
            {
                "name": {"type": "string", "required": True, "description": "Widget name"},
                "status": {
                    "type": "string",
                    "required": False,
                    "description": None,
                    "enum": ["on", "off"],
                },
                "meta": {"type": "object", "required": False, "description": None},
                "blob": {"type": "unknown", "required": False, "description": None},
            }
        )
        assert _js(result["sample"]) == _js(
            {
                "name": "<name>",
                "__desc__name": "Widget name",
                "__required__name": True,
                "status": "on",
                "meta": "<meta>",
                "blob": "<blob>",
            }
        )
        bulk = wrapper.get_request_schema_for_endpoint("/widgets/bulk", "PUT")
        assert _js(bulk) == _js({"type": "array", "fields": {}, "sample": ["<string>"]})
        loose = wrapper.get_request_schema_for_endpoint("/widgets/loose", "PATCH")
        assert isinstance(loose, dict)
        assert loose["type"] == "object"


class TestTriageBuildSample:
    """_build_sample_from_schema output, compared type-strictly."""

    @pytest.mark.parametrize(
        ("schema", "expected"),
        [
            ({"type": "string"}, "<string>"),
            ({"type": "integer"}, 0),
            ({"type": "number"}, 0.0),
            ({"type": "boolean"}, False),
            ({"type": "null"}, {}),
            ({}, {}),
            ({"type": "object"}, {}),
            ({"type": "array"}, [{}]),
            ({"oneOf": [{"type": "integer"}, {"type": "string"}]}, 0),
            ({"properties": {"a": {"type": "integer"}}}, {"a": 0}),
        ],
    )
    def test_top_level(
        self, api_wrapper: APIWrapper, schema: dict[str, Any], expected: Any
    ) -> None:
        assert _js(api_wrapper._build_sample_from_schema(schema)) == _js(expected)

    def test_object_properties(self, api_wrapper: APIWrapper) -> None:
        schema = {
            "type": "object",
            "required": ["n"],
            "properties": {
                "n": {"type": "number", "description": "A number"},
                "flag": {"type": "boolean"},
                "tags": {"type": "array", "items": {"type": "integer"}},
                "raw": {"type": "array"},
                "child": {"type": "object", "properties": {"x": {"type": "integer"}}},
                "f": {"type": "file"},
            },
        }
        assert _js(api_wrapper._build_sample_from_schema(schema)) == _js(
            {
                "n": 0.0,
                "__desc__n": "A number",
                "__required__n": True,
                "flag": False,
                "tags": [0],
                "raw": [{}],
                "child": {"x": 0},
                "f": None,
            }
        )


class TestTriageDiscovery:
    """list_endpoints and suggest_parameters."""

    def test_list_endpoints_description_fallback(self, tmp_path: Path) -> None:
        spec = {
            "paths": {
                "/desc": {
                    "get": {"description": "Fetch things. Extra detail."},
                    "put": {"description": "No period here"},
                    "post": {"operationId": "x"},
                }
            }
        }
        items = _spec_wrapper(tmp_path, spec).list_endpoints()
        assert ("/desc", "GET", "Fetch things") in items
        assert ("/desc", "PUT", "No period here") in items
        assert [i for i in items if i[0] == "/desc" and i[1] == "POST"] == []

    def test_suggest_parameters_default_method(self, api_wrapper: APIWrapper) -> None:
        result = api_wrapper.suggest_parameters("/users")
        assert result["method"] == "GET"
        assert result["summary"] == "List users"

    def test_suggest_parameters_param_details(self, tmp_path: Path) -> None:
        spec = {
            "paths": {
                "/widgets/{wid}": {
                    "get": {
                        "parameters": [
                            {
                                "name": "wid",
                                "in": "path",
                                "required": True,
                                "description": "Widget id",
                                "schema": {"type": "string", "format": "uuid"},
                            },
                            {
                                "name": "since",
                                "in": "query",
                                "description": "Lower bound",
                                "schema": {
                                    "type": "string",
                                    "format": "date-time",
                                    "enum": ["a"],
                                },
                            },
                        ]
                    }
                }
            }
        }
        result = _spec_wrapper(tmp_path, spec).suggest_parameters("/widgets/{wid}")
        assert _js(result["path_params"]) == _js(
            [
                {
                    "name": "wid",
                    "in": "path",
                    "type": "string",
                    "required": True,
                    "description": "Widget id",
                    "enum": None,
                    "format": "uuid",
                }
            ]
        )
        assert _js(result["query_params"]) == _js(
            [
                {
                    "name": "since",
                    "in": "query",
                    "type": "string",
                    "required": False,
                    "description": "Lower bound",
                    "enum": ["a"],
                    "format": "date-time",
                }
            ]
        )

    def test_suggest_parameters_body_sample(self, api_wrapper: APIWrapper) -> None:
        sample = api_wrapper.suggest_parameters("/users", "POST")["body_sample"]
        assert _js(sample) == _js(
            {
                "name": "<name>",
                "__desc__name": "User name",
                "__required__name": True,
                "email": "<email>",
                "__desc__email": "User email",
                "age": 0,
                "active": False,
            }
        )


class TestTriageResponseSchema:
    """_get_response_schema and validate_response edge cases."""

    def test_no_schema_logs_debug(
        self, api_wrapper: APIWrapper, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        result = api_wrapper.validate_response(
            "/items", "GET", 200, {"a": 1}, validation_config=ValidationConfig(enabled=True)
        )
        assert result is True
        assert "[api] No response schema found for GET /items status 200" in _messages(
            caplog, logging.DEBUG
        )

    def test_status_lookup_variants(self, tmp_path: Path) -> None:
        two_xx = {"type": "object", "title": "two"}
        four_xx = {"type": "object", "title": "four"}
        spec = {
            "paths": {
                "/r": {
                    "get": {
                        "responses": {
                            "2XX": {"content": {"application/json": {"schema": two_xx}}},
                            "4XX": {"content": {"application/json": {"schema": four_xx}}},
                            "200": {"content": {"text/plain": {"schema": {"type": "string"}}}},
                            "204": {"description": "none"},
                        }
                    }
                }
            }
        }
        wrapper = _spec_wrapper(tmp_path, spec)
        assert wrapper._get_response_schema("/r", "GET", 201) == two_xx
        assert wrapper._get_response_schema("/r", "GET", 404) == four_xx
        assert wrapper._get_response_schema("/r", "GET", 200) is None
        assert wrapper._get_response_schema("/r", "GET", 204) is None

    def test_non_success_status_skipped(self, tmp_path: Path) -> None:
        wrapper = _spec_wrapper(
            tmp_path, _responses_spec(), validation_config=ValidationConfig(enabled=True)
        )
        assert wrapper.validate_response("/users", "GET", 300, {"error": 5}) is True
        assert wrapper.validate_response("/users", "GET", 199, {"error": 5}) is True
        assert wrapper.validate_response("/users", "GET", 200, {"invalid": 1}) is False


class TestTriageRetryCallback:
    """Log lines written by the retry callback."""

    @staticmethod
    def _state(outcome: Any, attempt: int = 2) -> Any:
        return SimpleNamespace(attempt_number=attempt, outcome=outcome)

    def test_exception_outcome(
        self, api_wrapper: APIWrapper, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        fut: Future[Any] = Future()
        fut.set_exception(requests.ConnectionError("boom"))
        api_wrapper._create_retry_callback(RetryConfig())(self._state(fut))
        assert _messages(caplog, logging.WARNING) == ["[api] Retry attempt 2 after exception: boom"]

    def test_status_code_outcome(
        self, api_wrapper: APIWrapper, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        resp = requests.Response()
        resp.status_code = 503
        fut: Future[Any] = Future()
        fut.set_result(resp)
        api_wrapper._create_retry_callback(RetryConfig())(self._state(fut))
        assert _messages(caplog, logging.WARNING) == [
            "[api] Retry attempt 2 after status code: 503"
        ]

    def test_first_retry_is_logged(
        self, api_wrapper: APIWrapper, caplog: pytest.LogCaptureFixture
    ) -> None:
        """before_sleep first fires with attempt_number 1; that retry must be logged."""
        caplog.set_level(logging.DEBUG)
        resp = requests.Response()
        resp.status_code = 503
        fut: Future[Any] = Future()
        fut.set_result(resp)
        api_wrapper._create_retry_callback(RetryConfig())(self._state(fut, attempt=1))
        assert _messages(caplog, logging.WARNING) == [
            "[api] Retry attempt 1 after status code: 503"
        ]

    @staticmethod
    def _response(status: int) -> MagicMock:
        resp = MagicMock()
        resp.status_code = status
        resp.json.return_value = {"users": []}
        return resp

    def test_single_retry_logged_end_to_end(
        self, spec_file: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        wrapper = APIWrapper(
            api_json_file=str(spec_file),
            base_url="https://api.example.com",
            retry_config=RetryConfig(max_attempts=2, initial_wait=0.1, max_wait=1.0),
        )
        with (
            patch("tenacity.nap.time.sleep"),
            patch.object(
                wrapper.session,
                "request",
                side_effect=[self._response(503), self._response(200)],
            ) as mock_request,
        ):
            wrapper.call_endpoint("/users", "GET")
        assert mock_request.call_count == 2
        retry_logs = [m for m in _messages(caplog, logging.WARNING) if "Retry attempt" in m]
        assert len(retry_logs) == 1
        assert "Retry attempt 1 after status code: 503" in retry_logs[0]

    def test_no_retry_logged_when_first_attempt_succeeds(
        self, spec_file: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        wrapper = APIWrapper(
            api_json_file=str(spec_file),
            base_url="https://api.example.com",
            retry_config=RetryConfig(max_attempts=2, initial_wait=0.1, max_wait=1.0),
        )
        with patch.object(wrapper.session, "request", return_value=self._response(200)):
            wrapper.call_endpoint("/users", "GET")
        assert [m for m in _messages(caplog, logging.WARNING) if "Retry attempt" in m] == []

    def test_result_without_status_code_logs_nothing(
        self, api_wrapper: APIWrapper, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        fut: Future[Any] = Future()
        fut.set_result(object())
        api_wrapper._create_retry_callback(RetryConfig())(self._state(fut))
        assert _messages(caplog, logging.WARNING) == []

    def test_no_outcome_logs_nothing(
        self, api_wrapper: APIWrapper, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        api_wrapper._create_retry_callback(RetryConfig())(self._state(None))
        assert _messages(caplog, logging.WARNING) == []


class TestTriageCallEndpoint:
    """Request construction and logging in call_endpoint."""

    @pytest.mark.parametrize("retry_enabled", [False, True])
    def test_request_kwargs(self, spec_file: Path, retry_enabled: bool) -> None:
        wrapper = APIWrapper(
            api_json_file=str(spec_file),
            base_url="https://api.example.com",
            timeout=7.5,
            verify_ssl="ca.pem",
            retry_config=RetryConfig(enabled=retry_enabled),
        )
        with patch.object(wrapper.session, "request", return_value=_ok_response()) as mock_request:
            wrapper.call_endpoint("/users", additional_headers={"X-T": "1"})
        kwargs = mock_request.call_args.kwargs
        assert kwargs["headers"]["X-T"] == "1"
        assert kwargs["timeout"] == 7.5
        assert kwargs["verify"] == "ca.pem"

    def test_invalid_body_message(self, api_wrapper: APIWrapper) -> None:
        with pytest.raises(ValueError, match=r"^Request body validation failed\.$"):
            api_wrapper.call_endpoint("/users", "POST", body={"age": "old"})

    def test_debug_log_lines(self, spec_file: Path, caplog: pytest.LogCaptureFixture) -> None:
        caplog.set_level(logging.DEBUG)
        wrapper = APIWrapper(
            api_json_file=str(spec_file),
            base_url="https://api.example.com",
            auth_header={"Authorization": "t"},
        )
        with patch.object(wrapper.session, "request", return_value=_ok_response()):
            wrapper.call_endpoint("/users")
        debug = _messages(caplog, logging.DEBUG)
        assert "[api] API Path: /api/v1/users" in debug
        assert "[api] API URL: https://api.example.com/api/v1/users" in debug
        assert "[api] /api/v1/users Response Status Code: 200" in debug
        calling = [m for m in debug if m.startswith("[api] Calling GET https://api.example.com")]
        assert len(calling) == 1
        assert "'Authorization': '***'" in calling[0]

    def test_list_query_params_repeat_key(self, api_wrapper: APIWrapper) -> None:
        with patch.object(
            api_wrapper, "_execute_request_with_retry", return_value=_ok_response()
        ) as mocked:
            api_wrapper.call_endpoint("/users", query_params={"f": ["a", "b"]})
        assert mocked.call_args.kwargs["url"].endswith("?f=a&f=b")

    def test_strict_valid_response_returned(self, tmp_path: Path) -> None:
        wrapper = _spec_wrapper(
            tmp_path,
            _responses_spec(),
            validation_config=ValidationConfig(enabled=True, strict=True),
        )
        with patch.object(wrapper.session, "request", return_value=_ok_response({"users": []})):
            assert wrapper.call_endpoint("/users") == {"users": []}


class TestTriageGetAllRecords:
    """get_all_records edge cases."""

    @staticmethod
    def _wrapper(tmp_path: Path, **kwargs: Any) -> APIWrapper:
        """Wrapper over a spec where GET and POST /users return an object with records."""
        schema = {"type": "object", "required": ["records"]}
        response = {"200": {"content": {"application/json": {"schema": schema}}}}
        spec = {
            "basePath": "/api/v1",
            "paths": {"/users": {"get": {"responses": response}, "post": {"responses": response}}},
        }
        kwargs.setdefault("retry_config", RetryConfig(enabled=False))
        return _spec_wrapper(tmp_path, spec, **kwargs)

    @staticmethod
    def _next(n: int) -> dict[str, Any]:
        return {"next": {"href": f"/api/v1/users?start={n}"}}

    def test_default_method_get_in_validation_error(self, tmp_path: Path) -> None:
        wrapper = self._wrapper(
            tmp_path, validation_config=ValidationConfig(enabled=True, strict=True)
        )
        page1 = {"records": [{"a": 1}], "_links": self._next(2)}
        with patch.object(wrapper.session, "request") as mock_request:
            mock_request.side_effect = [_ok_response(page1), _ok_response({"nope": 1})]
            with pytest.raises(ResponseValidationError) as info:
                wrapper.get_all_records("/users")
        assert mock_request.call_args_list[0].args[0] == "GET"
        assert mock_request.call_args_list[1].args[0] == "GET"
        assert info.value.method == "GET"

    def test_post_body_and_headers(self, tmp_path: Path) -> None:
        wrapper = self._wrapper(tmp_path)
        page1 = {"records": [{"a": 1}], "_links": self._next(2)}
        body = {"name": "x"}
        with patch.object(wrapper.session, "request") as mock_request:
            mock_request.side_effect = [_ok_response(page1), _ok_response({"records": []})]
            wrapper.get_all_records("/users", "post", body=body, additional_headers={"X-T": "1"})
        first, second = mock_request.call_args_list
        assert first.args[0] == "POST"
        assert second.args[0] == "POST"
        assert first.kwargs["json"] == body
        assert second.kwargs["json"] is None
        assert first.kwargs["headers"]["X-T"] == "1"
        assert second.kwargs["headers"]["X-T"] == "1"

    def test_per_call_retry_config_reaches_every_request(self, tmp_path: Path) -> None:
        wrapper = self._wrapper(tmp_path)
        retry = RetryConfig(enabled=False)
        page1 = {"records": [{"a": 1}], "_links": self._next(2)}
        with (
            patch.object(wrapper.session, "request") as mock_request,
            patch.object(
                wrapper,
                "_execute_request_with_retry",
                wraps=wrapper._execute_request_with_retry,
            ) as spy,
        ):
            mock_request.side_effect = [_ok_response(page1), _ok_response({"records": []})]
            wrapper.get_all_records("/users", retry_config=retry)
        assert spy.call_count == 2
        assert all(call.kwargs["retry_config"] is retry for call in spy.call_args_list)

    def test_per_call_validation_config_applies(self, tmp_path: Path) -> None:
        wrapper = self._wrapper(tmp_path)
        with (
            patch.object(wrapper.session, "request", return_value=_ok_response({"nope": 1})),
            pytest.raises(ResponseValidationError),
        ):
            wrapper.get_all_records(
                "/users", validation_config=ValidationConfig(enabled=True, strict=True)
            )

    def test_strict_valid_second_page_merges(self, tmp_path: Path) -> None:
        wrapper = self._wrapper(
            tmp_path, validation_config=ValidationConfig(enabled=True, strict=True)
        )
        page1 = {"records": [{"a": 1}], "_links": self._next(2)}
        with patch.object(wrapper.session, "request") as mock_request:
            mock_request.side_effect = [_ok_response(page1), _ok_response({"records": [{"a": 2}]})]
            result = wrapper.get_all_records("/users")
        assert result["records"] == [{"a": 1}, {"a": 2}]

    def test_list_response_raises_type_error(self, api_wrapper: APIWrapper) -> None:
        with (
            patch.object(api_wrapper.session, "request", return_value=_ok_response([])),
            pytest.raises(TypeError, match="got list"),
        ):
            api_wrapper.get_all_records("/users")

    def test_missing_records_key_first_page(self, api_wrapper: APIWrapper) -> None:
        with patch.object(
            api_wrapper.session, "request", return_value=_ok_response({"num_records": 0})
        ):
            result = api_wrapper.get_all_records("/users")
        assert result["records"] == []
        assert result["num_records"] == 0

    def test_missing_records_key_later_page(self, api_wrapper: APIWrapper) -> None:
        page1 = {"records": [{"a": 1}], "_links": self._next(2)}
        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_request.side_effect = [_ok_response(page1), _ok_response({"x": 1})]
            result = api_wrapper.get_all_records("/users")
        assert result["records"] == [{"a": 1}]

    def test_max_records_reached_stops_requesting(self, api_wrapper: APIWrapper) -> None:
        page1 = {"records": [{"a": 1}, {"a": 2}], "_links": self._next(3)}
        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_request.return_value = _ok_response(page1)
            result = api_wrapper.get_all_records(
                "/users", pagination_config=PaginationConfig(max_records=2)
            )
        assert mock_request.call_count == 1
        assert result["records"] == [{"a": 1}, {"a": 2}]

    def test_absolute_next_link_used_verbatim(self, api_wrapper: APIWrapper) -> None:
        page1 = {
            "records": [{"a": 1}],
            "_links": {"next": {"href": "https://api.example.com/next"}},
        }
        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_request.side_effect = [_ok_response(page1), _ok_response({"records": []})]
            api_wrapper.get_all_records("/users")
        assert mock_request.call_args_list[1].args[1] == "https://api.example.com/next"

    def test_two_page_log_lines(
        self, api_wrapper: APIWrapper, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        page1 = {"records": [{"a": 1}], "_links": self._next(2)}
        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_request.side_effect = [_ok_response(page1), _ok_response({"records": [{"a": 2}]})]
            api_wrapper.get_all_records("/users")
        debug = _messages(caplog, logging.DEBUG)
        assert "[api] Page 1: 1 records (total: 1)" in debug
        assert "[api] Fetching page 2: https://api.example.com/api/v1/users?start=2" in debug
        assert "[api] Page 2: 1 records (total: 2)" in debug
        assert "[api] Fetched 2 total records across 2 pages" in _messages(caplog, logging.INFO)

    def test_pagination_disabled_log(
        self, api_wrapper: APIWrapper, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        with patch.object(
            api_wrapper.session, "request", return_value=_ok_response({"records": []})
        ):
            api_wrapper.get_all_records("/users", pagination_config=PaginationConfig(enabled=False))
        assert "[api] Pagination disabled, returning first page" in _messages(caplog, logging.DEBUG)

    def test_page_parse_failure_logged(
        self, api_wrapper: APIWrapper, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        bad = _ok_response()
        bad.json.side_effect = ValueError("not json")
        page1 = {"records": [{"a": 1}], "_links": self._next(2)}
        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_request.side_effect = [_ok_response(page1), bad]
            with pytest.raises(TypeError, match="Page 2: failed to parse JSON response"):
                api_wrapper.get_all_records("/users")
        assert "[api] Page 2: failed to parse JSON response" in _messages(caplog, logging.ERROR)

    def test_max_pages_raises_only_when_more_pages(
        self, api_wrapper: APIWrapper, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        pagination = PaginationConfig(max_pages=2)
        more = {"records": [{"a": 2}], "_links": self._next(3)}
        page1 = {"records": [{"a": 1}], "_links": self._next(2)}
        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_request.side_effect = [_ok_response(page1), _ok_response(more)]
            with pytest.raises(PaginationLimitError, match="max_pages limit \\(2\\)"):
                api_wrapper.get_all_records("/users", pagination_config=pagination)
        caplog.clear()
        with patch.object(api_wrapper.session, "request") as mock_request:
            mock_request.side_effect = [_ok_response(page1), _ok_response({"records": []})]
            api_wrapper.get_all_records("/users", pagination_config=pagination)
        assert _messages(caplog, logging.WARNING) == []
