"""Safe, read-only tools the agent can call to explore a local repository.

Every tool returns a STRING, including when something goes wrong. Errors are
sent back to the model as text, so it can correct itself instead of crashing the
script, for example after it invents a file path.
"""

from pathlib import Path

IGNORED_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv",
                "dist", "build", ".mypy_cache", ".pytest_cache", ".tox"}
TEXT_EXTENSIONS = {".py", ".md", ".txt", ".toml", ".cfg", ".ini", ".yaml",
                   ".yml", ".json", ".js", ".ts", ".html", ".css", ".rst", ".sh"}
MAX_LINES = 200          # max lines returned by one read_file call
MAX_FILES_LISTED = 300   # max paths returned by list_files
MAX_SEARCH_HITS = 40     # max matching lines returned by search_code


class RepoTools:
    def __init__(self, repo_root: str):
        self.root = Path(repo_root).resolve()
        if not self.root.is_dir():
            raise ValueError(f"Repo folder not found: {repo_root}")

    # ---------- helpers ----------
    def _resolve(self, rel_path: str) -> Path:
        """Turn a repo-relative path into an absolute one. Refuse paths that
        point outside the repository, such as ../../etc/passwd."""
        p = (self.root / rel_path).resolve()
        if p != self.root and self.root not in p.parents:
            raise PermissionError("Path is outside the repository.")
        return p

    def _iter_files(self, start: Path):
        for p in sorted(start.rglob("*")):
            if any(part in IGNORED_DIRS for part in p.relative_to(self.root).parts):
                continue
            if p.is_file() and p.suffix in TEXT_EXTENSIONS:
                yield p

    # ---------- tools ----------
    def list_files(self, directory: str = ".") -> str:
        try:
            start = self._resolve(directory)
        except PermissionError as e:
            return f"Error: {e}"
        if not start.is_dir():
            return f"Error: '{directory}' is not a directory. Try list_files('.') first."
        files = [str(p.relative_to(self.root)) for p in self._iter_files(start)]
        if not files:
            return "No text/code files found in that directory."
        extra = ""
        if len(files) > MAX_FILES_LISTED:
            extra = f"\n... ({len(files) - MAX_FILES_LISTED} more files hidden; list a subdirectory)"
            files = files[:MAX_FILES_LISTED]
        return "\n".join(files) + extra

    def read_file(self, filepath: str, start_line: int = 1) -> str:
        try:
            p = self._resolve(filepath)
        except PermissionError as e:
            return f"Error: {e}"
        if not p.is_file():
            return f"Error: File '{filepath}' not found. Check list_files first."
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        start = max(start_line, 1)
        chunk = lines[start - 1: start - 1 + MAX_LINES]
        numbered = [f"{i}: {line}" for i, line in enumerate(chunk, start=start)]
        end = start + len(chunk) - 1
        footer = ""
        if end < len(lines):
            footer = f"\n... (file has {len(lines)} lines; call read_file with start_line={end + 1} to continue)"
        return "\n".join(numbered) + footer

    def search_code(self, keyword: str) -> str:
        if not keyword.strip():
            return "Error: keyword must not be empty."
        hits = []
        for p in self._iter_files(self.root):
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for n, line in enumerate(text.splitlines(), start=1):
                if keyword.lower() in line.lower():
                    hits.append(f"{p.relative_to(self.root)}:{n}: {line.strip()[:160]}")
                    if len(hits) >= MAX_SEARCH_HITS:
                        return "\n".join(hits) + "\n... (more matches; use a more specific keyword)"
        return "\n".join(hits) if hits else f"No matches for '{keyword}'."


# JSON schemas the model sees (Anthropic tool format).
TOOL_SCHEMAS = [
    {
        "name": "list_files",
        "description": "List code/text files in the repository (or a subdirectory). Paths are relative to the repo root.",
        "input_schema": {
            "type": "object",
            "properties": {"directory": {"type": "string", "description": "Repo-relative directory. Default '.'"}},
        },
    },
    {
        "name": "read_file",
        "description": f"Read a file with line numbers, up to {MAX_LINES} lines at a time.",
        "input_schema": {
            "type": "object",
            "properties": {
                "filepath": {"type": "string", "description": "Repo-relative path, as returned by list_files."},
                "start_line": {"type": "integer", "description": "1-based line to start from. Default 1."},
            },
            "required": ["filepath"],
        },
    },
    {
        "name": "search_code",
        "description": "Case-insensitive search for a keyword (function name, error message, etc.) across the repo. Returns file:line: text.",
        "input_schema": {
            "type": "object",
            "properties": {"keyword": {"type": "string"}},
            "required": ["keyword"],
        },
    },
]


def run_tool(tools: RepoTools, name: str, args: dict) -> str:
    """Dispatch a tool call from the model. Never raises: errors come back as text."""
    try:
        if name == "list_files":
            return tools.list_files(**args)
        if name == "read_file":
            return tools.read_file(**args)
        if name == "search_code":
            return tools.search_code(**args)
        return f"Error: unknown tool '{name}'."
    except TypeError as e:  # wrong/missing arguments from the model
        return f"Error: bad arguments for {name}: {e}"
