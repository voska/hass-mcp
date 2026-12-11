"""Unit tests for the template tool restrictions."""

from unittest.mock import MagicMock, patch

import pytest

from app.api.templates import check_template, scrub_template_result, test_template
from app.core.redact import REDACTED


class TestCheckTemplate:
    @pytest.mark.parametrize(
        "template",
        [
            "{{ states('sensor.temperature') }}",
            "{{ area_name('light.salon') }} {{ device_id('light.salon') }}",
            "{{ states.light | selectattr('state', 'eq', 'on') | list | count }}",
            "{{ state_attr('climate.salon', 'current_temperature') }}",
        ],
    )
    def test_ordinary_templates_run(self, template):
        assert check_template(template) is None

    @pytest.mark.parametrize(
        "template",
        [
            "{{ state_attr('camera.porte', 'access_token') }}",
            "{{ state_attr('camera.porte', 'access' ~ '_to' ~ 'ken') }}",
            "{{ state_attr('camera.porte', 'access' + '_token') }}",
            "{{ states.camera | map(attribute='attributes.entity_picture') | list }}",
            r"{{ state_attr('camera.porte', 'acc\x65ss_tok\x65n') }}",
            "{{ states.sensor.x.attributes.API_KEY }}",
        ],
    )
    def test_templates_naming_credentials_are_refused(self, template):
        assert check_template(template) is not None

    def test_modes(self):
        with patch.dict("os.environ", {"HASS_MCP_TEMPLATES": "off"}):
            assert "disabled" in check_template("{{ 1 }}")
        with patch.dict("os.environ", {"HASS_MCP_TEMPLATES": "unrestricted"}):
            assert check_template("{{ state_attr('camera.x', 'access_token') }}") is None
        with patch.dict("os.environ", {"HASS_MCP_TEMPLATES": "nonsense"}):
            assert check_template("{{ state_attr('camera.x', 'access_token') }}") is not None


class TestScrub:
    def test_long_random_values_are_removed(self):
        token = "ab" * 32
        device_id = "0f" * 16
        assert scrub_template_result(f"[{token!r}, {device_id!r}]") == (
            f"['{REDACTED}', '{device_id}']"
        )

    def test_unrestricted_keeps_everything(self):
        with patch.dict("os.environ", {"HASS_MCP_TEMPLATES": "unrestricted"}):
            assert scrub_template_result("ab" * 32) == "ab" * 32


class TestTool:
    @pytest.mark.asyncio
    async def test_refused_template_is_not_sent(self, mock_httpx_client):
        with (
            patch("app.api.templates.get_client", return_value=mock_httpx_client),
            patch("app.core.decorators.HA_TOKEN", "t"),
        ):
            result = await test_template("{{ state_attr('camera.porte', 'access_token') }}")
        assert "credential" in result["error"]
        mock_httpx_client.post.assert_not_called()

    @pytest.mark.asyncio
    async def test_result_is_scrubbed(self, mock_httpx_client):
        response = MagicMock(status_code=200)
        response.json.return_value = {"result": "{'x': '" + "ab" * 32 + "'}"}
        mock_httpx_client.post.return_value = response
        with (
            patch("app.api.templates.get_client", return_value=mock_httpx_client),
            patch("app.core.decorators.HA_TOKEN", "t"),
        ):
            result = await test_template("{{ states.camera.porte.attributes }}")
        assert "ab" * 32 not in result["result"]
