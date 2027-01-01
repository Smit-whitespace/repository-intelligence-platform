"""Read a TypeScript or JavaScript file into definitions and imports.

``tree-sitter`` does the parsing. The commit hook loads this file, so the
library is imported only when a file is really read. Nothing in the file
is ever run. Code the grammar cannot read is skipped and the rest kept,
with ``partly_read`` set. Every walk keeps its own stack, so a deeply
nested file costs no recursion.
"""

import re
import time
from bisect import bisect_right
from collections import deque
from collections.abc import Iterator
from typing import TYPE_CHECKING, Literal

from app.graph.syntax import (
    Definition,
    FileSyntax,
    ImportRef,
    Parameter,
    Unreadable,
)
from app.graph.typescript_made_exports import makes_exports
from app.graph.typescript_nodes import (
    CLASSES,
    FUNCTIONS,
    PLAIN_NAMES,
    end_line_of,
    fixed_name,
    fixed_string,
    has_word,
    line_of,
    parts_of,
    split_pattern,
    text_of,
    unwrapped,
)

if TYPE_CHECKING:
    from tree_sitter import Node, Parser, Tree

_PARSE_SECONDS = 5.0
_TOO_SLOW = "this file takes too long to read, as damaged code can"

# In these, ``<T>value`` is a cast; in every other file it may be JSX.
_TYPESCRIPT_ONLY = (".ts", ".mts", ".cts")

_NAMED_VALUES = {
    "interface_declaration",
    "type_alias_declaration",
    "enum_declaration",
    "internal_module",
    "module",
}
_METHODS = {
    "method_definition",
    "method_signature",
    "abstract_method_signature",
}
_SIGNATURES = {
    "function_signature",
    "method_signature",
    "abstract_method_signature",
}
_VARIABLES = {
    "lexical_declaration",
    "variable_declaration",
}

# ``<Name`` or ``<>``, and the same for the end of an element.
_OPENING_TAG = re.compile(rb"<([\w.:$-]+|(?=>))")

# The rest of a tag that closes itself. It stops at the next ``<``, so reading
# every tag of a file this way stays linear.
_CLOSES_ITSELF = re.compile(
    rb"""(?:[^<>{}"'/]|/(?!>)|"[^"<]*+"|'[^'<]*+'"""
    rb"""|\{(?:[^<{}]|\{[^<{}]*+\})*+\})*+/>""",
)
_CLOSING_TAG = re.compile(rb"</\s*([\w.:$-]*)")
_QUOTE = re.compile(rb"[\"'`]")
# Code in which every space counts.
_WITH_SPACES = {"string", "template_string", "template_literal_type"}
# What may stand between ``import`` or ``export`` and the module's name.
_CLAUSE_WORDS = {"{", "}", ",", "*", "=", "("}


class ParserUnavailable(Exception):
    """The TypeScript parser is missing or could not be loaded."""


def read_typescript(
    path: str,
    text: str,
) -> FileSyntax:
    """Read one file.

    Raise ``ParserUnavailable`` without the parser, and ``Unreadable`` if
    it takes too long.
    """

    return read_typescript_tree(path, syntax_tree(path, text))


def read_typescript_tree(
    path: str,
    tree: "Tree",
) -> FileSyntax:
    """The same for a file that ``syntax_tree`` has parsed already."""

    root = tree.root_node

    declarations = _Declarations()

    declarations.read(root)

    return FileSyntax(
        path=path,
        language="typescript",
        definitions=tuple(declarations.definitions),
        imports=_collect_imports(root),
        module_uses=(),
        exports=tuple(dict.fromkeys(declarations.exports)),
        partly_read=root.has_error,
        has_unknown_names=makes_exports(root),
    )


def syntax_tree(
    path: str,
    text: str,
) -> "Tree":
    """The parsed file; raises what ``read_typescript`` does."""

    try:
        import tree_sitter_typescript
        from tree_sitter import Language, Parser

        if path.lower().endswith(_TYPESCRIPT_ONLY):
            language = Language(tree_sitter_typescript.language_typescript())

        else:
            language = Language(tree_sitter_typescript.language_tsx())

        # A parser holds the state of the file it is reading, so threads
        # must not share one. Making one takes microseconds.
        parser = Parser(language)

    except Exception as error:
        # A native library can fail to load in many ways.
        raise ParserUnavailable(type(error).__name__) from error

    # A lone carriage return ends a line in JavaScript, but not here.
    lines = re.sub(r"\r(?!\n)", "\n", text.removeprefix("\ufeff"))

    return _parsed(parser, lines.encode("utf-8", errors="replace"))


def _parsed(
    parser: "Parser",
    text: bytes,
) -> "Tree":
    """Parse, but give up on a file that takes too long.

    Damaged code can take the parser a time that grows with the square of
    its length. Counted is the work of this thread, not the clock: on a
    busy computer a good file must not count as a bad one.
    """

    source = _Source(text)
    end = time.thread_time() + _PARSE_SECONDS
    is_late = False

    def is_too_late(*_: object) -> bool:
        nonlocal is_late
        is_late = time.thread_time() > end

        return is_late

    try:
        tree = parser.parse(source, progress_callback=is_too_late)

    except ValueError:
        if is_late:
            raise Unreadable(_TOO_SLOW) from None

        raise

    source.is_parsed = True

    return tree


class _Source:
    """Gives the parser its text: only so does it ask whether to go on.

    Later each ``node.text`` asks for its part too, and would copy all
    that it is given.
    """

    def __init__(
        self,
        text: bytes,
    ) -> None:
        self._text = text
        self.is_parsed = False

    def __call__(
        self,
        start: int,
        _: object,
    ) -> bytes:
        return self._text[start : start + (256 if self.is_parsed else 65_536)]


class _Declarations:
    """What a file declares and exports at its top level."""

    def __init__(self) -> None:
        self.definitions: list[Definition] = []
        self.exports: list[tuple[str, str]] = []

    def read(
        self,
        root: "Node",
    ) -> None:
        stack = [root]

        while stack:
            node = stack.pop()

            # Around a mistake the grammar leaves an ERROR node, which may
            # hold whole declarations.
            if node.type in {"program", "ERROR"}:
                stack.extend(reversed(node.named_children))

            elif node.type == "export_statement":
                self._export(node)

            else:
                self._declaration(node, node)

    def _export(
        self,
        statement: "Node",
    ) -> None:
        # Attributes after the module can put ``from`` in an ERROR node.
        if any(
            child.type == "from"
            for part in (statement, *statement.named_children)
            if part.type in {"export_statement", "ERROR"}
            for child in part.children
        ):
            return

        is_default = any(
            child.type == "default" for child in statement.children
        )

        declaration = statement.child_by_field_name("declaration")
        value = statement.child_by_field_name("value")

        if declaration is not None:
            self.exports.extend(
                ("default" if is_default else name, name)
                for name in self._declaration(declaration, statement)
            )

        elif value is not None:
            value = unwrapped(value)

            if value.type == "identifier":
                self.exports.append(("default", text_of(value)))

            else:
                self._value("default", value, statement)

                self.exports.append(("default", "default"))

        for specifier in _specifiers(statement, "export_clause"):
            name, alias = _name_and_alias(specifier)

            self.exports.append((alias or name, name))

    def _declaration(
        self,
        node: "Node",
        statement: "Node",
    ) -> list[str]:
        """Add what a statement declares; return the names it binds.

        ``statement`` is the whole statement, with ``export`` and any
        decorators.
        """

        # ``declare`` stands around a declaration, and the grammar puts a
        # bare ``namespace`` inside an expression statement.
        while node.type in {"ambient_declaration", "expression_statement"}:
            inner = parts_of(node)

            if not inner:
                return []

            node = inner[0]

        if node.type in _VARIABLES:
            return [
                name
                for child in node.named_children
                if child.type == "variable_declarator"
                for name in self._variable(child)
            ]

        name_node = node.child_by_field_name("name")

        if name_node is None or name_node.type not in PLAIN_NAMES:
            return []

        name = text_of(name_node)

        if node.type in FUNCTIONS or node.type in CLASSES:
            self._value(name, node, statement)

        elif node.type in _NAMED_VALUES:
            self._add(name, "value", statement)

        else:
            return []

        return [name]

    def _variable(
        self,
        declarator: "Node",
    ) -> list[str]:
        target = declarator.child_by_field_name("name")

        if target is None:
            return []

        value = declarator.child_by_field_name("value")

        if target.type == "identifier" and value is not None:
            self._value(text_of(target), unwrapped(value), declarator)

            return [text_of(target)]

        names = [text_of(name) for name in split_pattern(target)[0]]

        for name in names:
            self._add(name, "value", declarator)

        return names

    def _value(
        self,
        name: str,
        value: "Node",
        place: "Node",
    ) -> None:
        """Add a named function, class, object or other value."""

        if value.type in FUNCTIONS:
            self._add(name, "function", place, value)

        elif value.type in CLASSES:
            self._add(
                name,
                "class",
                place,
                generic=value.child_by_field_name("type_parameters"),
            )

            self._class_members(name, value)

        else:
            self._add(
                name,
                "value",
                place,
                shows_members=_shows_members(value),
            )

            if value.type == "object":
                self._object_members(name, value)

    def _class_members(
        self,
        class_name: str,
        node: "Node",
    ) -> None:
        body = node.child_by_field_name("body")

        first: Node | None = None

        for member in body.named_children if body is not None else []:
            if member.type == "comment":
                continue

            # A method's decorators come before it, as its siblings.
            first = first or member

            if member.type == "decorator":
                continue

            function: Node | None = member

            if member.type == "public_field_definition":
                function = _function_value(member)

            elif member.type not in _METHODS:
                function = None

            name = fixed_name(member.child_by_field_name("name"))

            if function is not None and name is not None:
                self._add(
                    name,
                    "method",
                    member,
                    function,
                    owner=class_name,
                    first=first,
                    generic=(
                        node.child_by_field_name("type_parameters")
                        if name == "constructor"
                        else None
                    ),
                )

            first = None

    def _object_members(
        self,
        object_name: str,
        node: "Node",
    ) -> None:
        for member in node.named_children:
            function: Node | None = None

            if member.type == "method_definition":
                name = fixed_name(member.child_by_field_name("name"))
                function = member

            elif member.type == "pair":
                name = fixed_name(member.child_by_field_name("key"))
                function = _function_value(member)

            elif member.type == "shorthand_property_identifier":
                name = text_of(member)

            else:
                continue

            if name is not None:
                self._add(
                    name,
                    "value" if function is None else "method",
                    member,
                    function,
                    owner=object_name,
                )

    def _add(
        self,
        name: str,
        kind: Literal["class", "function", "method", "value"],
        place: "Node",
        function: "Node | None" = None,
        *,
        owner: str | None = None,
        first: "Node | None" = None,
        generic: "Node | None" = None,
        shows_members: bool = False,
    ) -> None:
        """``generic`` has the type parameters of a class."""

        self.definitions.append(
            Definition(
                name=name,
                qualified_name=name if owner is None else f"{owner}.{name}",
                kind=kind,
                line=line_of(first or place),
                end_line=end_line_of(place),
                parameters=(
                    None if function is None else _parameters(function)
                ),
                is_async=function is not None
                and any(child.type == "async" for child in function.children),
                other_types=_in_one_line(generic)
                + ("" if function is None else _other_types(function)),
                has_body=function is None or function.type not in _SIGNATURES,
                access="public" if owner is None else _access(place),
                shows_members=shows_members,
            ),
        )


def _shows_members(
    value: "Node",
) -> bool:
    """Whether this is an object that names all its members."""

    if value.type != "object":
        return False

    for member in parts_of(value):
        if member.type == "shorthand_property_identifier":
            continue

        name = member.child_by_field_name(
            "key" if member.type == "pair" else "name",
        )

        # Also of a spread, which has neither.
        if name is None or name.type == "computed_property_name":
            return False

    return True


def _function_value(
    member: "Node",
) -> "Node | None":
    """The function a field or property holds, else None."""

    value = member.child_by_field_name("value")

    if value is None:
        return None

    value = unwrapped(value)

    return value if value.type in FUNCTIONS else None


def _parameters(
    function: "Node",
) -> tuple[Parameter, ...]:
    """A function's parameters; a destructured one is ``{position}``."""

    only = function.child_by_field_name("parameter")

    if only is not None:
        return (Parameter(text_of(only), "positional", True),)

    listed = function.child_by_field_name("parameters")
    result: list[Parameter] = []

    for node in listed.named_children if listed is not None else []:
        pattern = node.child_by_field_name("pattern")

        # ``this`` only states a type; callers never pass it.
        if pattern is None or pattern.type == "this":
            continue

        is_rest = pattern.type == "rest_pattern"

        if is_rest:
            pattern = next(iter(parts_of(pattern)), pattern)

        result.append(
            Parameter(
                name=(
                    text_of(pattern)
                    if pattern.type == "identifier"
                    else f"{{{len(result) + 1}}}"
                ),
                kind="args" if is_rest else "positional",
                required=not is_rest
                and node.type == "required_parameter"
                and node.child_by_field_name("value") is None,
                stated_type=_stated_type(node),
            ),
        )

    return tuple(result)


def _access(
    member: "Node",
) -> Literal["public", "protected", "private"]:
    for child in member.children:
        if child.type == "accessibility_modifier":
            if has_word(child, "private"):
                return "private"

            if has_word(child, "protected"):
                return "protected"

    return "public"


def _stated_type(
    parameter: "Node",
) -> str:
    stated = parameter.child_by_field_name("type")

    if stated is not None:
        return _in_one_line(stated)

    value = parameter.child_by_field_name("value")

    return "" if value is None else f"= {_in_one_line(value)}"


def _other_types(
    function: "Node",
) -> str:
    """The type parameters, and what ``this`` has to be."""

    generic = _in_one_line(function.child_by_field_name("type_parameters"))
    listed = function.child_by_field_name("parameters")

    for node in listed.named_children if listed is not None else []:
        pattern = node.child_by_field_name("pattern")

        if pattern is not None:
            # Only the first can be ``this``.
            return (
                f"{generic} this{_stated_type(node)}"
                if pattern.type == "this"
                else generic
            )

    return generic


def _in_one_line(
    node: "Node | None",
) -> str:
    """The code of a node; only spaces in its strings count."""

    text = b"" if node is None else node.text or b""

    if node is None or _QUOTE.search(text) is None:
        return b" ".join(text.split()).decode("utf-8")

    parts: list[bytes] = []
    waiting = [node]

    while waiting:
        item = waiting.pop()

        if item.type in _WITH_SPACES or not item.children:
            parts.append(item.text or b"")

        else:
            waiting.extend(reversed(item.children))

    return b" ".join(parts).decode("utf-8")


def _specifiers(
    statement: "Node",
    clause_type: str,
) -> "Iterator[Node]":
    """The ``a as b`` parts of an import or export statement's braces."""

    for clause in statement.named_children:
        if clause.type == clause_type:
            yield from _named_parts(clause)


def _named_parts(
    clause: "Node",
) -> "list[Node]":
    return [
        part
        for part in clause.named_children
        if part.child_by_field_name("name") is not None
    ]


def _name_and_alias(
    specifier: "Node",
) -> tuple[str, str | None]:
    name = specifier.child_by_field_name("name")
    alias = specifier.child_by_field_name("alias")

    return (
        "" if name is None else text_of(name),
        None if alias is None else text_of(alias),
    )


def _collect_imports(
    root: "Node",
) -> tuple[ImportRef, ...]:
    """Every import in the file, wherever it is, in order."""

    found: list[ImportRef] = []

    stack = [root]

    while stack:
        node = stack.pop()

        if node.type == "import_statement":
            found.extend(_static_imports(node))

        elif node.type == "export_statement":
            found.extend(_reexports(node))

        elif node.type == "call_expression":
            found.extend(_dynamic_import(node))

        stack.extend(reversed(node.named_children))

    if root.has_error:
        found.extend(_NearMistakes(root, found).imports())

    found.sort(
        key=lambda item: (item.line, item.end_line),
    )

    return tuple(found)


def _static_imports(
    statement: "Node",
) -> "Iterator[ImportRef]":
    source = statement.child_by_field_name("source")

    names: list[tuple[str | None, str | None, Node]] = []

    for clause in statement.named_children:
        # import fs = require("fs")
        if clause.type == "import_require_clause":
            source = clause.child_by_field_name("source")

            names.extend(
                (None, text_of(child), statement)
                for child in clause.named_children
                if child.type == "identifier"
            )

        elif clause.type == "import_clause":
            for child in clause.named_children:
                if child.type == "identifier":
                    names.append(("default", text_of(child), child))

                elif child.type == "namespace_import":
                    names.extend(
                        ("*", text_of(name), child)
                        for name in parts_of(child)
                    )

            names.extend(
                (*_name_and_alias(specifier), specifier)
                for specifier in _specifiers(clause, "named_imports")
            )

    yield from _references(statement, source, names, is_reexport=False)


def _reexports(
    statement: "Node",
) -> "Iterator[ImportRef]":
    yield from _references(
        statement,
        statement.child_by_field_name("source"),
        [name for part in statement.children for name in _passed_on(part)],
        is_reexport=True,
    )


def _passed_on(
    part: "Node",
) -> "list[tuple[str | None, str | None, Node]]":
    """The names one part of ``export ... from`` passes on."""

    if part.type == "*":
        return [("*", None, part)]

    if part.type == "namespace_export":
        return [("*", text_of(name), part) for name in parts_of(part)]

    if part.type == "export_clause":
        return [
            (*_name_and_alias(specifier), specifier)
            for specifier in _named_parts(part)
        ]

    return []


def _references(
    statement: "Node",
    source: "Node | None",
    names: "list[tuple[str | None, str | None, Node]]",
    *,
    is_reexport: bool,
) -> "Iterator[ImportRef]":
    """One reference per name, or one for the whole module without any."""

    module = "" if source is None else text_of(source)

    if not module:
        return

    for name, alias, place in names or [(None, None, statement)]:
        yield ImportRef(
            module=module,
            level=0,
            name=name,
            alias=alias,
            line=line_of(place),
            end_line=end_line_of(statement),
            is_reexport=is_reexport,
            binds=(name or alias) is not None,
        )


def _dynamic_import(
    call: "Node",
) -> "Iterator[ImportRef]":
    """``import("m")`` or ``require("m")`` with a fixed string."""

    function = call.child_by_field_name("function")
    arguments = call.child_by_field_name("arguments")

    if function is None or arguments is None:
        return

    function = unwrapped(function)

    if function.type != "import" and not (
        function.type == "identifier" and text_of(function) == "require"
    ):
        return

    for written in parts_of(arguments)[:1]:
        argument = unwrapped(written)

        if fixed_string(argument) is not None:
            yield from _references(call, argument, [], is_reexport=False)


class _NearMistakes:
    """Imports the grammar could not read as such, not in ``found``.

    The words of a damaged file are still told apart from its strings and
    comments, so this looks for an import's words in order. Where text
    may have been taken for code, nothing is added: a missed import in a
    file marked ``partly_read`` is better than an invented one. It is no
    guarantee: with a mistake inside a tag or a comment's first two
    characters, the text after it looks like code.
    """

    def __init__(
        self,
        root: "Node",
        found: list[ImportRef],
    ) -> None:
        self._root = root
        self._text = root.text or b""
        self._known = _lines_by_module(found)
        self._closed_tags = set(_CLOSING_TAG.findall(self._text))
        self._added: list[ImportRef] = []

        # Any backtick may be the one too many, which would make text of
        # all the code since, and code of the text. So once there is one,
        # only what was added before the first counts.
        self._first_backtick = self._text.find(b"`")
        self._before_backticks = 0

        # The last words read, the nearest first.
        self._words: deque[str] = deque([""] * 5, maxlen=5)

        # The import or export being written, and the names it passes on.
        self._statement: Node | None = None
        self._is_export = False
        self._names: list[tuple[str | None, str | None, Node]] = []
        self._names_end = 0

        # Nothing before this place counts.
        self._resume_at = 0

    def imports(
        self,
    ) -> list[ImportRef]:
        stack = [self._root]

        while stack:
            node = stack.pop()

            if (
                node.type in {"comment", "jsx_text", "regex"}
                or node.is_missing
            ):
                continue

            start = node.start_byte - self._root.start_byte

            if node.type == "jsx_opening_element":
                # An element that was read whole never gets here.
                if start >= self._resume_at:
                    self._resume_at = _element_end(self._text, start)

                continue

            if (
                self._statement is not None
                and self._is_export
                and not self._names
            ):
                self._names = _passed_on(node)
                self._names_end = node.end_byte - self._root.start_byte

            if node.type != "string" and node.child_count:
                stack.extend(reversed(_code_parts(node)))

            elif start < self._resume_at:
                self._statement = None

            elif node.type == "`":
                return self._added[: self._before_backticks]

            else:
                self._skip_unsure(node, start)

                if node.type == "string":
                    self._read_string(node)

                else:
                    self._read_word(node, start)

        return self._added

    def _skip_unsure(
        self,
        node: "Node",
        start: int,
    ) -> None:
        """Pass over what may be text from this place on."""

        text = self._text

        if node.type in {"'", '"', "regex_pattern"}:
            # A string or pattern without its end: this line is unsure,
            # and so is the rest if something longer may open on it.
            line_end = text.find(b"\n", start)

            self._resume_at = len(text) if line_end < 0 else line_end

            if any(
                text.find(opening, start, self._resume_at) >= 0
                for opening in (b"`", b"/*")
            ):
                self._resume_at = len(text)

        elif text.startswith(b"/*", start):
            self._resume_at = len(text)

        elif node.type == "<":
            tag = _OPENING_TAG.match(text, start)

            if tag is not None and tag[1] in self._closed_tags:
                self._resume_at = _element_end(text, start)

    def _read_string(
        self,
        node: "Node",
    ) -> None:
        """Add the import whose module this is, if it is one."""

        place = self._import_before(node)
        module = text_of(node)
        line = line_of(node)

        if (
            place is not None
            and module
            and not node.has_error
            and not _is_known(self._known.get(module, []), line)
        ):
            if place is not self._statement or not self._names:
                self._names = [(None, None, place)]

            self._added.extend(
                ImportRef(
                    module=module,
                    level=0,
                    name=name,
                    alias=alias,
                    line=line_of(where),
                    end_line=line,
                    is_reexport=self._is_export and self._words[0] == "from",
                    binds=(name or alias) is not None,
                )
                for name, alias, where in self._names
            )

            if node.end_byte - self._root.start_byte <= self._first_backtick:
                self._before_backticks = len(self._added)

        self._words.appendleft("")

        if place is not None:
            self._statement = None
            self._names = []

    def _import_before(
        self,
        node: "Node",
    ) -> "Node | None":
        """Where the import starts that the last words make, if they do."""

        words = self._words

        if self._statement is not None and words[0] in {"from", "import"}:
            return self._statement

        if (
            words[0] != "("
            or words[1] not in {"import", "require"}
            or words[2] in {".", "?."}
        ):
            return None

        # export import name = require("m")
        if (
            self._statement is not None
            and words[2] == "="
            and words[4] == "import"
        ):
            self._names = [(None, words[3], self._statement)]

            return self._statement

        return node

    def _read_word(
        self,
        node: "Node",
        start: int,
    ) -> None:
        word = text_of(node)

        if word in {"import", "export"} and _starts_line(self._text, start):
            self._statement = node
            self._is_export = word == "export"
            self._names = []

        elif (word not in _CLAUSE_WORDS and not word.isidentifier()) or (
            # After the names comes ``from``, or another statement.
            self._names and start >= self._names_end and word != "from"
        ):
            self._statement = None

        self._words.appendleft(word)


def _code_parts(
    node: "Node",
) -> "list[Node]":
    """The children that can hold code, not text."""

    if node.type == "template_string":
        return [
            child
            for child in node.children
            if child.type == "template_substitution"
        ]

    if node.type == "jsx_element":
        return [
            child
            for child in node.children
            if child.type in {"jsx_element", "jsx_expression"}
        ]

    return node.children


def _starts_line(
    text: bytes,
    start: int,
) -> bool:
    # Only the blanks are looked at: a line can be the whole file.
    while start and text[start - 1] in b" \t\r\f\v":
        start -= 1

    return not start or text[start - 1] == ord("\n")


def _lines_by_module(
    found: list[ImportRef],
) -> dict[str, list[tuple[int, int]]]:
    """The lines each module is imported on, as sorted separate ranges."""

    ranges: dict[str, list[tuple[int, int]]] = {}

    for item in sorted(found, key=lambda item: item.line):
        known = ranges.setdefault(item.module, [])

        if known and item.line <= known[-1][1]:
            first, last = known.pop()

            known.append((first, max(last, item.end_line)))

        else:
            known.append((item.line, item.end_line))

    return ranges


def _is_known(
    ranges: list[tuple[int, int]],
    line: int,
) -> bool:
    position = bisect_right(ranges, line, key=lambda lines: lines[0])

    return position > 0 and line <= ranges[position - 1][1]


def _element_end(
    text: bytes,
    start: int,
) -> int:
    """Where the JSX element that opens at ``start`` ends, by its tags."""

    opening = _OPENING_TAG.match(text, start)

    if opening is None:
        return len(text)

    tags = re.compile(
        rb"<(/?)\s*" + re.escape(opening[1]) + rb"(?![\w.:$-])"
        if opening[1]
        else rb"<(/?)>",
    )

    depth = 0

    for tag in tags.finditer(text, start):
        closing = opening[1] and not tag[1] and _CLOSES_ITSELF.match(text, tag.end())

        if not closing:
            depth += -1 if tag[1] else 1

        if depth == 0:
            return closing.end() if closing else tag.end()

    return len(text)
