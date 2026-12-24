import asyncio

import httpx

from app import config, hass


def test_error_log_scrubs_response_and_failure(caplog, mock_httpx_client):
    secret = config.HA_TOKEN
    mock_httpx_client.__aenter__.return_value = mock_httpx_client
    get = mock_httpx_client.get
    get.return_value = httpx.Response(200, text=f"ERROR {secret} Bearer unrelated.key")
    result = asyncio.run(hass.get_hass_error_log())
    assert "ERROR" in result["log_text"]
    assert secret not in str(result)
    assert "unrelated.key" not in str(result)
    get.side_effect = RuntimeError(f"failed {secret}")
    failure = asyncio.run(hass.get_hass_error_log())
    assert "failed" in failure["error"]
    assert secret not in str(failure) + caplog.text


def test_decorated_exception():
    @hass.handle_api_errors
    async def broken() -> str:
        raise RuntimeError(f"failed {config.HA_TOKEN}")

    result = asyncio.run(broken())
    assert "failed" in result
    assert config.HA_TOKEN not in result


def test_success_masks_only_the_server_token_without_mutating_input():
    data = {"attributes": [{"note": f"id={config.HA_TOKEN}", "other": "ok"}]}

    @hass.handle_api_errors
    async def read():
        return data

    assert asyncio.run(read()) == {"attributes": [{"note": "id=***", "other": "ok"}]}
    assert config.HA_TOKEN in str(data)


def test_ws_exception_keeps_error_code():
    from app.ws import HassWebSocketError

    error = HassWebSocketError(f"failed {config.HA_TOKEN}", code="not_found")
    assert config.HA_TOKEN not in str(error)
    assert error.code == "not_found"
