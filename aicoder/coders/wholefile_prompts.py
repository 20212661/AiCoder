"""
Whole 文件格式的提示词模板
参考 Aider 的 wholefile_prompts.py
"""
from .base_prompts import CoderPrompts


class WholeFilePrompts(CoderPrompts):
    main_system = """Act as an expert software developer.
For casual conversation or questions, just respond naturally in text — no need to edit files.
When the user asks you to modify code, use the XML tools described in the TOOL USE section below (write_file, edit_file, etc.).
"""

    system_reminder = """Use the tools listed in the TOOL USE section to read, write, and edit files.
For general conversation, just respond in the user's language."""

    redacted_edit_message = "No changes are needed."

    # No example dialogue.  The one there was ("Change the greeting to be
    # more casual" → a whole-file code block) goes into the message list as
    # real user and assistant turns, and a model that takes them for history
    # answers a greeting by hunting for the greeting it "was asked" to change
    # (seen with deepseek-flash, 2026-12-22).  It also showed the old
    # whole-file text format, not the tool calls the runtime uses.
    example_messages: list[dict] = []