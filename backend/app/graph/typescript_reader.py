"""Read a TypeScript or JavaScript file into definitions and imports.

``tree-sitter`` does the parsing. The commit hook loads this file, so the
library is imported only when a file is really read. Nothing in the file
is ever run. Code the grammar cannot read is skipped and the rest kept,
with ``partly_read`` set. Every walk keeps its own stack, so a deeply
nested file costs no recursion.
"""

import re
from bisect import bisect_right
from collections import deque
from collections.abc import Iterator
from typing import TYPE_CHECKING, Literal

from app.graph.syntax import (
    Definition,
    FileSyntax,
    ImportRef,
    Parameter,
)

if TYPE_CHECKING:
    from tree_sitter import Node, Tree

# In these, ``<T>value`` is a cast; in every other file it may be JSX.
_TYPESCRIPT_ONLY = (".ts", ".mts", ".cts")

_FUNCTIONS = {
    "function_declaration",
    "generator_function_declaration",
    "function_signature",
    "function_expression",
    "generator_function",
    "arrow_function",
}
_CLASSES = {
    "class_declaration",
    "abstract_class_declaration",
    "class",
}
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
_VARIABLES = {
    "lexical_declaration",
    "variable_declaration",
}
# Around a value without changing what it is: ``(x)``, ``x as T``.
_WRAPPERS = {
    "parenthesized_expression",
    "as_expression",
    "satisfies_expression",
    "non_null_expression",
}
_PLAIN_NAMES = {
    "identifier",
    "property_identifier",
    "private_property_identifier",
    "shorthand_property_identifier",
    "type_identifier",
}

# ``\x41``, ``\u0041``, ``\u{41}``, an escaped line end or any one character.
_ESCAPE = re.compile(
    r"\\(?:x([0-9a-fA-F]{2})|u([0-9a-fA-F]{4})|u\{([0-9a-fA-F]+)\}"
    r"|(\r\n|[\s\S]))",
)
_ESCAPED_CHARACTERS = {
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "v": "\v",
    "0": "\0",
    "\n": "",
    "\r": "",
    "\r\n": "",
    "\u2028": "",
    "\u2029": "",
}
# ``<Name`` or ``<>``, and the same for the end of an element.
_OPENING_TAG = re.compile(rb"<([\w.:$-]+|(?=>))")
_CLOSING_TAG = re.compile(rb"</\s*([\w.:$-]*)")
# What may stand between ``import`` or ``export`` and the module's name.
_CLAUSE_WORDS = {"{", "}", ",", "*", "=", "("}


class ParserUnavailable(Exception):
    """The TypeScript parser is missing or could not be loaded."""


def read_typescript(
    path: str,
    text: str,
) -> FileSyntax:
    """Read one file; raise ``ParserUnavailable`` without the parser."""

    root = syntax_tree(path, text).root_node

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
    )


def syntax_tree(
    path: str,
    text: str,
) -> "Tree":
    """The parsed file; raise ``ParserUnavailable`` without the parser."""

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

    return parser.parse(
        lines.encode(
            "utf-8",
            errors="replace",
        ),
    )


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
            value = _unwrapped(value)

            if value.type == "identifier":
                self.exports.append(("default", _text(value)))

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
            inner = _without_comments(node)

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

        if name_node is None or name_node.type not in _PLAIN_NAMES:
            return []

        name = _text(name_node)

        if node.type in _FUNCTIONS or node.type in _CLASSES:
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
            self._value(_text(target), _unwrapped(value), declarator)

            return [_text(target)]

        names = _bound_names(target)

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

        if value.type in _FUNCTIONS:
            self._add(name, "function", place, value)

        elif value.type in _CLASSES:
            self._add(name, "class", place)

            self._class_members(name, value)

        else:
            self._add(name, "value", place)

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

            name = _member_name(member.child_by_field_name("name"))

            if function is not None and name is not None:
                self._add(
                    name,
                    "method",
                    member,
                    function,
                    owner=class_name,
                    first=first,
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
                name = _member_name(member.child_by_field_name("name"))
                function = member

            elif member.type == "pair":
                name = _member_name(member.child_by_field_name("key"))
                function = _function_value(member)

            elif member.type == "shorthand_property_identifier":
                name = _text(member)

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
    ) -> None:
        self.definitions.append(
            Definition(
                name=name,
                qualified_name=name if owner is None else f"{owner}.{name}",
                kind=kind,
                line=_line(first or place),
                end_line=_end_line(place),
                parameters=(
                    None if function is None else _parameters(function)
                ),
                is_async=function is not None
                and any(child.type == "async" for child in function.children),
            ),
        )


def _text(
    node: "Node",
) -> str:
    """The node's text; for a string, the text it stands for."""

    text = (node.text or b"").decode("utf-8")

    if node.type in {"string", "template_string"}:
        return _unescaped(text[1:-1])

    return text


def _unescaped(
    text: str,
) -> str:
    if "\\" not in text:
        return text

    def character(match: re.Match[str]) -> str:
        digits = match[1] or match[2] or match[3]

        if digits is None:
            return _ESCAPED_CHARACTERS.get(match[4], match[4])

        code = int(digits, 16)

        return chr(code) if code <= 0x10FFFF else match[0]

    # Two escapes can stand for one character; half of one is replaced.
    return (
        _ESCAPE.sub(character, text)
        .encode("utf-16-le", errors="surrogatepass")
        .decode("utf-16-le", errors="replace")
    )


def _line(
    node: "Node",
) -> int:
    return node.start_point.row + 1


def _end_line(
    node: "Node",
) -> int:
    return node.end_point.row + 1


def _unwrapped(
    value: "Node",
) -> "Node":
    """The value inside parentheses, ``as T``, ``<T>`` and the like."""

    while True:
        if value.type in _WRAPPERS:
            inner = _without_comments(value)[:1]

        elif value.type == "type_assertion":
            inner = _without_comments(value)[1:]

        else:
            return value

        if not inner:
            return value

        value = inner[0]


def _without_comments(
    node: "Node",
) -> "list[Node]":
    return [child for child in node.named_children if child.type != "comment"]


def _function_value(
    member: "Node",
) -> "Node | None":
    """The function a field or property holds, else None."""

    value = member.child_by_field_name("value")

    if value is None:
        return None

    value = _unwrapped(value)

    return value if value.type in _FUNCTIONS else None


def _member_name(
    node: "Node | None",
) -> str | None:
    """A fixed member name; None for ``[computed]`` and numbers."""

    if node is None or node.type not in {*_PLAIN_NAMES, "string"}:
        return None

    return _text(node)


def _bound_names(
    target: "Node",
) -> list[str]:
    """The names a variable's target binds, in order."""

    names: list[str] = []

    stack = [target]

    while stack:
        node = stack.pop()

        if node.type in {
            "identifier",
            "shorthand_property_identifier_pattern",
        }:
            names.append(_text(node))

        elif node.type == "pair_pattern":
            value = node.child_by_field_name("value")

            stack.extend([value] if value is not None else [])

        elif node.type in {"assignment_pattern", "object_assignment_pattern"}:
            left = node.child_by_field_name("left")

            stack.extend([left] if left is not None else [])

        elif node.type in {"object_pattern", "array_pattern", "rest_pattern"}:
            stack.extend(reversed(node.named_children))

    return names


def _parameters(
    function: "Node",
) -> tuple[Parameter, ...]:
    """A function's parameters; a destructured one is ``{position}``."""

    only = function.child_by_field_name("parameter")

    if only is not None:
        return (Parameter(_text(only), "positional", True),)

    listed = function.child_by_field_name("parameters")

    result: list[Parameter] = []

    for node in listed.named_children if listed is not None else []:
        pattern = node.child_by_field_name("pattern")

        # ``this`` only states a type; callers never pass it.
        if pattern is None or pattern.type == "this":
            continue

        is_rest = pattern.type == "rest_pattern"

        if is_rest:
            pattern = next(iter(_without_comments(pattern)), pattern)

        result.append(
            Parameter(
                name=(
                    _text(pattern)
                    if pattern.type == "identifier"
                    else f"{{{len(result) + 1}}}"
                ),
                kind="args" if is_rest else "positional",
                required=not is_rest
                and node.type == "required_parameter"
                and node.child_by_field_name("value") is None,
            ),
        )

    return tuple(result)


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
        "" if name is None else _text(name),
        None if alias is None else _text(alias),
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
        found.extend(_imports_near_mistakes(root, found))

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
                (None, _text(child), statement)
                for child in clause.named_children
                if child.type == "identifier"
            )

        elif clause.type == "import_clause":
            for child in clause.named_children:
                if child.type == "identifier":
                    names.append(("default", _text(child), child))

                elif child.type == "namespace_import":
                    names.extend(
                        ("*", _text(name), child)
                        for name in _without_comments(child)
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
        return [("*", _text(name), part) for name in _without_comments(part)]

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

    module = "" if source is None else _text(source)

    if not module:
        return

    for name, alias, place in names or [(None, None, statement)]:
        yield ImportRef(
            module=module,
            level=0,
            name=name,
            alias=alias,
            line=_line(place),
            end_line=_end_line(statement),
            is_reexport=is_reexport,
        )


def _dynamic_import(
    call: "Node",
) -> "Iterator[ImportRef]":
    """``import("m")`` or ``require("m")`` with a fixed string."""

    function = call.child_by_field_name("function")
    arguments = call.child_by_field_name("arguments")

    if function is None or arguments is None:
        return

    function = _unwrapped(function)

    if function.type != "import" and not (
        function.type == "identifier" and _text(function) == "require"
    ):
        return

    for written in _without_comments(arguments)[:1]:
        argument = _unwrapped(written)

        is_fixed = argument.type == "string" or (
            argument.type == "template_string"
            and all(
                part.type != "template_substitution"
                for part in argument.named_children
            )
        )

        if is_fixed:
            yield from _references(call, argument, [], is_reexport=False)


def _imports_near_mistakes(
    root: "Node",
    found: list[ImportRef],
) -> list[ImportRef]:
    """Imports the grammar could not read as such, not in ``found``.

    The words of a damaged file are still told apart from its strings and
    comments, so this looks for an import's words in order. Where text
    may have been taken for code, nothing is added: a missed import in a
    file marked ``partly_read`` is better than an invented one. It is no
    guarantee: with a mistake inside a tag or a comment's first two
    characters, the text after it looks like code.
    """

    known = _lines_by_module(found)

    text = root.text or b""

    added: list[ImportRef] = []

    # The last words read, the nearest first.
    words: deque[str] = deque([""] * 5, maxlen=5)

    # The import or export being written, and the names it passes on.
    statement: Node | None = None
    is_export = False
    names: list[tuple[str | None, str | None, Node]] = []
    names_end = 0

    # Nothing before this place counts.
    resume_at = 0

    closed_tags = set(_CLOSING_TAG.findall(text))

    stack = [root]

    while stack:
        node = stack.pop()

        if node.type in {"comment", "jsx_text", "regex"} or node.is_missing:
            continue

        start = node.start_byte - root.start_byte

        if node.type == "jsx_opening_element":
            # An element that was read whole never gets here.
            if start >= resume_at:
                resume_at = _element_end(text, start)

            continue

        if statement is not None and is_export and not names:
            names = _passed_on(node)
            names_end = node.end_byte - root.start_byte

        if node.type != "string" and node.child_count:
            stack.extend(reversed(_code_parts(node)))

            continue

        if start < resume_at:
            statement = None

            continue

        if node.type in {"'", '"', "regex_pattern"}:
            # A string or pattern without its end: this line is unsure,
            # and so is the rest if something longer may open on it.
            line_end = text.find(b"\n", start)

            resume_at = len(text) if line_end < 0 else line_end

            if any(
                text.find(opening, start, resume_at) >= 0
                for opening in (b"`", b"/*")
            ):
                resume_at = len(text)

        elif text.startswith(b"/*", start):
            resume_at = len(text)

        elif node.type == "`":
            # Any earlier one may be the one too many, which would make
            # text of all the code since, and code of the text.
            first = text.find(b"`")

            first_line = _line(root) + text.count(b"\n", 0, first)

            return [item for item in added if item.end_line < first_line]

        elif node.type == "<":
            tag = _OPENING_TAG.match(text, start)

            if tag is not None and tag[1] in closed_tags:
                resume_at = _element_end(text, start)

        if node.type == "string":
            place: Node | None = None

            if statement is not None and words[0] in {"from", "import"}:
                place = statement

            elif (
                words[0] == "("
                and words[1] in {"import", "require"}
                and words[2] not in {".", "?."}
            ):
                place = node

                # export import name = require("m")
                if (
                    statement is not None
                    and words[2] == "="
                    and words[4] == "import"
                ):
                    place = statement
                    names = [(None, words[3], statement)]

            module = _text(node)
            line = _line(node)

            if (
                place is not None
                and module
                and not node.has_error
                and not _is_known(known.get(module, []), line)
            ):
                if place is not statement or not names:
                    names = [(None, None, place)]

                added.extend(
                    ImportRef(
                        module=module,
                        level=0,
                        name=name,
                        alias=alias,
                        line=_line(where),
                        end_line=line,
                        is_reexport=is_export and words[0] == "from",
                    )
                    for name, alias, where in names
                )

            words.appendleft("")

            if place is not None:
                statement = None
                names = []

            continue

        word = _text(node)

        if word in {"import", "export"} and _starts_line(text, start):
            statement = node
            is_export = word == "export"
            names = []

        elif (word not in _CLAUSE_WORDS and not word.isidentifier()) or (
            # After the names comes ``from``, or another statement.
            names and start >= names_end and word != "from"
        ):
            statement = None

        words.appendleft(word)

    return added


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
        depth += -1 if tag[1] else 1

        if depth == 0:
            return tag.end()

    return len(text)
