import json
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace as NS

import pytest

from app import agent

BOUNDS = {"min_date": date(2026, 2, 1), "max_date": date(2026, 2, 11), "samples": 100}


@pytest.fixture(autouse=True)
def fake_queries(monkeypatch):
    calls = {}
    q = agent.queries
    monkeypatch.setattr(q, "data_bounds", lambda: BOUNDS)

    def rec(name, ret):
        def f(*a, **k):
            calls.setdefault(name, []).append((a, k))
            return ret
        monkeypatch.setattr(q, name, f)

    rec("summary", {"period": {}, "availability_pct": Decimal("99.5"), "first_ts": datetime(2026, 2, 1),
                    "peak_visible_stores": 10, "min_visible_stores": 1, "avg_visible_stores": 5, "latest": None})
    rec("state_distribution", [{"state": "online", "pct": 99.5}])
    rec("top_periods", [{"period": "2026-02-03", "incidents": 4}])
    rec("events", {"total": 0, "items": []})
    rec("hourly_profile", [{"hour": h, "incidents": 1} for h in range(24)])
    rec("trends", [{"bucket": str(i)} for i in range(500)])
    rec("compare_periods", {"delta_b_minus_a": {}})
    return calls


def tu(name, inp, id="t1"):
    return NS(type="tool_use", id=id, name=name, input=inp)


def msg(content, stop):
    return NS(content=content, stop_reason=stop)


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []
        self.messages = self

    def create(self, **kw):
        self.requests.append(kw)
        return self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]


def patch_client(monkeypatch, responses):
    c = FakeClient(responses)
    monkeypatch.setattr(agent, "_get_client", lambda timeout: c)
    return c


# ---- validación
def test_tool_definitions_strict():
    defs = agent.tool_definitions()
    assert {d["name"] for d in defs} == {"get_availability", "get_stores", "get_downtime", "get_trends", "compare_periods"}
    for d in defs:
        assert d["input_schema"]["additionalProperties"] is False


@pytest.mark.parametrize("name,inp", [
    ("get_availability", {"start_date": "02/01/2026"}),
    ("get_availability", {"state": "weird"}),
    ("get_downtime", {"top": 500}),
    ("get_trends", {"foo": 1}),
    ("compare_periods", {"a_start": "2026-02-01"}),
    ("get_availability", {"start_date": "2026-13-45"}),
    ("nope", {}),
])
def test_invalid_args_raise(name, inp):
    with pytest.raises(ValueError):
        agent.execute_tool(name, inp, agent._Ctx())


# ---- despacho
def test_dispatch_availability_clamps_and_serializes(fake_queries):
    ctx = agent._Ctx()
    out = json.loads(agent.execute_tool("get_availability", {"start_date": "2026-01-01", "end_date": "2026-03-01"}, ctx))
    assert fake_queries["summary"][0][0][:2] == (date(2026, 2, 1), date(2026, 2, 11))
    assert out["summary"]["availability_pct"] == 99.5
    assert len(out["notes"]) == 2
    assert ctx.filters == {"start_date": "2026-02-01", "end_date": "2026-02-11", "state": "all"}


def test_out_of_range_error():
    with pytest.raises(ValueError, match="no tiene datos"):
        agent.execute_tool("get_availability", {"start_date": "2027-01-01"}, agent._Ctx())


def test_downtime_and_hourly(fake_queries):
    ctx = agent._Ctx()
    agent.execute_tool("get_downtime", {"rank_by": "hour", "order": "downtime", "include_events": True}, ctx)
    assert fake_queries["top_periods"][0][0][2:4] == ("hour", "downtime")
    assert "events" in fake_queries
    out = json.loads(agent.execute_tool("get_trends", {"by_hour_of_day": True}, ctx))
    assert len(out["hourly_profile"]) == 24


def test_trends_limits_rows(fake_queries):
    out = json.loads(agent.execute_tool("get_trends", {"granularity": "hour"}, agent._Ctx()))
    assert out["granularity"] == "hour"
    assert len(out["points"]) == agent.MAX_POINTS


# ---- bucle
def test_missing_api_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with pytest.raises(RuntimeError):
        agent.run_agent([{"role": "user", "content": "hola"}])


def test_run_agent_tool_loop_and_filters(monkeypatch):
    c = patch_client(monkeypatch, [
        msg([tu("get_availability", {"start_date": "2026-02-02", "end_date": "2026-02-05", "state": "online"})], "tool_use"),
        msg([NS(type="text", text="Disponibilidad 99.5%")], "end_turn"),
    ])
    r = agent.run_agent([{"role": "user", "content": "disp?"}])
    assert r["answer"] == "Disponibilidad 99.5%"
    assert r["tool_calls"] == [{"name": "get_availability",
                                "input": {"start_date": "2026-02-02", "end_date": "2026-02-05", "state": "online"}}]
    assert r["filters"] == {"start_date": "2026-02-02", "end_date": "2026-02-05", "state": "online"}
    assert "2026-02-11" in c.requests[0]["system"]


def test_tool_error_is_reported(monkeypatch):
    c = patch_client(monkeypatch, [
        msg([tu("get_availability", {"state": "bad"})], "tool_use"),
        msg([NS(type="text", text="ok")], "end_turn"),
    ])
    r = agent.run_agent([{"role": "user", "content": "x"}])
    tr = c.requests[1]["messages"][-1]["content"][0]
    assert tr["is_error"] is True and r["filters"] is None


def test_iteration_limit(monkeypatch):
    looping = msg([tu("get_stores", {})], "tool_use")
    final = msg([NS(type="text", text="resumen final")], "end_turn")
    c = patch_client(monkeypatch, [looping] * agent.MAX_ITERATIONS + [final])
    r = agent.run_agent([{"role": "user", "content": "x"}])
    assert len(c.requests) == agent.MAX_ITERATIONS + 1
    assert c.requests[-1]["tool_choice"] == {"type": "none"}
    assert r["answer"] == "resumen final"
    assert len(r["tool_calls"]) == agent.MAX_ITERATIONS


def test_history_must_end_with_user():
    with pytest.raises(ValueError):
        agent._clean_messages([{"role": "assistant", "content": "hola"}])
