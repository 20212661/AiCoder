"""write_file Handler — 整文件写入，带内容清理和路径安全"""
from pathlib import Path
from .base import ToolHandler
from ..result import (
    ToolCall,
    ToolResult,
    build_unified_diff,
    file_digest,
    write_effect,
)
from ...security.workspace import (
    PathEscapeError,
    ProtectedPathError,
    resolve_workspace_write_path,
)

MAX_WRITE_BYTES = 2 * 1024 * 1024  # 2MB per file write
BINARY_EXTENSIONS = frozenset({
    ".exe", ".dll", ".so", ".dylib", ".bin", ".obj", ".o", ".a",
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".webp", ".tiff",
    ".zip", ".tar", ".gz", ".bz2", ".xz", ".7z", ".rar",
    ".mp3", ".mp4", ".avi", ".mov", ".mkv", ".wav", ".flac",
    ".pdf", ".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx",
    ".sqlite", ".db", ".woff", ".woff2", ".ttf", ".eot",
})


class WriteFileHandler(ToolHandler):
    name = "write_file"
    requires_approval = True

    def validate_params(self, tool_call: ToolCall) -> str:
        if not tool_call.get("path"):
            return "Missing required parameter: path"
        if not tool_call.get("content"):
            return "Missing required parameter: content"
        return ""

    def execute(self, tool_call: ToolCall, coder) -> ToolResult:
        path = tool_call.get("path")
        content = tool_call.get("content")

        # 内容清理：去除 LLM 可能多加的 markdown 围栏
        content = self._clean_content(content)

        # 文件大小检查
        content_bytes = len(content.encode("utf-8"))
        if content_bytes > MAX_WRITE_BYTES:
            return ToolResult.fail(
                self.name,
                f"Content too large: {content_bytes} bytes exceeds {MAX_WRITE_BYTES} byte limit. "
                "Use edit_file for targeted changes."
            )

        # Workspace 边界：containment + 保护路径（.git/.aicoder/secrets 默认禁写）
        try:
            full_path = str(resolve_workspace_write_path(coder.root, path))
        except (PathEscapeError, ProtectedPathError) as e:
            return ToolResult.fail(self.name, str(e))

        # 二进制文件保护
        ext = Path(full_path).suffix.lower()
        if ext in BINARY_EXTENSIONS:
            return ToolResult.fail(
                self.name,
                f"Cannot write binary file type: {ext}. "
                "Binary files should not be written via text tools."
            )

        # 确保目录存在
        Path(full_path).parent.mkdir(parents=True, exist_ok=True)

        # 写前状态：磁盘上的字节决定“是否已存在”和“是否真的变了”
        before = file_digest(full_path)  # None = 不存在
        existing = coder.io.read_text(full_path) or ""

        # W5 / H14：先落盘“要写什么”，再动第一个字节。进程若在写入前后终止，
        # 恢复时据此核对磁盘：仍是写前摘要 = 没写；等于这里的 content = 已落盘。
        from ...recovery.journal import fault_point, journal_for, target
        journal = journal_for(coder)
        if journal is not None:
            journal.begin(tool_call, targets=[target(coder.root, full_path, before, content)], verifiable=True)
        fault_point("w5_before_write")

        # 写入
        coder.io.write_text(full_path, content)
        fault_point("w5_after_write")
        abs_path = str(Path(full_path).resolve())
        if abs_path not in coder.abs_fnames:
            coder.abs_fnames.add(abs_path)

        # 单步效果由 handler 报告（相对路径 + 写前/写后摘要）；
        # 归并到运行级 TouchedFiles 只在 graph/nodes.py 做一次。
        try:
            effect = write_effect(
                self.name, full_path, coder.root, before, file_digest(full_path),
            )
        except OSError as e:
            return ToolResult.fail(
                self.name, f"Wrote {path} but could not confirm its content: {e}",
            )

        action = "Updated" if before is not None else "Created"
        unchanged = " (content unchanged)" if effect.action == "unchanged" else ""
        diff = build_unified_diff(existing, content, path)
        return ToolResult.ok(
            self.name,
            f"{action} {path} ({len(content)} bytes){unchanged}\n\n"
            f"The file content was successfully saved.",
            meta={
                "path": path,
                "action": action,
                "diff": diff,
                "content": content,
            },
            effects=[effect],
        )

    @staticmethod
    def _clean_content(content: str) -> str:
        """清理 LLM 输出中可能包含的 markdown 围栏"""
        lines = content.splitlines(keepends=True)
        if not lines:
            return content

        # 去除开头的 ``` 行（可能有语言标记）
        first = lines[0].strip()
        if first.startswith("```"):
            lines = lines[1:]

        # 去除结尾的 ``` 行
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]

        return "".join(lines)
