import pytest
import json
import asyncio
from unittest.mock import patch, MagicMock, AsyncMock, call
import os
import sys
import uuid

# Add the app directory to sys.path
current_dir = os.path.dirname(os.path.abspath(__file__))
parent_dir = os.path.dirname(current_dir)
app_dir = os.path.join(parent_dir, "app")
if app_dir not in sys.path:
    sys.path.insert(0, app_dir)

class TestMCPServer:
    """Test the MCP server functionality."""

    @pytest.mark.parametrize(("domain", "service", "field"), [
        ("_light", "turn_on", "domain"),
        ("..", "test_fixture", "domain"),
        ("light", "turn/on", "service"),
    ])
    async def test_call_service_tool_rejects_invalid_identifiers(self, domain, service, field):
        from app.server import call_service_tool

        with patch("app.hass.get_client", side_effect=AssertionError("Unexpected HA request")) as get_client:
            result = await call_service_tool(domain, service)

        get_client.assert_not_called()
        error = f"Invalid Home Assistant {field}"
        assert result["success"] is False
        assert result["error"] == error
        assert result["affected_entities"] == [{"error": error}]

    @pytest.mark.parametrize("entity_id", ["sensor.room\n", "../test_fixture"])
    async def test_get_entity_rejects_invalid_identifier(self, entity_id):
        from app.server import get_entity

        with patch("app.hass.get_client", side_effect=AssertionError("Unexpected HA request")) as get_client:
            result = await get_entity(entity_id)

        get_client.assert_not_called()
        assert result == {"error": "Invalid Home Assistant entity ID"}

    @pytest.mark.parametrize("entity_id", ["binary__sensor.room", "../test_fixture"])
    async def test_entity_action_rejects_invalid_derived_domain(self, entity_id):
        from app.server import entity_action

        with patch("app.hass.get_client", side_effect=AssertionError("Unexpected HA request")) as get_client:
            result = await entity_action(entity_id, "on")

        get_client.assert_not_called()
        assert result == [{"error": "Invalid Home Assistant domain"}]

    @pytest.mark.parametrize(("entity_id", "action"), [
        ("cover.garage", "toggle"),
        (" Cover.garage ", " TOGGLE "),
    ])
    async def test_entity_action_rejects_cover_toggle(self, entity_id, action):
        from app.server import entity_action

        with patch("app.hass.get_client", side_effect=AssertionError("Unexpected HA request")) as get_client:
            result = await entity_action(entity_id, action)

        get_client.assert_not_called()
        assert "call_service_tool" in result["error"]
        assert "cover.open_cover" in result["error"]
        assert "cover.close_cover" in result["error"]

    @pytest.mark.parametrize(("domain", "service", "data"), [
        ("cover", "toggle", {"entity_id": "cover.garage"}),
        (" Cover ", " TOGGLE ", {"entity_id": "cover.garage"}),
        ("homeassistant", "toggle", {"entity_id": "cover.garage"}),
        ("homeassistant", "toggle", {"entity_id": ["light.kitchen", "Cover.Garage"]}),
        ("homeassistant", "toggle", {"entity_id": "light.kitchen, cover.garage"}),
        ("homeassistant", "toggle", {"target": {"entity_id": "cover.garage"}}),
        ("homeassistant", "toggle", {"target": {"entity_id": ["light.kitchen", "Cover.Garage"]}}),
    ])
    async def test_call_service_tool_rejects_cover_toggle(self, domain, service, data):
        from app.server import call_service_tool

        with patch("app.hass.get_client", side_effect=AssertionError("Unexpected HA request")) as get_client:
            result = await call_service_tool(domain, service, data)

        get_client.assert_not_called()
        assert result["success"] is False
        assert "cover.open_cover" in result["error"]
        assert "cover.close_cover" in result["error"]
        if "target" in data:
            assert "entity_id at the top level of data" in result["error"]
            assert "target is not supported for this call" in result["error"]
        assert result["affected_entities"] == [{"error": result["error"]}]

    @pytest.mark.parametrize("service", ["toggle", "turn_on", "turn_off"])
    @pytest.mark.parametrize("target", [{"entity_id": "light.kitchen"}, {}, None])
    async def test_call_service_tool_rejects_homeassistant_target(self, service, target):
        from app.server import call_service_tool

        with patch("app.server.call_service", new=AsyncMock(return_value=[])) as call_service:
            result = await call_service_tool("homeassistant", service, {"target": target})

        assert result["success"] is False
        call_service.assert_not_called()
        assert "entity_id at the top level of data" in result["error"]
        assert "target is not supported for this call" in result["error"]
        assert result["affected_entities"] == [{"error": result["error"]}]

    @pytest.mark.parametrize(("domain", "service", "data"), [
        ("cover", "open_cover", {"entity_id": "cover.garage"}),
        ("cover", "close_cover", {"entity_id": "cover.garage"}),
        ("light", "toggle", {"entity_id": "light.kitchen"}),
        ("homeassistant", "toggle", {"entity_id": "light.kitchen"}),
        ("homeassistant", "toggle", {"entity_id": "light.kitchen, light.hall"}),
        ("homeassistant", "turn_on", {"entity_id": "light.kitchen"}),
        ("homeassistant", "turn_off", {"entity_id": "light.kitchen"}),
        ("notify", "family", {"message": "Dinner", "target": ["kitchen"]}),
    ])
    async def test_call_service_tool_allows_directional_and_other_toggles(self, domain, service, data):
        from app.server import call_service_tool

        with patch("app.server.call_service", new=AsyncMock(return_value=[])) as call_service:
            result = await call_service_tool(domain, service, data)

        call_service.assert_awaited_once_with(domain, service, data)
        assert result["success"] is True

    async def test_entity_action_toggles_light(self):
        from app.server import entity_action

        with patch("app.server.call_service", new=AsyncMock(return_value=[])) as call_service:
            await entity_action("light.kitchen", "toggle")

        call_service.assert_awaited_once_with("light", "toggle", {"entity_id": "light.kitchen"})

    @pytest.mark.parametrize("limit", [0, -1])
    async def test_list_entities_rejects_non_positive_limit(self, limit):
        from app.server import list_entities
        from mcp.server.fastmcp.exceptions import ToolError

        with patch("app.hass.get_client", side_effect=AssertionError("Unexpected HA request")):
            with pytest.raises(ToolError, match="limit must be positive"):
                await list_entities(limit=limit)

    @pytest.mark.parametrize("limit", [0, -1])
    async def test_search_entities_tool_rejects_non_positive_limit(self, limit):
        from app.server import search_entities_tool

        with patch("app.hass.get_client", side_effect=AssertionError("Unexpected HA request")):
            result = await search_entities_tool(query="kitchen", limit=limit)

        assert result == {
            "error": "limit must be positive",
            "count": 0,
            "results": [],
            "domains": {},
        }
    
    def test_server_version(self):
        """Test that the server has a version attribute."""
        # Import the server module directly without mocking
        # This ensures we're testing the actual code
        from app.server import mcp
        
        # All MCP servers should have a name, and it should be "Hass-MCP"
        assert hasattr(mcp, "name")
        assert mcp.name == "Hass-MCP"

    def test_async_handler_decorator(self):
        """Test the async_handler decorator."""
        # Import the decorator
        from app.server import async_handler
        
        # Create a test async function
        async def test_func(arg1, arg2=None):
            return f"{arg1}_{arg2}"
        
        # Apply the decorator
        decorated_func = async_handler("test_command")(test_func)
        
        # Run the decorated function
        result = asyncio.run(decorated_func("val1", arg2="val2"))
        
        # Verify the result
        assert result == "val1_val2"
    
    def test_tool_functions_exist(self):
        """Test that tool functions exist in the server module."""
        # Import the server module directly
        import app.server
        
        # List of expected tool functions
        expected_tools = [
            "get_version",
            "get_entity", 
            "list_entities",
            "entity_action",
            "domain_summary_tool",  # Domain summaries tool
            "call_service_tool",
            "restart_ha",
            "list_automations"
        ]
        
        # Check that each expected tool function exists
        for tool_name in expected_tools:
            assert hasattr(app.server, tool_name)
            assert callable(getattr(app.server, tool_name))
    
    def test_resource_functions_exist(self):
        """Test that resource functions exist in the server module."""
        # Import the server module directly
        import app.server
        
        # List of expected resource functions - Use only the ones actually in server.py
        expected_resources = [
            "get_entity_resource", 
            "get_entity_resource_detailed",
            "get_all_entities_resource", 
            "list_states_by_domain_resource",     # Domain-specific resource
            "search_entities_resource_with_limit"  # Search resource with limit parameter
        ]
        
        # Check that each expected resource function exists
        for resource_name in expected_resources:
            assert hasattr(app.server, resource_name)
            assert callable(getattr(app.server, resource_name))
            
    @pytest.mark.parametrize("response", [
        {"error": "HTTP error: 404 - Not Found"},
        [{"error": "HTTP error: 404 - Not Found"}],
    ])
    async def test_list_automations_error_handling(self, response):
        from mcp.server.fastmcp.exceptions import ToolError
        from app.server import list_automations

        with patch("app.server.get_automations", return_value=response):
            with pytest.raises(ToolError) as exc:
                await list_automations()
        assert str(exc.value) == "HTTP error: 404 - Not Found"

    async def test_list_automations_redacts_unexpected_error(self):
        from mcp.server.fastmcp.exceptions import ToolError
        from app.server import list_automations

        error = RuntimeError("Unexpected error: mock_token_for_tests")
        with patch("app.server.get_automations", side_effect=error):
            with pytest.raises(ToolError) as exc:
                await list_automations()
        assert str(exc.value) == "Unexpected error: ***"

    @pytest.mark.parametrize("automations", [
        [],
        [{
            "id": "morning_lights",
            "entity_id": "automation.morning_lights",
            "state": "on",
            "alias": "Turn on lights in the morning",
        }],
    ])
    async def test_list_automations_success(self, automations):
        from app.server import list_automations

        with patch("app.server.get_automations", return_value=automations):
            assert await list_automations() == automations

    def test_tools_have_proper_docstrings(self):
        """Test that tool functions have proper docstrings"""
        # Import the server module directly
        import app.server
        
        # List of expected tool functions
        tool_functions = [
            "get_version",
            "get_entity", 
            "list_entities",
            "entity_action",
            "domain_summary_tool",
            "call_service_tool",
            "restart_ha",
            "list_automations",
            "get_automation_config",
            "get_script_config",
            "search_entities_tool", 
            "system_overview",
            "get_error_log",
            "get_history_range",
            "get_statistics",
            "get_statistics_range",
            "list_dashboards",
            "get_dashboard_config",
            "set_dashboard_config",
            "add_card",
            "update_card",
            "remove_card",
            "move_card",
            "add_view",
            "remove_view",
            "update_view",
            "list_view_sections",
            "list_dashboard_backups",
            "restore_dashboard",
        ]
        
        # Check that each tool function has a proper docstring and exists
        for tool_name in tool_functions:
            assert hasattr(app.server, tool_name), f"{tool_name} function missing"
            tool_function = getattr(app.server, tool_name)
            assert tool_function.__doc__ is not None, f"{tool_name} missing docstring"
            assert len(tool_function.__doc__.strip()) > 10, f"{tool_name} has insufficient docstring"
    
    def test_prompt_functions_exist(self):
        """Test that prompt functions exist in the server module."""
        # Import the server module directly
        import app.server
        
        # List of expected prompt functions
        expected_prompts = [
            "create_automation",
            "debug_automation",
            "troubleshoot_entity"
        ]
        
        # Check that each expected prompt function exists
        for prompt_name in expected_prompts:
            assert hasattr(app.server, prompt_name)
            assert callable(getattr(app.server, prompt_name))
            
    @pytest.mark.asyncio
    async def test_search_entities_resource(self):
        """Test the search_entities_tool function"""
        from app.server import search_entities_tool
        
        # Mock the get_entities function with test data
        mock_entities = [
            {"entity_id": "light.living_room", "state": "on", "attributes": {"friendly_name": "Living Room Light", "brightness": 255}},
            {"entity_id": "light.kitchen", "state": "off", "attributes": {"friendly_name": "Kitchen Light"}}
        ]
        
        with patch("app.server.get_entities", return_value=mock_entities) as mock_get:
            # Test search with a valid query
            result = await search_entities_tool(query="living")
            
            # Verify the function was called with the right parameters including lean format
            mock_get.assert_called_once_with(search_query="living", limit=20, lean=True)
            
            # Check that the result contains the expected entity data
            assert result["count"] == 2
            assert any(e["entity_id"] == "light.living_room" for e in result["results"])
            assert result["query"] == "living"
            
            # Check that domain counts are included
            assert "domains" in result
            assert "light" in result["domains"]
            
            # Test with empty query (returns all entities instead of error)
            result = await search_entities_tool(query="")
            assert "error" not in result
            assert result["count"] > 0
            assert "all entities (no filtering)" in result["query"]
            
            # Test that simplified representation includes domain-specific attributes
            result = await search_entities_tool(query="living")
            assert any("brightness" in e for e in result["results"])
            
            # Test with custom limit as an integer
            mock_get.reset_mock()
            result = await search_entities_tool(query="light", limit=5)
            mock_get.assert_called_once_with(search_query="light", limit=5, lean=True)
            
            # Test with a different limit to ensure it's respected
            mock_get.reset_mock()
            result = await search_entities_tool(query="light", limit=10)
            mock_get.assert_called_once_with(search_query="light", limit=10, lean=True)
            
    @pytest.mark.asyncio
    async def test_search_entities_tool_drops_trailing_kind_word(self):
        """A search with no match tries again without the last kind word, in its domain"""
        from app.server import search_entities_tool

        ceiling = {"entity_id": "light.kitchen_ceiling", "state": "on",
                    "attributes": {"friendly_name": "Kitchen Ceiling"}}

        with patch("app.server.get_entities", side_effect=[[], [ceiling]]) as mock_get:
            result = await search_entities_tool(query="Kitchen Ceiling Light")

        assert mock_get.call_args_list == [
            call(search_query="Kitchen Ceiling Light", limit=20, lean=True),
            call(domain="light", search_query="kitchen ceiling", limit=20, lean=True),
        ]
        assert result["count"] == 1
        assert result["results"][0]["entity_id"] == "light.kitchen_ceiling"
        assert result["query"] == "Kitchen Ceiling Light"

    @pytest.mark.asyncio
    async def test_search_entities_tool_kind_word_maps_to_domain(self):
        """An alias such as "lamp" searches the light domain"""
        from app.server import search_entities_tool

        with patch("app.server.get_entities", side_effect=[[], []]) as mock_get:
            result = await search_entities_tool(query="desk lamp", limit=5)

        assert mock_get.call_args_list[1] == call(
            domain="light", search_query="desk", limit=5, lean=True)
        assert result["count"] == 0

    @pytest.mark.asyncio
    async def test_search_entities_tool_no_retry(self):
        """A match, a one-word query or no kind word at the end means one search only"""
        from app.server import search_entities_tool

        kitchen = {"entity_id": "light.kitchen_light", "state": "off",
                   "attributes": {"friendly_name": "Kitchen Light"}}
        for query, first in (("kitchen light", [kitchen]), ("light", []), ("back porch", [])):
            with patch("app.server.get_entities", return_value=first) as mock_get:
                await search_entities_tool(query=query)
            mock_get.assert_called_once_with(search_query=query, limit=20, lean=True)

    @pytest.mark.asyncio
    async def test_search_entities_resource_drops_trailing_kind_word(self):
        """The search resource tries again the same way as the tool"""
        from app.server import search_entities_resource_with_limit

        fan = {"entity_id": "fan.bedroom", "state": "off",
               "attributes": {"friendly_name": "Bedroom"}}
        with patch("app.server.get_entities", side_effect=[[], [fan]]) as mock_get:
            result = await search_entities_resource_with_limit("bedroom fan", "10")

        assert mock_get.call_args_list[1] == call(
            domain="fan", search_query="bedroom", limit=10, lean=True)
        assert "fan.bedroom" in result

    @pytest.mark.asyncio
    async def test_domain_summary_tool(self):
        """Test the domain_summary_tool function"""
        from app.server import domain_summary_tool
        
        # Mock the summarize_domain function
        mock_summary = {
            "domain": "light",
            "total_count": 2,
            "state_distribution": {"on": 1, "off": 1},
            "examples": {
                "on": [{"entity_id": "light.living_room", "friendly_name": "Living Room Light"}],
                "off": [{"entity_id": "light.kitchen", "friendly_name": "Kitchen Light"}]
            },
            "common_attributes": [("friendly_name", 2), ("brightness", 1)]
        }
        
        with patch("app.server.summarize_domain", return_value=mock_summary) as mock_summarize:
            # Test the function
            result = await domain_summary_tool(domain="light", example_limit=3)
            
            # Verify the function was called with the right parameters
            mock_summarize.assert_called_once_with("light", 3)
            
            # Check that the result matches the mock data
            assert result == mock_summary
            
    @pytest.mark.asyncio        
    async def test_get_entity_with_field_filtering(self):
        """Test the get_entity function with field filtering"""
        from app.server import get_entity
        
        # Mock entity data
        mock_entity = {
            "entity_id": "light.living_room",
            "state": "on",
            "attributes": {
                "friendly_name": "Living Room Light",
                "brightness": 255,
                "color_temp": 370
            }
        }
        
        # Mock filtered entity data
        mock_filtered = {
            "entity_id": "light.living_room",
            "state": "on"
        }
        
        # Set up mock for get_entity_state to handle different calls
        with patch("app.server.get_entity_state") as mock_get_state:
            # Configure mock to return different responses based on parameters
            mock_get_state.return_value = mock_filtered
            
            # Test with field filtering
            result = await get_entity(entity_id="light.living_room", fields=["state"])
            
            # Verify the function call with fields parameter
            mock_get_state.assert_called_with("light.living_room", fields=["state"])
            assert result == mock_filtered
            
            # Test with detailed=True
            mock_get_state.reset_mock()
            mock_get_state.return_value = mock_entity
            result = await get_entity(entity_id="light.living_room", detailed=True)
            
            # Verify the function call with detailed parameter
            mock_get_state.assert_called_with("light.living_room", lean=False)
            assert result == mock_entity
            
            # Test default lean mode
            mock_get_state.reset_mock()
            mock_get_state.return_value = mock_filtered
            result = await get_entity(entity_id="light.living_room")
            
            # Verify the function call with lean=True parameter
            mock_get_state.assert_called_with("light.living_room", lean=True)
            assert result == mock_filtered

    @pytest.mark.asyncio
    async def test_call_service_tool_returns_dict(self):
        """call_service_tool must always return a dict, never a raw list from HA."""
        from app.server import call_service_tool

        with patch("app.server.call_service") as mock_call_service:
            # Empty list response (e.g., automation.reload)
            mock_call_service.return_value = []

            result = await call_service_tool(domain="automation", service="reload")

            assert isinstance(result, dict), "call_service_tool must return a dict"
            assert result["success"] is True
            assert result["domain"] == "automation"
            assert result["service"] == "reload"
            assert result["affected_entities"] == []

            # List of affected entities (e.g., light.turn_on)
            mock_call_service.reset_mock()
            mock_affected_entities = [
                {"entity_id": "light.living_room", "state": "on"},
                {"entity_id": "light.kitchen", "state": "on"},
            ]
            mock_call_service.return_value = mock_affected_entities

            result = await call_service_tool(
                domain="light",
                service="turn_on",
                data={"entity_id": "light.living_room"},
            )

            assert isinstance(result, dict)
            assert result["success"] is True
            assert result["domain"] == "light"
            assert result["service"] == "turn_on"
            assert result["affected_entities"] == mock_affected_entities
            assert len(result["affected_entities"]) == 2

    @pytest.mark.asyncio
    async def test_call_service_tool_with_data(self):
        """call_service_tool passes data through to the underlying service call."""
        from app.server import call_service_tool

        with patch("app.server.call_service") as mock_call_service:
            mock_call_service.return_value = [{"entity_id": "fan.bedroom", "state": "on"}]

            result = await call_service_tool(
                domain="fan",
                service="set_percentage",
                data={"entity_id": "fan.bedroom", "percentage": 50},
            )

            mock_call_service.assert_called_once_with(
                "fan", "set_percentage", {"entity_id": "fan.bedroom", "percentage": 50}
            )
            assert result["success"] is True

    @pytest.mark.asyncio
    async def test_add_card_tool_delegates(self):
        """add_card tool forwards its args to app.lovelace.add_card."""
        from app.server import add_card

        with patch("app.lovelace.add_card", new=AsyncMock(return_value={"success": True})) as mock_add:
            card = {"type": "markdown", "content": "hi"}
            result = await add_card(url_path="test-dash", view=0, card=card)

            mock_add.assert_called_once_with(
                "test-dash", view=0, card=card, position=None, section=None, dry_run=False
            )
            assert result == {"success": True}

    @pytest.mark.asyncio
    async def test_set_dashboard_config_tool_delegates(self):
        """set_dashboard_config tool forwards args (including dry_run) through."""
        from app.server import set_dashboard_config

        with patch("app.lovelace.set_dashboard_config", new=AsyncMock(return_value={"dry_run": True})) as mock_set:
            cfg = {"views": []}
            result = await set_dashboard_config(url_path=None, config=cfg, dry_run=True)

            mock_set.assert_called_once_with(None, cfg, dry_run=True)
            assert result == {"dry_run": True}

    @pytest.mark.asyncio
    async def test_list_dashboards_tool_delegates(self):
        """list_dashboards tool returns whatever app.lovelace.list_dashboards yields."""
        from app.server import list_dashboards

        sentinel = [{"url_path": None, "title": "Overview", "mode": "storage"}]
        with patch("app.lovelace.list_dashboards", new=AsyncMock(return_value=sentinel)):
            result = await list_dashboards()
            assert result == sentinel


class TestHoursValidation:
    """Tool-layer coverage: the app.hass hours check surfaces as a clean
    error result, with no HA call."""

    @pytest.mark.parametrize("hours", [0, -24])
    async def test_get_history_rejects_non_positive_hours(self, hours):
        from app.server import get_history

        with patch("app.hass.get_client", side_effect=AssertionError("Unexpected HA request")):
            result = await get_history("light.living_room", hours=hours)

        assert result == {
            "entity_id": "light.living_room",
            "error": "hours must be positive",
            "states": [],
            "count": 0,
        }

    @pytest.mark.parametrize("hours", [0, -1])
    async def test_get_statistics_rejects_non_positive_hours(self, hours):
        from app.server import get_statistics

        with patch("app.hass.get_client", side_effect=AssertionError("Unexpected HA request")):
            result = await get_statistics("sensor.power", hours=hours)

        assert result == {
            "entity_id": "sensor.power",
            "error": "hours must be positive",
            "statistics": [],
        }

    @pytest.mark.asyncio
    async def test_entity_action_normalizes_and_keeps_explicit_entity(self):
        from app.server import entity_action

        with patch(
            "app.server.call_service", new=AsyncMock(return_value=[])
        ) as call_service:
            await entity_action(
                " Light.Kitchen ",
                "ON",
                {"entity_id": "lock.front_door", "brightness": 10},
            )
        call_service.assert_awaited_once_with(
            "light",
            "turn_on",
            {"entity_id": "light.kitchen", "brightness": 10},
        )
