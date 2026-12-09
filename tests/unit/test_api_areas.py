"""Unit tests for app.api.areas module."""

from unittest.mock import patch

import pytest

from app.api.areas import (
    get_area_entities,
    get_area_summary,
    update_area,
)
from app.core.cache.manager import get_cache_manager


class TestGetAreas:
    """Test the get_areas function."""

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


class TestGetAreaEntities:
    """Test the get_area_entities function."""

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
    async def test_get_area_entities_error(self):
        """Test handling of error when getting entities."""
        area_id = "test_area"
        error_response = {"error": "Connection error"}

        with patch("app.api.areas.get_entities", return_value=error_response):
            result = await get_area_entities(area_id)

            # Should propagate the error from get_entities as a list
            assert isinstance(result, list)
            assert len(result) == 1
            assert isinstance(result[0], dict)
            assert "error" in result[0]


class TestCreateArea:
    """Test the create_area function."""

    @pytest.fixture(autouse=True)
    def mock_config(self):
        """Mock HA_URL and HA_TOKEN for all tests in this class."""
        with (
            patch("app.config.HA_URL", "http://localhost:8123"),
            patch("app.config.HA_TOKEN", "test_token"),
            patch("app.core.decorators.HA_TOKEN", "test_token"),
        ):
            yield


class TestUpdateArea:
    """Test the update_area function."""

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
    async def test_update_area_no_fields_provided(self):
        """Test update with no fields provided."""
        area_id = "living_room"

        result = await update_area(area_id)

        assert isinstance(result, dict)
        assert "error" in result
        assert "At least one field" in result["error"]


class TestDeleteArea:
    """Test the delete_area function."""

    @pytest.fixture(autouse=True)
    def mock_config(self):
        """Mock HA_URL and HA_TOKEN for all tests in this class."""
        with (
            patch("app.config.HA_URL", "http://localhost:8123"),
            patch("app.config.HA_TOKEN", "test_token"),
            patch("app.core.decorators.HA_TOKEN", "test_token"),
        ):
            yield


class TestGetAreaSummary:
    """Test the get_area_summary function."""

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
    async def test_get_area_summary_empty(self):
        """Test summary with no areas."""
        mock_areas = []
        mock_entities = []

        with patch("app.api.areas.get_areas", return_value=mock_areas):
            with patch("app.api.areas.get_entities", return_value=mock_entities):
                result = await get_area_summary()

                assert isinstance(result, dict)
                assert result["total_areas"] == 0
                assert len(result["areas"]) == 0

    @pytest.mark.asyncio
    async def test_get_area_summary_areas_error(self):
        """Test handling of error when getting areas."""
        error_response = {"error": "Connection error"}

        with patch("app.api.areas.get_areas", return_value=error_response):
            result = await get_area_summary()

            # Should propagate the error from get_areas
            assert isinstance(result, dict)
            assert "error" in result

    @pytest.mark.asyncio
    async def test_get_area_summary_entities_error(self):
        """Test handling of error when getting entities."""
        mock_areas = [{"area_id": "living_room", "name": "Living Room"}]
        error_response = {"error": "Connection error"}

        with patch("app.api.areas.get_areas", return_value=mock_areas):
            with patch("app.api.areas.get_entities", return_value=error_response):
                result = await get_area_summary()

                # Should propagate the error from get_entities
                assert isinstance(result, dict)
                assert "error" in result
