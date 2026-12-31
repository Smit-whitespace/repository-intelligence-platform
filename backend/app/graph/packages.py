"""The packages that a repository holds itself, from its package.json files.

Only used to tell the repository's own code from installed packages. Where
in the package an import leads (``exports``, ``main``, the values of
``imports``) is not worked out. Light: the commit hook loads this file.
"""

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from functools import cached_property

from app.graph.tsconfig import ConfigFiles

_FILE_NAME = "package.json"


@dataclass(frozen=True)
class Packages:
    names: frozenset[str] = frozenset()
    # The names under ``imports`` of each package.json, by its folder.
    imports: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    def has(
        self,
        importing: str,
        module: str,
    ) -> bool:
        """Whether an import means code of this repository."""

        if module.startswith("#"):
            return any(
                _fits(pattern, module) for pattern in self._imports_for(importing)
            )

        return any(
            module[:length] in self.names
            and module[length : length + 1] in ("", "/")
            for length in self._lengths
        )

    @cached_property
    def _lengths(
        self,
    ) -> frozenset[int]:
        """How long the names are: no other start of a module is looked up."""

        return frozenset(map(len, self.names))

    def _imports_for(
        self,
        importing: str,
    ) -> tuple[str, ...]:
        """What the nearest package.json offers to its own files."""

        folder = importing

        while folder:
            folder = folder.rpartition("/")[0]

            if folder in self.imports:
                return self.imports[folder]

        return ()


def _fits(
    pattern: str,
    module: str,
) -> bool:
    before, star, after = pattern.partition("*")

    if not star:
        return pattern == module

    return (
        len(module) >= len(before) + len(after)
        and module.startswith(before)
        and module.endswith(after)
    )


def load_packages(
    paths: Collection[str],
    files: ConfigFiles,
) -> Packages:
    names: set[str] = set()
    imports: dict[str, tuple[str, ...]] = {}

    for path in sorted(paths):
        *folders, file_name = path.split("/")

        # What is installed there is not the repository's own code.
        if file_name != _FILE_NAME or "node_modules" in folders:
            continue

        document = files.document(path)
        name = document.content.get("name", "")
        offered = document.content.get("imports", {})

        if not isinstance(name, str):
            files.wrong_form(document, "name")

        elif name:
            names.add(name)

        if not isinstance(offered, dict):
            files.wrong_form(document, "imports")
            offered = {}

        imports[document.folder] = tuple(offered)

    return Packages(frozenset(names), imports)
