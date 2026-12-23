"""Tests for the persistent shell session (cwd across run_shell calls)."""
import os
import sys

from aicoder.tools.shell_session import (
    MARKER,
    ShellSession,
    run_session_command,
    sanitize_env,
)


class TestCaptureParsing:
    def test_marker_parsed_and_cwd_updated(self):
        windows = sys.platform == "win32"
        s = ShellSession("C:/base" if windows else "/base")
        new = "C:/new/dir" if windows else "/new/dir"  # absolute only on the platform it belongs to
        out, ec, cwd = s.capture(f"hello\n{MARKER}{new}__0\n")
        assert out == "hello"
        assert ec == 0
        assert cwd == new
        assert s.cwd == new

    def test_nonzero_exit_code(self):
        s = ShellSession("/base")
        _out, ec, _cwd = s.capture(f"boom\n{MARKER}/base__3\n")
        assert ec == 3

    def test_missing_marker_returns_none(self):
        s = ShellSession("/base")
        out, ec, _cwd = s.capture("partial output without marker\n")
        assert ec is None
        assert out == "partial output without marker\n"
        assert s.cwd == "/base"  # unchanged

    def test_last_marker_wins(self):
        s = ShellSession("/base")
        _out, ec, cwd = s.capture(f"{MARKER}/a__0\n{MARKER}/b__1\n")
        assert ec == 1
        assert cwd == "/b"


class TestSanitizeEnv:
    def test_secret_vars_removed(self):
        env = {
            "PATH": "/usr/bin",
            "DEEPSEEK_API_KEY": "sk-x",
            "GITHUB_TOKEN": "t",
            "MY_PASSWORD": "p",
            "PUBLIC_KEY_PUBLIC": "ok",
        }
        cleaned = sanitize_env(env)
        assert cleaned == {"PATH": "/usr/bin", "PUBLIC_KEY_PUBLIC": "ok"}


class TestWrapShapes:
    def test_posix_wrap_reports_pwd_and_exit(self):
        s = ShellSession("/base")
        script = s._wrap_posix("ls")
        assert "$(pwd)" in script
        assert MARKER in script
        assert "ls" in script

    def test_win_wrap_single_line_no_quotes(self):
        s = ShellSession("C:/base")
        script = s._wrap_win("echo hi")
        assert "\n" not in script
        assert '"' not in script
        assert "!CD!" in script and "!ERRORLEVEL!" in script


class TestSessionIntegration:
    """Real subprocess round-trips (platform-native)."""

    def test_cwd_persists_across_commands(self, tmp_path):
        sub = tmp_path / "subdir"
        sub.mkdir()
        s = ShellSession(str(tmp_path))

        r1 = run_session_command(s, "cd subdir", 20, str(tmp_path))
        assert r1.exit_code == 0
        assert r1.marker_seen
        assert s.cwd == str(sub)

        r2 = run_session_command(s, "python -c \"import os; print(os.path.basename(os.getcwd()))\"", 20, str(tmp_path))
        assert r2.exit_code == 0
        assert r2.output.strip() == "subdir"

    def test_real_exit_code_of_failing_command(self, tmp_path):
        s = ShellSession(str(tmp_path))
        r = run_session_command(s, 'python -c "raise SystemExit(3)"', 20, str(tmp_path))
        assert r.exit_code == 3

    def test_compound_command_with_redirect(self, tmp_path):
        s = ShellSession(str(tmp_path))
        r = run_session_command(
            s, "echo payload > out.txt && python -c \"print(open('out.txt').read().strip())\"",
            20, str(tmp_path),
        )
        assert r.exit_code == 0
        assert r.output.strip() == "payload"

    def test_unicode_output(self, tmp_path):
        s = ShellSession(str(tmp_path))
        r = run_session_command(s, "python -c \"print('中文输出')\"", 20, str(tmp_path))
        assert r.exit_code == 0
        assert "中文输出" in r.output

    def test_deleted_cwd_falls_back_to_root(self, tmp_path):
        sub = tmp_path / "gone"
        sub.mkdir()
        s = ShellSession(str(sub))
        s.cwd = str(sub)
        os.rmdir(sub)
        r = run_session_command(s, "python -c \"print('ok')\"", 20, str(tmp_path))
        assert r.exit_code == 0
        assert r.output.strip() == "ok"
