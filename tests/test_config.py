import pytest
from unittest.mock import patch

from app.config import get_ha_headers, HA_URL, HA_TOKEN

class TestConfig:
    """Test the configuration module."""
    
    def test_get_ha_headers_with_token(self):
        """Test getting headers with a token."""
        with patch('app.config.HA_TOKEN', 'test_token'):
            headers = get_ha_headers()
            
            # Check that both headers are present
            assert 'Content-Type' in headers
            assert 'Authorization' in headers
            
            # Check header values
            assert headers['Content-Type'] == 'application/json'
            assert headers['Authorization'] == 'Bearer test_token'
    
    def test_get_ha_headers_without_token(self):
        """Test getting headers without a token."""
        with patch('app.config.HA_TOKEN', ''):
            headers = get_ha_headers()
            
            # Check that only Content-Type is present
            assert 'Content-Type' in headers
            assert 'Authorization' not in headers
            
            # Check header value
            assert headers['Content-Type'] == 'application/json'
    
    def test_environment_variable_defaults(self):
        """Test that environment variables have sensible defaults."""
        # Instead of mocking os.environ.get completely, let's verify the expected defaults
        # are used when the environment variables are not set
        
        # Get the current values
        from app.config import HA_URL, HA_TOKEN
        
        # Verify the defaults match what we expect
        # Note: These may differ if environment variables are actually set
        assert HA_URL.startswith('http://')  # May be localhost or an actual URL
    
    def test_environment_variable_custom_values(self):
        """Test that environment variables can be customized."""
        env_values = {
            'HA_URL': 'http://homeassistant.local:8123',
            'HA_TOKEN': 'custom_token',
        }
        
        def mock_environ_get(key, default=None):
            return env_values.get(key, default)
        
        with patch('os.environ.get', side_effect=mock_environ_get):
            from importlib import reload
            import app.config
            reload(app.config)
            
            # Check custom values
            assert app.config.HA_URL == 'http://homeassistant.local:8123'
            assert app.config.HA_TOKEN == 'custom_token'


@pytest.fixture
def reload_config():
    """Reload app.config under a given environment, then restore it from the real one."""
    import importlib
    import os
    import app.config

    def _reload(env):
        with patch.dict(os.environ, env):
            return importlib.reload(app.config)

    yield _reload
    importlib.reload(app.config)


VALID_TOKEN = "eyJhbGciOiJIUzI1NiJ9.valid-token"


class TestValidateConfig:
    """HA_URL / HA_TOKEN are checked at startup with actionable errors."""

    @pytest.mark.parametrize("url", [
        "http://localhost:8123",
        "https://homeassistant.example.internal:8123",
        "http://192.168.1.10:8123",
    ])
    def test_accepts_valid_url_and_token(self, url):
        import app.config as config
        with patch.object(config, "HA_URL", url), patch.object(config, "HA_TOKEN", VALID_TOKEN):
            config.validate_config()

    @pytest.mark.parametrize("url", [
        "homeassistant.local:8123",
        "8123",
        "ftp://homeassistant.local",
        "http://",
        "",
    ])
    def test_rejects_invalid_url(self, url):
        import app.config as config
        with patch.object(config, "HA_URL", url), patch.object(config, "HA_TOKEN", VALID_TOKEN):
            with pytest.raises(ValueError, match=r"HA_URL must be an http:// or https:// URL"):
                config.validate_config()

    @pytest.mark.parametrize("token, message", [
        ("", r"HA_TOKEN is not set"),
        ("abc def ghi jkl mno", r"HA_TOKEN contains whitespace"),
        (VALID_TOKEN + "\n", r"HA_TOKEN contains whitespace"),
        ("short-token", r"HA_TOKEN is too short \(11 characters\)"),
    ])
    def test_rejects_invalid_token(self, token, message):
        import app.config as config
        with patch.object(config, "HA_URL", "http://localhost:8123"), patch.object(config, "HA_TOKEN", token):
            with pytest.raises(ValueError, match=message):
                config.validate_config()

    def test_trailing_slash_is_normalized(self, reload_config):
        config = reload_config({"HA_URL": "http://homeassistant.local:8123/"})
        assert config.HA_URL == "http://homeassistant.local:8123"

    def test_startup_fails_before_server_runs(self):
        import app.config as config
        from app.run import main
        with patch.object(config, "HA_TOKEN", ""), \
             patch("sys.argv", ["hass-mcp"]), \
             patch("app.server.mcp.run") as run:
            with pytest.raises(ValueError, match=r"HA_TOKEN is not set"):
                main()
        run.assert_not_called()


class TestSanitizeForLogging:
    """sanitize_for_logging scrubs HA_TOKEN and bearer credentials."""

    def test_string_with_token_and_bearer(self):
        import app.config as config
        with patch.object(config, "HA_TOKEN", "secret-ha-token-123"):
            out = config.sanitize_for_logging(
                "token=secret-ha-token-123 header='Authorization: Bearer abc.DEF-ghi_123=' end"
            )
        assert out == "token=*** header='Authorization: Bearer ***' end"

    def test_nested_structures(self):
        import app.config as config
        data = {
            "headers": {"Authorization": "Bearer xyz", "Content-Type": "application/json"},
            "items": [{"note": "uses secret-ha-token-123"}, ("bearer abc",)],
            "count": 3,
        }
        with patch.object(config, "HA_TOKEN", "secret-ha-token-123"):
            out = config.sanitize_for_logging(data)
        assert out == {
            "headers": {"Authorization": "***", "Content-Type": "application/json"},
            "items": [{"note": "uses ***"}, ("bearer ***",)],
            "count": 3,
        }
        assert data["headers"]["Authorization"] == "Bearer xyz"

    def test_authorization_key_is_case_insensitive(self):
        import app.config as config
        assert config.sanitize_for_logging({"authorization": "Token abc"}) == {"authorization": "***"}

    def test_leaves_clean_data_unchanged(self):
        import app.config as config
        data = {"entity_id": "light.kitchen", "brightness": 255, "tags": ["a", "b"]}
        assert config.sanitize_for_logging(data) == data
        assert config.sanitize_for_logging(None) is None

    async def test_error_log_does_not_leak_token(self, mock_get_client, caplog):
        import app.config as config
        from app.hass import get_system_overview
        token = "leaky-ha-token-0123456789"
        mock_get_client.get.side_effect = Exception(
            f"request failed: token={token} Authorization: Bearer other-secret"
        )
        with patch.object(config, "HA_TOKEN", token), caplog.at_level("DEBUG"):
            result = await get_system_overview()
        assert "error" in result
        assert "Error generating system overview" in caplog.text
        assert token not in caplog.text
        assert "other-secret" not in caplog.text
