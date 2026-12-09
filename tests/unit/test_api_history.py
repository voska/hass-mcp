"""Unit tests for recorder history, long-term statistics and the get_history tool."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.api import history, metrics
from app.core.websocket import HassWebSocketError
from app.tools.history import get_history


def _response(payload):
    response = MagicMock()
    response.json.return_value = payload
    response.raise_for_status = MagicMock()
    return response


@pytest.fixture
def client():
    mock = AsyncMock()
    with patch("app.api.history.get_client", return_value=mock):
        yield mock


class TestPeriod:
    START = datetime(2026, 1, 1, tzinfo=UTC)

    @pytest.mark.parametrize(
        ("days", "expected"),
        [(2, "hour"), (30, "day"), (300, "week"), (700, "month"), (3000, "month")],
    )
    def test_choose_period(self, days, expected):
        assert history.choose_period(self.START, self.START + timedelta(days=days)) == expected

    def test_range_must_be_ordered(self):
        with pytest.raises(ValueError, match="before end_time"):
            history.parse_range("2026-02-01", "2026-01-01", timedelta(days=1))


class TestHistoryRange:
    @pytest.mark.asyncio
    async def test_states_are_returned_with_the_requested_window(self, client):
        client.get.return_value = _response(
            [[{"state": "on", "last_changed": "t1"}, {"state": "off", "last_changed": "t2"}]]
        )
        result = await history.get_history_range("light.x", "2026-01-01", "2026-01-02")
        url = client.get.call_args.args[0]
        assert url.endswith("/api/history/period/2026-01-01T00:00:00Z")
        params = client.get.call_args.kwargs["params"]
        assert params["filter_entity_id"] == "light.x"
        assert params["end_time"] == "2026-01-02T00:00:00Z"
        assert result["total_count"] == 2
        assert result["truncated"] is False
        assert result["states"][1] == {"state": "off", "last_changed": "t2"}

    @pytest.mark.asyncio
    async def test_limit_keeps_the_most_recent(self, client):
        rows = [{"state": str(i), "last_changed": f"t{i}"} for i in range(5)]
        client.get.return_value = _response([rows])
        result = await history.get_history_range("sensor.x", "1d", limit=2)
        assert [s["state"] for s in result["states"]] == ["3", "4"]
        assert result["truncated"] is True
        assert "5 state changes" in result["note"]

    @pytest.mark.asyncio
    async def test_empty_history_explains_retention(self, client):
        client.get.return_value = _response([])
        result = await history.get_history_range("sensor.x", "2020-01-01", "2020-01-02")
        assert result["states"] == []
        assert "purges history" in result["note"]


class TestStatistics:
    @pytest.mark.asyncio
    async def test_rows_are_converted(self):
        rows = {
            "sensor.x": [
                {"start": 1767225600000, "end": 1, "mean": 20.123456, "min": 18, "max": 22.0},
                {"start": 1769904000000, "sum": 12.5, "change": 2.5, "mean": None},
            ]
        }
        with patch("app.api.history.ws_command", AsyncMock(return_value=rows)) as ws:
            result = await history.get_long_term_statistics(
                "sensor.x", "2026-01-01", "2026-03-01", "month"
            )
        assert ws.call_args.args == ("recorder/statistics_during_period",)
        sent = ws.call_args.kwargs
        assert sent["statistic_ids"] == ["sensor.x"]
        assert sent["period"] == "month"
        assert sent["start_time"] == "2026-01-01T00:00:00Z"
        assert result["statistics"] == [
            {"start": "2026-01-01T00:00:00Z", "mean": 20.123, "min": 18, "max": 22.0},
            {"start": "2026-02-01T00:00:00Z", "sum": 12.5, "change": 2.5},
        ]

    @pytest.mark.asyncio
    async def test_period_defaults_from_range_and_empty_result_is_explained(self):
        with patch("app.api.history.ws_command", AsyncMock(return_value={})) as ws:
            result = await history.get_long_term_statistics("sensor.x", "30d")
        assert ws.call_args.kwargs["period"] == "day"
        assert result["count"] == 0
        assert "state_class" in result["note"]

    @pytest.mark.asyncio
    async def test_invalid_period(self):
        with pytest.raises(ValueError, match="Invalid period"):
            await history.get_long_term_statistics("sensor.x", "30d", period="decade")

    @pytest.mark.asyncio
    async def test_list_statistic_ids(self):
        data = [
            {
                "statistic_id": "sensor.x",
                "name": None,
                "statistics_unit_of_measurement": "kWh",
                "has_mean": False,
                "has_sum": True,
                "source": "recorder",
            }
        ]
        with patch("app.api.history.ws_command", AsyncMock(return_value=data)) as ws:
            result = await history.list_statistic_ids("sum")
        assert ws.call_args.kwargs == {"statistic_type": "sum"}
        assert result[0]["unit"] == "kWh"
        assert result[0]["has_sum"] is True


class TestGetHistoryTool:
    """The tool picks the source from the range and the configuration."""

    @pytest.fixture
    def sources(self):
        with (
            patch.object(
                history, "get_history_range", AsyncMock(return_value={"source": "history"})
            ) as raw,
            patch.object(
                history,
                "get_long_term_statistics",
                AsyncMock(return_value={"source": "statistics"}),
            ) as stats,
            patch.object(metrics, "query_entity", AsyncMock(return_value={"points": []})) as vm,
        ):
            yield {"history": raw, "statistics": stats, "metrics": vm}

    @pytest.mark.asyncio
    async def test_short_range_uses_raw_history(self, sources):
        with patch("app.config.VM_URL", "http://vm"):
            result = await get_history("sensor.x", "24h")
        assert result["source"] == "history"
        sources["metrics"].assert_not_called()

    @pytest.mark.asyncio
    async def test_long_range_uses_metrics_when_configured(self, sources):
        with patch("app.config.VM_URL", "http://vm"):
            result = await get_history("sensor.x", "1y", period="30d", aggregation="max")
        assert result["source"] == "metrics"
        assert sources["metrics"].call_args.args == ("sensor.x", "1y", None, "max", "30d", "value")

    @pytest.mark.asyncio
    async def test_long_range_uses_statistics_without_metrics(self, sources):
        with patch("app.config.VM_URL", ""):
            result = await get_history("sensor.x", "1y", period="month")
        assert result["source"] == "statistics"
        assert sources["statistics"].call_args.args == ("sensor.x", "1y", None, "month")

    @pytest.mark.asyncio
    async def test_auto_falls_back_to_statistics_when_metrics_has_no_series(self, sources):
        sources["metrics"].side_effect = metrics.MetricsError("No long-term data")
        with patch("app.config.VM_URL", "http://vm"):
            result = await get_history("person.x", "1y")
        assert result["source"] == "statistics"
        assert result["fallback_reason"] == "No long-term data"

    @pytest.mark.asyncio
    async def test_explicit_source_is_respected(self, sources):
        with patch("app.config.VM_URL", "http://vm"):
            assert (await get_history("sensor.x", "1h", source="statistics"))["source"] == (
                "statistics"
            )
            assert (await get_history("sensor.x", "1y", source="history"))["source"] == "history"
            sources["metrics"].side_effect = metrics.MetricsError("No long-term data")
            result = await get_history("sensor.x", "1y", source="metrics")
        assert result == {"error": "No long-term data"}

    @pytest.mark.asyncio
    async def test_statistics_period_is_not_sent_to_metrics(self, sources):
        with patch("app.config.VM_URL", "http://vm"):
            await get_history("sensor.x", "1y", source="metrics", period="month")
        assert sources["metrics"].call_args.args[4] is None

    @pytest.mark.asyncio
    async def test_errors_are_returned(self, sources):
        assert "Invalid source" in (await get_history("sensor.x", source="cloud"))["error"]
        assert "Invalid time" in (await get_history("sensor.x", "someday"))["error"]
        sources["history"].side_effect = RuntimeError("boom")
        assert "boom" in (await get_history("sensor.x", "1h"))["error"]
        sources["statistics"].side_effect = HassWebSocketError("ws down")
        assert (await get_history("sensor.x", "1h", source="statistics"))["error"] == "ws down"
