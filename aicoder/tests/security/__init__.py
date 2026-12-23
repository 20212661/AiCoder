"""Security regression suite — dedicated attack-surface tests.

These are NOT unit tests that happen to touch security code; they encode
concrete attack scenarios against the agent's trust boundaries. A failure
here means a security regression, full stop:

  test_shell_injection.py     chained/substituted commands behind safe prefixes
  test_workspace_escape.py    traversal / absolute / protected-path escapes
  test_permission_bypass.py   the model (or settings) escalating its own rights
  test_git_scope.py           AI commits sweeping user's uncommitted work
  test_approval_timeout.py    approval lifecycle fail-closed guarantees
"""
