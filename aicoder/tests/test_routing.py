"""Tests for multi-model routing (deterministic rules)."""
from unittest.mock import MagicMock

from aicoder.routing import (
    RoutingConfig,
    estimate_turn_tokens,
    load_routing_config,
    route_model_for_turn,
    routing_decision,
)


def make_coder(plan_steps=None, history=None):
    coder = MagicMock()
    coder.done_messages = history or []
    coder.plan_state = plan_steps or []
    return coder


class TestRoutingConfig:
    def test_defaults_disabled(self):
        cfg = RoutingConfig.from_dict(None)
        assert not cfg.enabled
        assert cfg.fast_model == ""

    def test_from_dict(self, tmp_path):
        settings = tmp_path / "settings.json"
        settings.write_text(
            '{"routing": {"enabled": true, "fast_model": "m-fast",'
            ' "fast_modes": ["sniff", "plan"], "fast_threshold_tokens": 500}}',
            encoding="utf-8",
        )
        cfg = load_routing_config(settings)
        assert cfg.enabled
        assert cfg.fast_model == "m-fast"
        assert cfg.fast_modes == ["sniff", "plan"]
        assert cfg.fast_threshold_tokens == 500

    def test_missing_file_defaults(self, tmp_path):
        cfg = load_routing_config(tmp_path / "nope.json")
        assert not cfg.enabled


class TestRoutingDecision:
    CFG = RoutingConfig(enabled=True, fast_model="m-fast")

    def test_disabled_stays_main(self):
        route, reason = routing_decision(make_coder(), "sniff", "hi", RoutingConfig())
        assert route == "main"
        assert "disabled" in reason

    def test_fast_mode_routes_fast(self):
        route, reason = routing_decision(make_coder(), "sniff", "hi", self.CFG)
        assert route == "fast"
        assert "mode" in reason

    def test_small_context_routes_fast(self):
        route, reason = routing_decision(make_coder(), "act", "short question", self.CFG)
        assert route == "fast"
        assert "small context" in reason

    def test_large_context_stays_main(self):
        route, reason = routing_decision(make_coder(), "act", "x" * 40000, self.CFG)
        assert route == "main"
        assert "large context" in reason

    def test_active_plan_forces_main(self):
        step = MagicMock()
        step.status = "running"
        route, _ = routing_decision(make_coder(plan_steps=[step]), "act", "hi", self.CFG)
        assert route == "main"

    def test_completed_plan_does_not_block_fast(self):
        step = MagicMock()
        step.status = "completed"
        route, _ = routing_decision(make_coder(plan_steps=[step]), "act", "hi", self.CFG)
        assert route == "fast"


class TestEstimate:
    def test_uses_history_and_input(self):
        coder = make_coder(history=[{"content": "x" * 400}])
        assert estimate_turn_tokens(coder, "y" * 100) == 125


class TestRouteModelForTurn:
    def test_main_model_when_disabled(self):
        coder = make_coder()
        model = route_model_for_turn(coder, "sniff", "hi")
        assert model is coder.main_model

    def test_io_notified_on_fast_route(self, monkeypatch, tmp_path):
        settings = tmp_path / "settings.json"
        settings.write_text(
            '{"routing": {"enabled": true, "fast_model": "deepseek/deepseek-chat"}}',
            encoding="utf-8",
        )
        monkeypatch.setattr(
            "aicoder.routing.load_routing_config", lambda: load_routing_config(settings)
        )
        coder = make_coder()
        coder.io.tool_output = lambda msg: notes.append(msg)
        notes = []
        model = route_model_for_turn(coder, "sniff", "hi")
        assert model is not coder.main_model
        assert any("[router]" in n for n in notes)
