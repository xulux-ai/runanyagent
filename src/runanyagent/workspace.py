import asyncio
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from pathspec import GitIgnoreSpec

from .agents import as_user
from .sandboxes import Sandbox

EXCLUDED = {
    ".git",
    ".venv",
    "node_modules",
    "__pycache__",
    ".ssh",
    ".aws",
    ".npmrc",
    ".netrc",
    ".env",
}
REMOTE = "/tmp/raa-workspace.tar.gz"


def resolve(workspace: str | Path | None) -> str | Path | None:
    if workspace is None:
        return None
    if isinstance(workspace, str) and "://" in workspace:
        url = urlsplit(workspace)
        if url.scheme != "https" or not url.hostname or url.username is not None:
            raise ValueError(
                "Expected a public HTTPS repository URL without credentials"
            )
        return workspace
    root = Path(workspace).expanduser()
    if not workspace or not root.is_dir():
        raise ValueError(
            f"Workspace must be an existing directory or HTTPS repository: {workspace!r}"
        )
    return root.resolve()


def pack(root: Path, archive: Path):
    def visit(folder, rules):
        ignore = folder / ".gitignore"
        if not ignore.is_symlink() and ignore.is_file():
            spec = GitIgnoreSpec.from_lines(
                ignore.read_text(errors="replace").splitlines()
            )
            rules = [*rules, (folder, spec)]
        for item in folder.iterdir():
            if (
                item == archive
                or item.is_symlink()
                or item.name in EXCLUDED
                or item.name.startswith(".env.")
            ):
                continue
            is_dir = item.is_dir()
            if not is_dir and not item.is_file():
                continue
            for base, spec in reversed(rules):
                name = item.relative_to(base).as_posix() + ("/" if is_dir else "")
                ignored = spec.check_file(name).include
                if ignored is not None:
                    break
            else:
                ignored = False
            if ignored:
                continue
            # Recognize runner outputs even when saved under a custom name.
            if not is_dir and item.suffix in {".json", ".jsonl"}:
                with item.open("rb") as file:
                    if (
                        b'"schema_version"' in (header := file.read(128))
                        and b"ATIF-v" in header
                    ):
                        continue
            tar.add(item, arcname=item.relative_to(root).as_posix(), recursive=False)
            if is_dir:
                visit(item, rules)

    with tarfile.open(archive, "w:gz") as tar:
        visit(root, [])


async def upload(box: Sandbox, root: Path):
    with TemporaryDirectory() as tmp:
        archive = Path(tmp) / "workspace.tar.gz"
        await asyncio.to_thread(pack, root, archive)
        await box.upload(archive, REMOTE)
    await box.exec(
        f'if [ "$(id -u)" = 0 ]; then chown nobody {REMOTE}; fi\n'
        + as_user(f"tar -xzf {REMOTE} && rm -f {REMOTE}"),
        {},
        300,
    )
