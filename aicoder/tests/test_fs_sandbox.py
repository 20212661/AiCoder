"""Tests for filesystem sandbox providers — construction + degradation."""
import sys
from unittest.mock import MagicMock

from aicoder.tools.fs_sandbox import (
    build_bwrap_argv,
    build_sandboxexec_profile,
    provider_status,
    wrap_for_platform,
)
from aicoder.tools.sandbox import SandboxConfig


class TestProviderStatus:
    def test_windows_reports_unavailable(self):
        if sys.platform != "win32":
            return
        name, reason = provider_status(SandboxConfig())
        assert name == "none"
        assert "Windows" in reason

    def test_disabled_config_yields_no_wrap(self):
        wrapped = wrap_for_platform("ls", SandboxConfig(enabled=False), ["/a"])
        assert wrapped is None
        wrapped2 = wrap_for_platform(
            "ls", SandboxConfig(enabled=True, filesystem=False), ["/a"]
        )
        assert wrapped2 is None


class TestBwrapConstruction:
    def test_argv_shape(self):
        argv = build_bwrap_argv("echo hi", ["/work/proj", "/tmp/out"])
        assert argv[0] == "bwrap"
        assert argv[-3:] == ["/bin/sh", "-c", "echo hi"]
        joined = " ".join(argv)
        assert "--ro-bind / /" in joined
        assert "--bind /work/proj /work/proj" in joined
        assert "--tmpfs /tmp" in joined


class TestSandboxExecProfile:
    def test_profile_allows_allowlist_and_denies_rest(self):
        profile = build_sandboxexec_profile(["/work/proj"])
        assert "(version 1)" in profile
        assert '(subpath "/work/proj")' in profile
        assert "(deny file-write*)" in profile


class TestConfigFilesystemFlag:
    def test_flag_parsed(self):
        cfg = SandboxConfig.from_dict({"enabled": True, "filesystem": True})
        assert cfg.filesystem
        assert not SandboxConfig.from_dict({"enabled": True}).filesystem


class TestWindowsNoop:
    def test_wrap_returns_none_on_windows(self, monkeypatch):
        if sys.platform == "win32":
            wrapped = wrap_for_platform(
                "ls", SandboxConfig(enabled=True, filesystem=True), ["/a"]
            )
            assert wrapped is None
        else:
            cfg = MagicMock(enabled=True, filesystem=True)
            monkeypatch.setattr(
                "aicoder.tools.fs_sandbox.provider_status",
                lambda _c: ("none", "unavailable"),
            )
            assert wrap_for_platform("ls", cfg, ["/a"]) is None
