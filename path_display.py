"""Human-readable paths for Kakapo terminal output."""

from pathlib import Path


def display_path(path: str | Path, *, project_root: Path | None = None) -> str:
    value = Path(path).expanduser()
    try:
        resolved = value.resolve()
    except OSError:
        resolved = value

    if project_root is not None:
        try:
            return resolved.relative_to(Path(project_root).resolve()).as_posix()
        except ValueError:
            pass

    home = Path.home().resolve()
    try:
        return "~/" + resolved.relative_to(home).as_posix()
    except ValueError:
        return str(resolved)
