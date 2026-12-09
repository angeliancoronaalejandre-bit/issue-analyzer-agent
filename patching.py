"""Apply search-and-replace edits to files in a repository.

An edit is {"file": ..., "old_text": ..., "new_text": ...}. old_text must appear
EXACTLY ONCE in the file, so it's always clear which spot changes.

Windows note: Git on Windows often stores files with CRLF line endings, while the
model sees and writes plain LF. We compare with LF, then write the file back
with its original line ending.
"""

from pathlib import Path


def apply_edits(repo_root: str, edits: list[dict], dry_run: bool = False) -> list[str]:
    """Apply edits in order. Returns a list of error messages (empty = success).
    With dry_run=True nothing is written: it only checks the edits would apply."""
    root = Path(repo_root).resolve()
    contents: dict[Path, str] = {}   # file -> current text (LF line endings)
    crlf: dict[Path, bool] = {}
    errors = []

    for i, edit in enumerate(edits, start=1):
        rel = edit.get("file", "")
        path = (root / rel).resolve()
        if root not in path.parents:
            errors.append(f"Edit {i}: '{rel}' is outside the repository.")
            continue
        if not path.is_file():
            errors.append(f"Edit {i}: file '{rel}' not found. Use a path from list_files.")
            continue
        if path not in contents:
            # open(..., newline="") keeps line endings as they are (works on Python 3.8+;
            # Path.read_text(newline=...) only exists from Python 3.13).
            with open(path, encoding="utf-8", newline="") as f:
                raw = f.read()
            crlf[path] = "\r\n" in raw
            contents[path] = raw.replace("\r\n", "\n")

        old = edit.get("old_text", "").replace("\r\n", "\n")
        new = edit.get("new_text", "").replace("\r\n", "\n")
        if not old:
            errors.append(f"Edit {i}: old_text is empty.")
            continue
        count = contents[path].count(old)
        if count != 1:
            hint = ("Copy it exactly from read_file, WITHOUT the 'N: ' line-number prefixes, "
                    "including the original indentation." if count == 0
                    else "Include more surrounding lines so it is unique.")
            errors.append(f"Edit {i} ({rel}): old_text found {count} times, must be exactly 1. {hint}")
            continue
        contents[path] = contents[path].replace(old, new, 1)

    if errors or dry_run:
        return errors

    for path, text in contents.items():
        if crlf[path]:
            text = text.replace("\n", "\r\n")
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(text)
    return []
