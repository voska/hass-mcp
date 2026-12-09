"""Unit tests for app.api.blueprints module."""

from unittest.mock import patch

import pytest

from app.api.blueprints import (
    create_automation_from_blueprint,
)
from app.core.cache.manager import get_cache_manager


class TestListBlueprints:
    """Test the list_blueprints function."""

    @pytest.fixture(autouse=True)
    def mock_config(self):
        """Mock HA_URL and HA_TOKEN for all tests in this class."""
        with (
            patch("app.config.HA_URL", "http://localhost:8123"),
            patch("app.config.HA_TOKEN", "test_token"),
            patch("app.core.decorators.HA_TOKEN", "test_token"),
        ):
            yield

    @pytest.fixture(autouse=True)
    async def clear_cache(self):
        """Clear cache before each test to ensure isolation."""
        cache = await get_cache_manager()
        await cache.clear()
        yield
        await cache.clear()


class TestGetBlueprint:
    """Test the get_blueprint function."""

    @pytest.fixture(autouse=True)
    def mock_config(self):
        """Mock HA_URL and HA_TOKEN for all tests in this class."""
        with (
            patch("app.config.HA_URL", "http://localhost:8123"),
            patch("app.config.HA_TOKEN", "test_token"),
            patch("app.core.decorators.HA_TOKEN", "test_token"),
        ):
            yield


class TestImportBlueprint:
    """Test the import_blueprint function."""

    @pytest.fixture(autouse=True)
    def mock_config(self):
        """Mock HA_URL and HA_TOKEN for all tests in this class."""
        with (
            patch("app.config.HA_URL", "http://localhost:8123"),
            patch("app.config.HA_TOKEN", "test_token"),
            patch("app.core.decorators.HA_TOKEN", "test_token"),
        ):
            yield


class TestCreateAutomationFromBlueprint:
    """Test the create_automation_from_blueprint function."""

    @pytest.fixture(autouse=True)
    def mock_config(self):
        """Mock HA_URL and HA_TOKEN for all tests in this class."""
        with (
            patch("app.config.HA_URL", "http://localhost:8123"),
            patch("app.config.HA_TOKEN", "test_token"),
            patch("app.core.decorators.HA_TOKEN", "test_token"),
        ):
            yield

    @pytest.mark.asyncio
    async def test_create_automation_from_blueprint_success(self):
        """Test successful automation creation from blueprint."""
        mock_blueprint = {
            "path": "motion_light",
            "domain": "automation",
            "name": "Motion Light",
            "metadata": {
                "input": {
                    "motion_entity": {"selector": {"entity": {"domain": "binary_sensor"}}},
                    "light_entity": {"selector": {"entity": {"domain": "light"}}},
                }
            },
        }

        mock_automation_response = {
            "automation_id": "automation_12345",
            "status": "created",
        }

        with (
            patch("app.api.blueprints.get_blueprint", return_value=mock_blueprint),
            patch("app.api.blueprints.create_automation", return_value=mock_automation_response),
        ):
            result = await create_automation_from_blueprint(
                "motion_light",
                inputs={
                    "motion_entity": "binary_sensor.motion",
                    "light_entity": "light.living_room",
                },
                domain="automation",
            )

            assert isinstance(result, dict)
            assert result["automation_id"] == "automation_12345"
            assert result["status"] == "created"

    @pytest.mark.asyncio
    async def test_create_automation_from_blueprint_with_automation_id(self):
        """Test automation creation with provided automation_id."""
        mock_blueprint = {
            "path": "motion_light",
            "domain": "automation",
            "name": "Motion Light",
            "metadata": {"input": {}},
        }

        mock_automation_response = {
            "automation_id": "custom_automation_id",
            "status": "created",
        }

        with (
            patch("app.api.blueprints.get_blueprint", return_value=mock_blueprint),
            patch("app.api.blueprints.create_automation", return_value=mock_automation_response),
        ):
            result = await create_automation_from_blueprint(
                "motion_light",
                inputs={
                    "automation_id": "custom_automation_id",
                    "motion_entity": "binary_sensor.motion",
                },
                domain="automation",
            )

            assert isinstance(result, dict)
            assert result["automation_id"] == "custom_automation_id"

    @pytest.mark.asyncio
    async def test_create_automation_from_blueprint_blueprint_error(self):
        """Test error handling when blueprint retrieval fails."""
        mock_blueprint_error = {"error": "Blueprint not found"}

        with patch("app.api.blueprints.get_blueprint", return_value=mock_blueprint_error):
            result = await create_automation_from_blueprint(
                "nonexistent", inputs={"motion_entity": "binary_sensor.motion"}, domain="automation"
            )

            assert isinstance(result, dict)
            assert "error" in result
            assert result["error"] == "Blueprint not found"

    @pytest.mark.asyncio
    async def test_create_automation_from_blueprint_no_domain(self):
        """Test automation creation without domain, extracting from blueprint."""
        mock_blueprint = {
            "path": "motion_light",
            "domain": "automation",
            "name": "Motion Light",
            "metadata": {"input": {}},
        }

        mock_automation_response = {
            "automation_id": "automation_12345",
            "status": "created",
        }

        with (
            patch("app.api.blueprints.get_blueprint", return_value=mock_blueprint),
            patch("app.api.blueprints.create_automation", return_value=mock_automation_response),
        ):
            result = await create_automation_from_blueprint(
                "motion_light", inputs={"motion_entity": "binary_sensor.motion"}
            )

            assert isinstance(result, dict)
            assert result["automation_id"] == "automation_12345"

    @pytest.mark.asyncio
    async def test_create_automation_from_blueprint_auto_generate_id(self):
        """Test that automation_id is auto-generated if not provided."""
        mock_blueprint = {
            "path": "motion_light",
            "domain": "automation",
            "name": "Motion Light",
            "metadata": {"input": {}},
        }

        mock_automation_response = {
            "automation_id": "automation_abcdef12",
            "status": "created",
        }

        with (
            patch("app.api.blueprints.get_blueprint", return_value=mock_blueprint),
            patch("app.api.blueprints.create_automation", return_value=mock_automation_response),
        ):
            result = await create_automation_from_blueprint(
                "motion_light",
                inputs={"motion_entity": "binary_sensor.motion"},
                domain="automation",
            )

            assert isinstance(result, dict)
            assert "automation_id" in result

    @pytest.mark.asyncio
    async def test_create_automation_from_blueprint_automation_error(self):
        """Test error handling when automation creation fails."""
        mock_blueprint = {
            "path": "motion_light",
            "domain": "automation",
            "name": "Motion Light",
            "metadata": {"input": {}},
        }

        mock_automation_error = {"error": "Invalid automation config"}

        with (
            patch("app.api.blueprints.get_blueprint", return_value=mock_blueprint),
            patch("app.api.blueprints.create_automation", return_value=mock_automation_error),
        ):
            result = await create_automation_from_blueprint(
                "motion_light",
                inputs={"motion_entity": "binary_sensor.motion"},
                domain="automation",
            )

            assert isinstance(result, dict)
            assert "error" in result
