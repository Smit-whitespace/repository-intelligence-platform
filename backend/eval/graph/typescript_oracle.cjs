// Ask the TypeScript compiler who uses which definition. Only reads files.
//
//   node typescript_oracle.cjs < {"root", "nodeModules", "files"}
//
// Prints {"files", "uses"}, where a use is [target file, name, is it a member
// of an interface, file, line]. Names and lines follow the graph: a member is
// `Owner.name`, `export default <expression>` is "default", a call has the line
// where the whole call starts and any other name its own. No use: closing tags,
// names being declared, and the keys of an object.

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

function nameInGraph(node) {
  if (ts.isVariableDeclaration(node) || ts.isBindingElement(node)) {
    return [variableName(node), false];
  }
  if (ts.isExportAssignment(node)) return ["default", false];
  const isNamed =
    ts.isFunctionDeclaration(node) ||
    ts.isClassDeclaration(node) ||
    ts.isInterfaceDeclaration(node) ||
    ts.isTypeAliasDeclaration(node) ||
    ts.isEnumDeclaration(node) ||
    ts.isModuleDeclaration(node);
  if (isNamed) return [isTop(node) ? topName(node) : null, false];
  if (ts.isClassExpression(node)) return [holder(node), false];
  const name = memberName(node);
  const owner = node.parent;
  if (name === null) return [null, false];
  if (ts.isClassLike(owner) || ts.isObjectLiteralExpression(owner)) {
    const held = holder(owner);
    return [held && `${held}.${name}`, false];
  }
  if (ts.isInterfaceDeclaration(owner)) return [`${owner.name.text}.${name}`, true];
  if (ts.isTypeLiteralNode(owner)) {
    const alias = ts.isTypeAliasDeclaration(owner.parent) ? owner.parent.name.text : "(type)";
    return [`${alias}.${name}`, true];
  }
  return [null, false];
}

// The uses

const uses = new Map();
const read = new Set();

function add(node, declarations, at, isCall) {
  const source = node.getSourceFile();
  const line = source.getLineAndCharacterOfPosition(at.getStart(source)).line + 1;
  for (const declaration of declarations || []) {
    const target = nameOf(declaration.getSourceFile());
    const [name, onInterface] = target ? nameInGraph(declaration) : [null, false];
    // A field of an interface is no method: only its calls count.
    if (!name || (onInterface && !isCall)) continue;
    const use = [target, name, onInterface, nameOf(source), line];
    uses.set(JSON.stringify(use), use);
  }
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
    if (found) add(node, found.declarations, at, isCall);
  };

  function noteName(node) {
    const parent = node.parent;
    if (ts.isShorthandPropertyAssignment(parent) && parent.name === node) {
      note(node, checker.getShorthandAssignmentValueSymbol(parent));
      return;
    }
    if (ts.isBindingElement(parent) && parent.name === node) {
      // `const { a } = b` uses `b.a`.
      if (ts.isObjectBindingPattern(parent.parent) && !parent.propertyName && !parent.dotDotDotToken)
        note(node, checker.getTypeAtLocation(parent.parent).getProperty(node.text));
      return;
    }
    const isAccess = ts.isPropertyAccessExpression(parent);
    if (parent.name === node && !isAccess) return;
    note(node, checker.getSymbolAtLocation(node), ...whereUsed(node));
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
    if (made && ts.isConstructorDeclaration(made)) add(node, [made], node, true);
  }

  return function visit(node) {
    if (ts.isJsxClosingElement(node)) return;
    if (ts.isImportSpecifier(node) || ts.isExportSpecifier(node)) {
      noteNames(node);
      return;
    }
    noteNames(node);
    noteConstructor(node);
    const isIndex =
      ts.isStringLiteralLike(node) &&
      ts.isElementAccessExpression(node.parent) &&
      node.parent.argumentExpression === node;
    if (ts.isIdentifier(node) || ts.isPrivateIdentifier(node) || isIndex) noteName(node);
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

process.stdout.write(JSON.stringify({ files: [...read], uses: [...uses.values()] }));
