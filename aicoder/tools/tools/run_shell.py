"""run_shell — Shell 命令执行工具"""
from ..spec import ToolSpec, ParamSpec

RUN_SHELL_SPEC = ToolSpec(
    name="run_shell",
    description="Execute a CLI command on the system. Use this to run tests, build, lint, or read command output.",
    parameters=[
        ParamSpec(name="command", required=True,
                  description="The CLI command to execute. Must be valid for the current OS.",
                  usage="pytest tests/ -v"),
        ParamSpec(name="timeout", required=False,
                  description="Optional timeout in seconds (max 600). Long-running commands (builds, test suites, installs) get an extended default automatically.",
                  usage="120"),
    ],
    instruction="Prefer safe, read-only commands. Approval is enforced by the runtime policy layer — dangerous or unknown commands will be confirmed with the user regardless of what you claim about them.",
)
