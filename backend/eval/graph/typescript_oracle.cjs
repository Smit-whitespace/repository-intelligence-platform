// Ask the TypeScript compiler who uses which definition. Only reads files.
//
//   node typescript_oracle.cjs < {"root", "nodeModules", "files"}
//
// Prints {"files", "uses", "unknown", "classes"}. A use is [target file, name,
// kind, file, line], and an unknown one, of a member of `any` or of a class with
// a base that is `any`, [file, line, name]. A class is [file, name], used or not.
// The kinds "function", "class", "method" and "value" are definitions that the
// graph should have; any other says what it is that the graph leaves out by
// design. Names and lines follow the graph: a member is `Owner.name`, `export
// default <expression>` is "default", a call has the line where the whole call
// starts and any other name its own. No use: closing tags, names being declared,
// and the keys of an object.

const fs = require("fs");
const path = require("path");

const { root, nodeModules, files } = JSON.parse(fs.readFileSync(0, "utf8"));
const ts = require(path.join(nodeModules, "typescript"));

const slashes = (name) => name.replace(/\\/g, "/");
const wanted = new Map(
  files.map((name) => [slashes(path.resolve(root, name)).toLowerCase(), name]),
);
const nameOf = (source) => wanted.get(slashes(path.resolve(source.fileName)).toLowerCase());

// The programs

function configurations() {
  const found = new Map();
  const waiting = [];
  for (const file of files) {
    for (let folder = path.dirname(file); ; folder = path.dirname(folder)) {
      waiting.push(path.resolve(root, folder, "tsconfig.json"));
      if (folder === "." || folder === path.dirname(folder)) break;
    }
  }
  const host = { ...ts.sys, onUnRecoverableConfigFileDiagnostic() {} };
  while (waiting.length) {
    const name = waiting.pop();
    if (found.has(name) || !fs.existsSync(name)) continue;
    const parsed = ts.getParsedCommandLineOfConfigFile(name, {}, host);
    found.set(name, parsed);
    for (const other of (parsed && parsed.projectReferences) || []) {
      waiting.push(path.resolve(ts.resolveProjectReferencePath(other)));
    }
  }
  return [...found.values()].filter((parsed) => parsed && parsed.fileNames.length);
}

function program(fileNames, given) {
  const options = { ...given, noEmit: true, typeRoots: [path.join(nodeModules, "@types")] };
  const host = ts.createCompilerHost(options);
  // The packages may be kept elsewhere than beside the code.
  const beside = path.join(path.dirname(nodeModules), "any.ts");
  host.resolveModuleNameLiterals = (literals, file, redirected, used) =>
    literals.map((literal) => {
      const own = ts.resolveModuleName(literal.text, file, used, host);
      return own.resolvedModule || literal.text.startsWith(".")
        ? own
        : ts.resolveModuleName(literal.text, beside, used, host);
    });
  return ts.createProgram(fileNames, options, host);
}

// The name of a declaration, as the graph gives it: [name, is on an interface]

const isWrapper = (node) =>
  ts.isParenthesizedExpression(node) ||
  ts.isAsExpression(node) ||
  ts.isSatisfiesExpression(node) ||
  ts.isNonNullExpression(node) ||
  ts.isTypeAssertionExpression(node);

function outermost(node) {
  while (isWrapper(node.parent)) node = node.parent;
  return node;
}

const isTop = (node) => ts.isSourceFile(node.parent);

function variableName(node) {
  let at = node;
  while (ts.isBindingElement(at)) at = at.parent.parent;
  const isGlobal =
    ts.isVariableDeclaration(at) &&
    ts.isVariableDeclarationList(at.parent) &&
    ts.isVariableStatement(at.parent.parent) &&
    isTop(at.parent.parent);
  return isGlobal && ts.isIdentifier(node.name) ? node.name.text : null;
}

function inner(node) {
  while (isWrapper(node)) node = node.expression;
  return node;
}

const isFunction = (node) => ts.isArrowFunction(node) || ts.isFunctionExpression(node);

function kindOfValue(node) {
  const value = node && inner(node);
  if (value && isFunction(value)) return "function";
  return value && ts.isClassExpression(value) ? "class" : "value";
}

const inNamespace = (node) => ts.isModuleBlock(node.parent);

// The top-level name that holds a class or an object.
function holder(node) {
  if (ts.isClassDeclaration(node)) return isTop(node) ? topName(node) : null;
  const value = outermost(node);
  if (ts.isExportAssignment(value.parent)) return "default";
  const isValue = ts.isVariableDeclaration(value.parent) && value.parent.initializer === value;
  return isValue ? variableName(value.parent) : null;
}

const topName = (node) => (node.name ? node.name.text : "default");

function memberName(node) {
  if (ts.isConstructorDeclaration(node)) return "constructor";
  const name = node.name;
  const isPlain =
    name && (ts.isIdentifier(name) || ts.isPrivateIdentifier(name) || ts.isStringLiteral(name));
  return isPlain ? name.text : null;
}

// What a declared name is: [name, kind], or null for parameters and the like.
function describe(node, symbol) {
  if (ts.isVariableDeclaration(node) || ts.isBindingElement(node)) {
    const kind = kindOfValue(ts.isVariableDeclaration(node) ? node.initializer : undefined);
    const name = variableName(node);
    if (name) return [name, kind];
    const list = node.parent.parent;
    if (ts.isVariableStatement(list) && inNamespace(list)) return [symbol.name, "namespace member"];
    return kind === "value" ? null : [`<local>.${symbol.name}`, "local definition"];
  }
  if (ts.isExportAssignment(node)) return ["default", kindOfValue(node.expression)];
  if (ts.isEnumMember(node)) return [`${node.parent.name.text}.${symbol.name}`, "enum member"];
  const isValue =
    ts.isInterfaceDeclaration(node) ||
    ts.isTypeAliasDeclaration(node) ||
    ts.isEnumDeclaration(node) ||
    ts.isModuleDeclaration(node);
  if (isValue || ts.isFunctionDeclaration(node) || ts.isClassDeclaration(node)) {
    const kind = isValue ? "value" : ts.isClassDeclaration(node) ? "class" : "function";
    if (isTop(node)) return [topName(node), kind];
    return [symbol.name, inNamespace(node) ? "namespace member" : "local definition"];
  }
  if (ts.isClassExpression(node)) {
    const name = holder(node);
    return name ? [name, "class"] : [symbol.name, "local definition"];
  }
  // `constructor(private x)`, and `this.x = 1` in JavaScript.
  const isAssigned = ts.isBinaryExpression(node) || ts.isPropertyAccessExpression(node);
  if (ts.isParameter(node) || isAssigned) {
    return symbol.flags & ts.SymbolFlags.Property ? [`<field>.${symbol.name}`, "field"] : null;
  }
  return describeMember(node);
}

function describeMember(node) {
  // The T of `class Box<T>` has the class as its parent, but is no member.
  if (ts.isTypeParameterDeclaration(node)) return null;
  const name = memberName(node);
  const owner = node.parent;
  if (name === null) return null;
  const value = ts.isPropertyDeclaration(node) || ts.isPropertyAssignment(node);
  const isCode = !value || kindOfValue(node.initializer) === "function";
  if (ts.isClassLike(owner)) {
    const held = holder(owner);
    if (!isCode) return [`${held}.${name}`, "field"];
    return held ? [`${held}.${name}`, "method"] : [`<local>.${name}`, "local definition"];
  }
  if (ts.isObjectLiteralExpression(owner)) {
    const held = holder(owner);
    if (!held) return [`<object>.${name}`, "field"];
    const isShort = ts.isShorthandPropertyAssignment(node);
    return [`${held}.${name}`, isCode && !isShort ? "method" : "value"];
  }
  if (ts.isInterfaceDeclaration(owner)) return [`${owner.name.text}.${name}`, "interface field"];
  if (ts.isTypeLiteralNode(owner)) {
    const alias = ts.isTypeAliasDeclaration(owner.parent) ? owner.parent.name.text : "(type)";
    return [`${alias}.${name}`, "interface field"];
  }
  return null;
}

// The uses

const uses = new Map();
const read = new Set();

const unknown = new Map();
const classes = [];

const lineOf = (node) => {
  const source = node.getSourceFile();
  return source.getLineAndCharacterOfPosition(node.getStart(source)).line + 1;
};

function add(node, symbol, declarations, at, isCall) {
  for (const declaration of declarations || []) {
    const target = nameOf(declaration.getSourceFile());
    const found = target && describe(declaration, symbol);
    if (!found) continue;
    const kind = isCall && found[1] === "interface field" ? "called interface member" : found[1];
    const use = [target, found[0], kind, nameOf(node.getSourceFile()), lineOf(at)];
    uses.set(JSON.stringify(use), use);
  }
}

function addUnknown(node, at) {
  const member = [nameOf(node.getSourceFile()), lineOf(at), node.text];
  unknown.set(JSON.stringify(member), member);
}

// Where the graph says that a name is used, and whether it is called there.
function whereUsed(node) {
  let value = node;
  const parent = node.parent;
  const isMember =
    (ts.isPropertyAccessExpression(parent) && parent.name === node) ||
    (ts.isElementAccessExpression(parent) && parent.argumentExpression === node);
  if (isMember) value = parent;
  value = outermost(value);
  const user = value.parent;
  const isCallee =
    ((ts.isCallExpression(user) || ts.isNewExpression(user)) && user.expression === value) ||
    (ts.isTaggedTemplateExpression(user) && user.tag === value) ||
    ((ts.isJsxOpeningElement(user) || ts.isJsxSelfClosingElement(user)) && user.tagName === value);
  if (isCallee) return [user, true];
  const isBase = ts.isExpressionWithTypeArguments(user) && ts.isHeritageClause(user.parent);
  return [isBase ? value : node, false];
}

const isIndex = (node) =>
  ts.isStringLiteralLike(node) &&
  ts.isElementAccessExpression(node.parent) &&
  node.parent.argumentExpression === node;

function visitor(checker) {
  // `const x = require("m")` is an alias for TypeScript, but x is a name of this file.
  const isVariable = (node) => ts.isVariableDeclaration(node) || ts.isBindingElement(node);
  const original = (symbol) =>
    symbol &&
    symbol.flags & ts.SymbolFlags.Alias &&
    !(symbol.declarations || []).some(isVariable)
      ? checker.getAliasedSymbol(symbol)
      : symbol;

  const note = (node, symbol, at = node, isCall = false) => {
    const found = original(symbol);
    if (found) add(node, found, found.declarations, at, isCall);
  };

  // Whether a member that is not found may be there all the same.
  function isUnknown(type) {
    const known = checker.getApparentType(checker.getNonNullableType(type));
    if (known.flags & ts.TypeFlags.Any) return true;
    if (known.isUnion()) return known.types.some(isUnknown);
    return ((known.symbol && known.symbol.declarations) || []).some((declaration) => {
      const base = ts.isClassLike(declaration) && ts.getEffectiveBaseTypeNode(declaration);
      if (!base) return false;
      const isAny = checker.getTypeAtLocation(base.expression).flags & ts.TypeFlags.Any;
      return isAny || isUnknown(checker.getTypeAtLocation(base));
    });
  }

  function noteName(node) {
    const parent = node.parent;
    if (ts.isShorthandPropertyAssignment(parent) && parent.name === node) {
      note(node, checker.getShorthandAssignmentValueSymbol(parent));
      return;
    }
    if (ts.isBindingElement(parent) && (parent.name === node || parent.propertyName === node)) {
      // `const { a } = b` and `const { a: c } = b` use `b.a`.
      const isProperty = (parent.propertyName || parent.name) === node && !parent.dotDotDotToken;
      if (ts.isObjectBindingPattern(parent.parent) && isProperty) {
        const from = checker.getTypeAtLocation(parent.parent);
        const member = from.getProperty(node.text);
        if (member) note(node, member);
        else if (isUnknown(from)) addUnknown(node, node);
      }
      return;
    }
    const isAccess = ts.isPropertyAccessExpression(parent);
    if (parent.name === node && !isAccess) return;
    const isMember = (isAccess && parent.name === node) || isIndex(node);
    // The name of an imported module may be `any` and have a symbol all the same.
    const symbol = checker.getSymbolAtLocation(node);
    if (isMember && !symbol && isUnknown(checker.getTypeAtLocation(parent.expression))) {
      addUnknown(node, whereUsed(node)[0]);
      return;
    }
    note(node, symbol, ...whereUsed(node));
  }

  function noteNames(node) {
    if (ts.isImportClause(node) && node.name) note(node, checker.getSymbolAtLocation(node.name));
    if (ts.isImportSpecifier(node)) note(node, checker.getSymbolAtLocation(node.name));
    if (ts.isExportSpecifier(node)) {
      const isFromHere = !node.parent.parent.moduleSpecifier;
      note(
        node,
        isFromHere
          ? checker.getExportSpecifierLocalTargetSymbol(node)
          : checker.getSymbolAtLocation(node.name),
      );
    }
  }

  function noteConstructor(node) {
    const isSuper = ts.isCallExpression(node) && node.expression.kind === ts.SyntaxKind.SuperKeyword;
    if (!isSuper && !ts.isNewExpression(node)) return;
    const signature = checker.getResolvedSignature(node);
    const made = signature && signature.declaration;
    if (made && ts.isConstructorDeclaration(made)) add(node, made.symbol, [made], node, true);
  }

  return function visit(node) {
    if (ts.isJsxClosingElement(node)) return;
    if (ts.isImportSpecifier(node) || ts.isExportSpecifier(node)) {
      noteNames(node);
      return;
    }
    noteNames(node);
    noteConstructor(node);
    if (ts.isClassLike(node) && holder(node)) {
      classes.push([nameOf(node.getSourceFile()), holder(node)]);
    }
    if (ts.isIdentifier(node) || ts.isPrivateIdentifier(node) || isIndex(node)) noteName(node);
    ts.forEachChild(node, visit);
  };
}

function readAll(made) {
  const visit = visitor(made.getTypeChecker());
  const before = new Set(read);
  for (const source of made.getSourceFiles()) {
    const name = nameOf(source);
    if (!name || before.has(name)) continue;
    read.add(name);
    visit(source);
  }
}

for (const parsed of configurations()) readAll(program(parsed.fileNames, parsed.options));

// Files of no configuration, such as JavaScript ones.
const left = files.filter((name) => !read.has(name));

if (left.length) {
  const options = {
    allowJs: true,
    jsx: ts.JsxEmit.Preserve,
    module: ts.ModuleKind.ESNext,
    moduleResolution: ts.ModuleResolutionKind.Bundler,
    target: ts.ScriptTarget.ESNext,
  };
  readAll(program(left.map((name) => path.resolve(root, name)), options));
}

const found = { files: [...read], uses: [...uses.values()], unknown: [...unknown.values()] };
process.stdout.write(JSON.stringify({ ...found, classes }));
