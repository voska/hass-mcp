"""Unit tests for app.api.tags module."""

from unittest.mock import patch

import pytest

from app.api.tags import (
    get_tag_automations,
)
from app.core.cache.manager import get_cache_manager


class TestListTags:
    """Test the list_tags function."""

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


class TestCreateTag:
    """Test the create_tag function."""

    @pytest.fixture(autouse=True)
    def mock_config(self):
        """Mock HA_URL and HA_TOKEN for all tests in this class."""
        with (
            patch("app.config.HA_URL", "http://localhost:8123"),
            patch("app.config.HA_TOKEN", "test_token"),
            patch("app.core.decorators.HA_TOKEN", "test_token"),
        ):
            yield


class TestDeleteTag:
    """Test the delete_tag function."""

    @pytest.fixture(autouse=True)
    def mock_config(self):
        """Mock HA_URL and HA_TOKEN for all tests in this class."""
        with (
            patch("app.config.HA_URL", "http://localhost:8123"),
            patch("app.config.HA_TOKEN", "test_token"),
            patch("app.core.decorators.HA_TOKEN", "test_token"),
        ):
            yield


class TestGetTagAutomations:
    """Test the get_tag_automations function."""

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
    async def test_get_tag_automations_success(self):
        """Test successful retrieval of tag automations."""
        mock_automations = [
            {
                "entity_id": "automation.front_door_unlock",
                "state": "on",
                "attributes": {"friendly_name": "Front Door Unlock"},
            }
        ]

        mock_config = {
            "alias": "Front Door Unlock",
            "trigger": [
                {
                    "platform": "tag",
                    "tag_id": "ABC123",
                }
            ],
            "action": [],
        }

        with (
            patch("app.api.tags.get_automations", return_value=mock_automations),
            patch("app.api.tags.get_automation_config", return_value=mock_config),
        ):
            result = await get_tag_automations("ABC123")

            assert isinstance(result, list)
            assert len(result) == 1
            assert result[0]["automation_id"] == "automation.front_door_unlock"
            assert result[0]["alias"] == "Front Door Unlock"
            assert result[0]["enabled"] is True

    @pytest.mark.asyncio
    async def test_get_tag_automations_empty(self):
        """Test when no automations use the tag."""
        mock_automations = [
            {
                "entity_id": "automation.other",
                "state": "on",
                "attributes": {"friendly_name": "Other Automation"},
            }
        ]

        mock_config = {
            "alias": "Other Automation",
            "trigger": [
                {
                    "platform": "state",
                    "entity_id": "light.living_room",
                }
            ],
            "action": [],
        }

        with (
            patch("app.api.tags.get_automations", return_value=mock_automations),
            patch("app.api.tags.get_automation_config", return_value=mock_config),
        ):
            result = await get_tag_automations("ABC123")

            assert isinstance(result, list)
            assert len(result) == 0

    @pytest.mark.asyncio
    async def test_get_tag_automations_multiple_triggers(self):
        """Test when automation has multiple triggers with one tag trigger."""
        mock_automations = [
            {
                "entity_id": "automation.multi_trigger",
                "state": "on",
                "attributes": {"friendly_name": "Multi Trigger"},
            }
        ]

        mock_config = {
            "alias": "Multi Trigger",
            "trigger": [
                {
                    "platform": "state",
                    "entity_id": "light.living_room",
                },
                {
                    "platform": "tag",
                    "tag_id": "ABC123",
                },
            ],
            "action": [],
        }

        with (
            patch("app.api.tags.get_automations", return_value=mock_automations),
            patch("app.api.tags.get_automation_config", return_value=mock_config),
        ):
            result = await get_tag_automations("ABC123")

            assert isinstance(result, list)
            assert len(result) == 1
            assert result[0]["automation_id"] == "automation.multi_trigger"

    @pytest.mark.asyncio
    async def test_get_tag_automations_config_error(self):
        """Test when get_automation_config raises an exception."""
        mock_automations = [
            {
                "entity_id": "automation.error",
                "state": "on",
                "attributes": {"friendly_name": "Error Automation"},
            }
        ]

        with (
            patch("app.api.tags.get_automations", return_value=mock_automations),
            patch("app.api.tags.get_automation_config", side_effect=Exception("Config error")),
        ):
            result = await get_tag_automations("ABC123")

            assert isinstance(result, list)
            assert len(result) == 0

    @pytest.mark.asyncio
    async def test_get_tag_automations_no_entity_id(self):
        """Test when automation has no entity_id."""
        mock_automations = [{"state": "on", "attributes": {"friendly_name": "No Entity ID"}}]

        with patch("app.api.tags.get_automations", return_value=mock_automations):
            result = await get_tag_automations("ABC123")

            assert isinstance(result, list)
            assert len(result) == 0
