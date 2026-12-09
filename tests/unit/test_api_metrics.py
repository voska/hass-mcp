"""Unit tests for the VictoriaMetrics backend and its tool."""

from datetime import UTC, datetime, timedelta
from unittest.mock import patch
from urllib.parse import parse_qs

import httpx
import pytest

from app.api import metrics
from app.api.metrics import MetricsError
from app.core.client import enforce_read_only
from app.core.timeutil import parse_duration, parse_time, to_iso
from app.tools.metrics import get_metrics

RealAsyncClient = httpx.AsyncClient

SERIES = [
    {
        "__name__": "sensor.outdoor_value",
        "db": "home_assistant",
        "domain": "sensor",
        "entity_id": "outdoor",
        "friendly_name": "Outdoor",
        "unit_of_measurement": "°C",
    },
    {"__name__": "sensor.outdoor_battery", "domain": "sensor", "entity_id": "outdoor"},
    {"__name__": "sensor.outdoor_mode_str", "domain": "sensor", "entity_id": "outdoor"},
    {"__name__": "sensor.outdoor_state", "domain": "sensor", "entity_id": "outdoor"},
]


class FakeVictoria:
    """Answers VictoriaMetrics HTTP queries and records them."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, dict]] = []
        self.series = SERIES
        self.range_values = [[1000, "1.5"], [2000, "2.5"], [3000, "NaN"]]
        self.error: tuple[int, dict] | None = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        params = {k: v[0] for k, v in parse_qs(request.url.query.decode()).items()}
        self.requests.append((request.url.path, params))
        if self.error:
            return httpx.Response(self.error[0], json=self.error[1])
        if request.url.path == "/api/v1/series":
            return httpx.Response(200, json={"status": "success", "data": self.series})
        if request.url.path == "/api/v1/query_range":
            result = [{"metric": {"domain": "sensor"}, "values": self.range_values}]
            return httpx.Response(200, json={"status": "success", "data": {"result": result}})
        query = params["query"]
        value = "20" if query.startswith("avg") else "10" if query.startswith("min") else "30"
        return httpx.Response(
            200, json={"status": "success", "data": {"result": [{"value": [1, value]}]}}
        )

    def queries(self, path: str) -> list[dict]:
        return [params for p, params in self.requests if p == path]


@pytest.fixture
async def victoria():
    fake = FakeVictoria()
    client = RealAsyncClient(
        transport=httpx.MockTransport(fake.handler),
        event_hooks={"request": [enforce_read_only]},
    )
    with (
        patch("app.config.VM_URL", "http://vm:8428"),
        patch("app.config.VM_MAX_POINTS", 200),
        patch.object(metrics, "_client", client),
    ):
        yield fake
    await client.aclose()


class TestTimeUtil:
    def test_durations(self):
        assert parse_duration("30min") == timedelta(minutes=30)
        assert parse_duration("12h") == timedelta(hours=12)
        assert parse_duration("2w") == timedelta(days=14)
        assert parse_duration("6m") == timedelta(days=180)
        assert parse_duration("1y") == timedelta(days=365)
        with pytest.raises(ValueError, match="Invalid duration"):
            parse_duration("soon")

    def test_times(self):
        assert parse_time("2026-01-31") == datetime(2026, 1, 31, tzinfo=UTC)
        assert parse_time("2026-01-31T08:00:00Z") == datetime(2026, 1, 31, 8, tzinfo=UTC)
        assert parse_time("2026-01-31T08:00:00+02:00") == datetime(2026, 1, 31, 6, tzinfo=UTC)
        now = datetime.now(UTC)
        assert abs((now - parse_time("24h")) - timedelta(hours=24)) < timedelta(seconds=5)
        assert abs(now - parse_time("now")) < timedelta(seconds=5)
        default = datetime(2020, 1, 1, tzinfo=UTC)
        assert parse_time(None, default=default) == default
        assert parse_time("  ", default=default) == default
        with pytest.raises(ValueError, match="Invalid time"):
            parse_time("yesterday")

    def test_to_iso(self):
        assert to_iso(datetime(2026, 1, 31, 8, 5, 9, tzinfo=UTC)) == "2026-01-31T08:05:09Z"


class TestStep:
    START = datetime(2026, 1, 1, tzinfo=UTC)

    def test_automatic_step_stays_under_max_points(self):
        with patch("app.config.VM_MAX_POINTS", 200):
            assert metrics.choose_step(self.START, self.START + timedelta(hours=1)) == 60
            assert metrics.choose_step(self.START, self.START + timedelta(days=30)) == 6 * 3600
            assert metrics.choose_step(self.START, self.START + timedelta(days=365)) == 7 * 86400
            # Beyond the largest preset the step still honours the limit.
            step = metrics.choose_step(self.START, self.START + timedelta(days=365 * 50))
            assert timedelta(days=365 * 50).total_seconds() / step <= 200

    def test_requested_step_is_kept_or_enlarged(self):
        with patch("app.config.VM_MAX_POINTS", 200):
            end = self.START + timedelta(days=30)
            assert metrics.choose_step(self.START, end, "1d") == 86400
            assert metrics.choose_step(self.START, end, "1min") == 6 * 3600


class TestFields:
    @pytest.mark.asyncio
    async def test_fields_split_numeric_and_text(self, victoria):
        info = await metrics.list_entity_fields("sensor.outdoor")
        assert info["fields"] == {
            "battery": "sensor.outdoor_battery",
            "value": "sensor.outdoor_value",
        }
        assert info["text_fields"] == ["mode_str", "state"]
        assert info["labels"] == {"friendly_name": "Outdoor", "unit_of_measurement": "°C"}
        assert victoria.queries("/api/v1/series")[0]["match[]"] == (
            '{domain="sensor",entity_id="outdoor"}'
        )

    def test_field_when_measurement_is_not_the_entity(self):
        assert metrics._field_of("°C_value", "sensor.outdoor", "outdoor") == "value"
        assert metrics._field_of("outdoor_value", "sensor.outdoor", "outdoor") == "value"

    def test_selector_values_are_escaped(self):
        assert metrics._quote('a"b\\c') == 'a\\"b\\\\c'

    @pytest.mark.asyncio
    async def test_unknown_entity_and_field(self, victoria):
        with pytest.raises(MetricsError, match="no 'power' series. Available fields: battery"):
            await metrics.resolve_series("sensor.outdoor", "power")
        victoria.series = []
        with pytest.raises(MetricsError, match="No long-term data"):
            await metrics.resolve_series("sensor.outdoor")
        with pytest.raises(MetricsError, match="Invalid entity_id"):
            await metrics.resolve_series("outdoor")


class TestQuery:
    @pytest.mark.asyncio
    async def test_average_is_time_weighted_and_skips_nan(self, victoria):
        result = await metrics.query_entity(
            "sensor.outdoor", "2026-01-01", "2026-01-03", "avg", "1d"
        )
        query = victoria.queries("/api/v1/query_range")[0]
        assert query["query"] == (
            'avg_over_time(last_over_time({__name__="sensor.outdoor_value",domain="sensor",'
            'entity_id="outdoor"}[7d])[86400s:1440s])'
        )
        assert query["step"] == "86400"
        # The first point covers the first full window.
        assert int(query["start"]) == int(datetime(2026, 1, 2, tzinfo=UTC).timestamp())
        assert result["unit"] == "°C"
        assert result["count"] == 2
        assert result["points"][0] == {
            "time": to_iso(datetime.fromtimestamp(1000 - 86400, UTC)),
            "value": 1.5,
        }
        assert result["summary"] == {"min": 1.5, "max": 2.5, "mean": 2.0, "first": 1.5, "last": 2.5}
        assert "note" not in result

    @pytest.mark.asyncio
    async def test_other_aggregations_use_a_plain_window(self, victoria):
        await metrics.query_entity("sensor.outdoor", "2026-01-01", "2026-01-03", "max", "1d")
        assert victoria.queries("/api/v1/query_range")[0]["query"].startswith(
            'max_over_time({__name__="sensor.outdoor_value"'
        )

    @pytest.mark.asyncio
    async def test_step_enlarged_and_empty_range_are_reported(self, victoria):
        result = await metrics.query_entity(
            "sensor.outdoor", "2025-01-01", "2026-01-01", "avg", "1h"
        )
        assert result["step_seconds"] == 7 * 86400
        assert "Step enlarged" in result["note"]

        victoria.range_values = []
        result = await metrics.query_entity("sensor.outdoor", "2026-01-01", "2026-01-03")
        assert result["points"] == []
        assert result["note"] == "No data in this time range."
        assert "summary" not in result

    @pytest.mark.asyncio
    async def test_invalid_arguments(self, victoria):
        with pytest.raises(MetricsError, match="Invalid aggregation"):
            await metrics.query_entity("sensor.outdoor", "1d", aggregation="mode")
        with pytest.raises(MetricsError, match="before end_time"):
            await metrics.query_entity("sensor.outdoor", "2026-02-01", "2026-01-01")
        with pytest.raises(MetricsError, match="Invalid time"):
            await metrics.query_entity("sensor.outdoor", "last week")

    @pytest.mark.asyncio
    async def test_compare_periods(self, victoria):
        result = await metrics.compare_periods(
            "sensor.outdoor", "2025-11-01", "2025-12-01", "2026-11-01", "2026-12-01"
        )
        assert result["period_a"]["avg"] == 20.0
        assert result["period_b"] == {
            "start_time": "2026-11-01T00:00:00Z",
            "end_time": "2026-12-01T00:00:00Z",
            "avg": 20.0,
            "min": 10.0,
            "max": 30.0,
        }
        assert result["difference_b_minus_a"] == {"avg": 0.0, "min": 0.0, "max": 0.0}
        instant = victoria.queries("/api/v1/query")
        assert len(instant) == 6
        assert f"[{30 * 86400}s]" in instant[1]["query"]

    @pytest.mark.asyncio
    async def test_raw_query(self, victoria):
        result = await metrics.query_raw("count(up)", "2026-01-01", "2026-01-02", "1h")
        assert result["series_count"] == 1
        assert len(result["series"][0]["points"]) == 2
        assert victoria.queries("/api/v1/query_range")[0]["query"] == "count(up)"


class TestTransport:
    @pytest.mark.asyncio
    async def test_not_configured(self):
        with patch("app.config.VM_URL", ""), pytest.raises(MetricsError, match="not configured"):
            await metrics.query_raw("up")

    @pytest.mark.asyncio
    async def test_query_error_is_reported(self, victoria):
        victoria.error = (422, {"status": "error", "error": "cannot parse query"})
        with pytest.raises(MetricsError, match="cannot parse query"):
            await metrics.query_raw("up(")

    @pytest.mark.asyncio
    async def test_unreachable_and_timeout(self):
        def refuse(request):
            raise httpx.ConnectError("refused")

        def slow(request):
            raise httpx.ReadTimeout("slow")

        for handler, message in ((refuse, "Cannot reach"), (slow, "did not answer in time")):
            client = RealAsyncClient(transport=httpx.MockTransport(handler))
            with (
                patch("app.config.VM_URL", "http://vm:8428"),
                patch.object(metrics, "_client", client),
                pytest.raises(MetricsError, match=message),
            ):
                await metrics.query_raw("up")
            await client.aclose()

    @pytest.mark.asyncio
    async def test_credentials_in_the_url_never_reach_error_messages(self):
        def refuse(request):
            raise httpx.ConnectError("refused")

        client = RealAsyncClient(transport=httpx.MockTransport(refuse))
        with (
            patch("app.config.VM_URL", "http://user:hunter2@vm:8428/select?token=abc"),
            patch.object(metrics, "_client", client),
            pytest.raises(MetricsError) as error,
        ):
            await metrics.query_raw("up")
        await client.aclose()
        assert "hunter2" not in str(error.value)
        assert "abc" not in str(error.value)
        assert "http://vm:8428/select" in str(error.value)

    @pytest.mark.asyncio
    async def test_client_uses_configured_auth(self):
        with (
            patch.object(metrics, "_client", None),
            patch("app.config.VM_TOKEN", "secret"),
        ):
            await metrics._get_client()
            kwargs = httpx.AsyncClient.call_args.kwargs
            assert kwargs["headers"] == {"Authorization": "Bearer secret"}
            assert kwargs["event_hooks"] == {"request": [enforce_read_only]}
        with (
            patch.object(metrics, "_client", None),
            patch("app.config.VM_USERNAME", "user"),
            patch("app.config.VM_PASSWORD", "pass"),
        ):
            await metrics._get_client()
            assert isinstance(httpx.AsyncClient.call_args.kwargs["auth"], httpx.BasicAuth)
            await metrics.cleanup_metrics_client()
            assert metrics._client is None


class TestTool:
    @pytest.mark.asyncio
    async def test_actions(self, victoria):
        assert (await get_metrics(entity_id="sensor.outdoor", start_time="1d"))["count"] == 2
        assert "value" in (await get_metrics("fields", "sensor.outdoor"))["fields"]
        compared = await get_metrics(
            "compare",
            "sensor.outdoor",
            "2025-11-01",
            "2025-12-01",
            compare_start_time="2026-11-01",
            compare_end_time="2026-12-01",
        )
        assert compared["period_a"]["max"] == 30.0
        assert (await get_metrics("raw", query="up", start_time="1d"))["series_count"] == 1

    @pytest.mark.asyncio
    async def test_errors_are_returned_not_raised(self, victoria):
        assert "Invalid action" in (await get_metrics("delete"))["error"]
        assert "entity_id is required" in (await get_metrics("query"))["error"]
        assert "query is required" in (await get_metrics("raw"))["error"]
        assert "needs start_time" in (await get_metrics("compare", "sensor.outdoor"))["error"]
        assert (
            "no 'x' series" in (await get_metrics(entity_id="sensor.outdoor", field="x"))["error"]
        )
        with patch("app.config.VM_URL", ""):
            assert "not configured" in (await get_metrics(entity_id="sensor.outdoor"))["error"]
        victoria.series = []
        assert "No long-term data" in (await get_metrics("fields", "light.none"))["error"]
        victoria.series = SERIES
        with patch.object(metrics, "query_entity", side_effect=RuntimeError("boom")):
            assert "boom" in (await get_metrics(entity_id="sensor.outdoor"))["error"]
