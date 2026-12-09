"""Unit tests for app.api.zones module."""

from unittest.mock import patch

import pytest

from app.api.zones import create_zone, update_zone
from app.core.cache.manager import get_cache_manager


class TestListZones:
    """Test the list_zones function."""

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


class TestCreateZone:
    """Test the create_zone function."""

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
    async def test_create_zone_invalid_latitude(self):
        """Test zone creation with invalid latitude."""
        result = await create_zone("Test", 91.0, -122.4194, 100)

        assert isinstance(result, dict)
        assert "error" in result
        assert "latitude" in result["error"].lower()

    @pytest.mark.asyncio
    async def test_create_zone_invalid_longitude(self):
        """Test zone creation with invalid longitude."""
        result = await create_zone("Test", 37.7749, 181.0, 100)

        assert isinstance(result, dict)
        assert "error" in result
        assert "longitude" in result["error"].lower()

    @pytest.mark.asyncio
    async def test_create_zone_invalid_radius(self):
        """Test zone creation with invalid radius."""
        result = await create_zone("Test", 37.7749, -122.4194, -10)

        assert isinstance(result, dict)
        assert "error" in result
        assert "radius" in result["error"].lower()

    @pytest.mark.asyncio
    async def test_create_zone_zero_radius(self):
        """Test zone creation with zero radius."""
        result = await create_zone("Test", 37.7749, -122.4194, 0)

        assert isinstance(result, dict)
        assert "error" in result
        assert "radius" in result["error"].lower()


class TestUpdateZone:
    """Test the update_zone function."""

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
    async def test_update_zone_no_fields(self):
        """Test zone update with no fields provided."""
        result = await update_zone("home")

        assert isinstance(result, dict)
        assert "error" in result
        assert "field" in result["error"].lower()

    @pytest.mark.asyncio
    async def test_update_zone_invalid_latitude(self):
        """Test zone update with invalid latitude."""
        result = await update_zone("home", latitude=91.0)

        assert isinstance(result, dict)
        assert "error" in result
        assert "latitude" in result["error"].lower()

    @pytest.mark.asyncio
    async def test_update_zone_invalid_longitude(self):
        """Test zone update with invalid longitude."""
        result = await update_zone("home", longitude=181.0)

        assert isinstance(result, dict)
        assert "error" in result
        assert "longitude" in result["error"].lower()

    @pytest.mark.asyncio
    async def test_update_zone_invalid_radius(self):
        """Test zone update with invalid radius."""
        result = await update_zone("home", radius=-10)

        assert isinstance(result, dict)
        assert "error" in result
        assert "radius" in result["error"].lower()


class TestDeleteZone:
    """Test the delete_zone function."""

    @pytest.fixture(autouse=True)
    def mock_config(self):
        """Mock HA_URL and HA_TOKEN for all tests in this class."""
        with (
            patch("app.config.HA_URL", "http://localhost:8123"),
            patch("app.config.HA_TOKEN", "test_token"),
            patch("app.core.decorators.HA_TOKEN", "test_token"),
        ):
            yield
