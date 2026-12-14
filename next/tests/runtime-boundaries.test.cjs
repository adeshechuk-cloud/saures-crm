const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('typescript');

const root = path.join(__dirname, '..');

function sources(directory, pattern = /\.ts$/) {
  return fs.readdirSync(directory, { withFileTypes: true }).flatMap(entry => {
    const target = path.join(directory, entry.name);
    if (entry.isDirectory()) return sources(target, pattern);
    return pattern.test(entry.name) ? [target] : [];
  });
}

test('runtime API and core have no direct outbound HTTP client or model wiring', () => {
  const sourcesToCheck = [
    ...sources(path.join(root, 'apps/api/src')),
    ...sources(path.join(root, 'packages/core')).filter(file => path.basename(file) !== 'ollama.ts'),
  ];
  const forbidden = /^(?:node:)?(?:https|net|tls|http2|dns(?:\/promises)?|child_process|undici|axios|node-fetch|got|openai|@openai\/.*|@azure\/openai|n8n|langchain)$/i;
  for (const file of sourcesToCheck) {
    const tree = ts.createSourceFile(file, fs.readFileSync(file, 'utf8'), ts.ScriptTarget.Latest, true);
    function moduleName(name, typeOnly = false) {
      assert(!forbidden.test(name) && !/(?:^|\/)ollama(?:\.js)?$/i.test(name), file);
      assert(!/^(?:node:)?http$/.test(name) || typeOnly, file);
    }
    function visit(node) {
      // Reject references as well as direct calls to catch aliases of global transports.
      if (ts.isIdentifier(node)) assert(!['fetch', 'WebSocket', 'XMLHttpRequest'].includes(node.text), file);
      if (ts.isElementAccessExpression(node) && ts.isStringLiteral(node.argumentExpression)) {
        assert(!['fetch', 'WebSocket', 'XMLHttpRequest'].includes(node.argumentExpression.text), file);
      }
      if (ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) {
        const name = node.moduleSpecifier;
        if (name && ts.isStringLiteral(name)) moduleName(name.text, ts.isImportDeclaration(node) && node.importClause?.isTypeOnly);
      }
      if (ts.isCallExpression(node) || ts.isNewExpression(node)) {
        const name = node.expression.getText(tree);
        assert(!/(?:^|\.)(?:fetch|WebSocket)$/.test(name), file);
        if (name === 'require' || node.expression.kind === ts.SyntaxKind.ImportKeyword) {
          const specifier = node.arguments?.[0];
          assert(specifier && ts.isStringLiteral(specifier), file);
          moduleName(specifier.text);
        }
      }
      ts.forEachChild(node, visit);
    }
    visit(tree);
  }
  const packages = require('../package-lock.json').packages;
  assert(!Object.keys(packages).some(name => /\/(?:@openai\/|@azure\/openai$|@langchain\/|openai$|n8n$|langchain$)/i.test(name)));
});

const serverSources = [
  ...sources(path.join(root, 'apps/api/src')),
  ...sources(path.join(root, 'packages/core')),
  ...sources(path.join(root, 'packages/contracts')),
];
const trees = new Map(serverSources.map(file => [
  file, ts.createSourceFile(file, fs.readFileSync(file, 'utf8'), ts.ScriptTarget.Latest, true),
]));

test('server source value imports have no cycles', () => {
  const graph = new Map();
  for (const [file, tree] of trees) {
    const edges = [];
    for (const node of tree.statements) {
      if (!ts.isImportDeclaration(node) && !ts.isExportDeclaration(node)) continue;
      if (node.isTypeOnly || node.importClause?.isTypeOnly) continue;
      const name = node.moduleSpecifier?.text;
      if (!name?.startsWith('.')) continue;
      const base = path.resolve(path.dirname(file), name.replace(/\.js$/, ''));
      const target = [base + '.ts', path.join(base, 'index.ts')].find(candidate => trees.has(candidate));
      if (target) edges.push(target);
    }
    graph.set(file, edges);
  }
  const active = new Set();
  const checked = new Set();
  function check(file) {
    if (checked.has(file)) return;
    assert(!active.has(file), [...active, file].map(item => path.relative(root, item)).join(' -> '));
    active.add(file);
    for (const edge of graph.get(file)) check(edge);
    active.delete(file);
    checked.add(file);
  }
  for (const file of graph.keys()) check(file);
});

function decorators(node) {
  return (ts.canHaveDecorators(node) && ts.getDecorators(node)) || [];
}

function decoratorCall(node, name) {
  return decorators(node).map(decorator => decorator.expression).find(
    expression => ts.isCallExpression(expression) && expression.expression.getText() === name,
  );
}

test('API endpoints have a recognized guard unless explicitly public', () => {
  const syntheticChallenges = new Set([
    'AuthController.acceptInvite',
    'AuthController.requestReset',
    'AuthController.confirmReset',
    'AuthController.verifyMfa',
  ]);
  const publicRoutes = new Set([
    ...syntheticChallenges,
    'AuthController.capabilities',
    'AuthController.login',
    'CustomerAuthController.login',
    'PartnerAuthController.login',
    'PlatformHealthController.live',
    'PlatformHealthController.ready',
    'PilotHealthController.live',
    'PilotHealthController.ready',
  ]);
  const actualPublic = new Set();
  const recognizedGuards = new Set(['AuthGuard', 'ApiDocumentationGuard', 'CustomerGuard', 'PartnerGuard']);
  function guarded(node) {
    return decoratorCall(node, 'UseGuards')?.arguments.some(arg => recognizedGuards.has(arg.getText()));
  }
  for (const tree of trees.values()) {
    for (const node of tree.statements) {
      if (!ts.isClassDeclaration(node) || !decoratorCall(node, 'Controller')) continue;
      for (const member of node.members) {
        if (!ts.isMethodDeclaration(member)) continue;
        const verbs = ['Get', 'Post', 'Put', 'Patch', 'Delete', 'Options', 'Head', 'All', 'Search'];
        if (!verbs.some(verb => decoratorCall(member, verb))) continue;
        if (guarded(node) || guarded(member)) continue;
        const identifier = node.name.getText() + '.' + member.name.getText();
        assert(publicRoutes.has(identifier), identifier);
        if (syntheticChallenges.has(identifier)) {
          assert.equal(member.body?.statements[0]?.getText(), 'requireSyntheticAuth();', identifier);
        }
        actualPublic.add(identifier);
      }
    }
  }
  assert.deepEqual(actualPublic, publicRoutes);
});

test('Core outbox protocol remains in its worker and synthetic projection writer', () => {
  const coreSchema = /saures_core_dev\s*\.\s*([a-z_]+)/gi;
  const allowed = new Map([
    ['apps/api/src/internal-outbox-worker.ts', new Set(['claim_internal', 'receive_internal', 'finish_internal'])],
    ['apps/api/src/outbox-lifecycle.ts', new Set(['runtime_projection', 'require_runtime_version', 'write_runtime_projection'])],
    ['apps/api/src/core-diagnostics.ts', new Set(['queue_metrics'])],
    ['apps/api/src/module-flags.ts', new Set(['module_flag_snapshot', 'update_module_flag'])],
  ]);
  for (const [file, tree] of trees) {
    const relative = path.relative(root, file).split(path.sep).join('/');
    for (const match of tree.text.matchAll(coreSchema)) {
      assert(allowed.get(relative)?.has(match[1]), relative + ' -> ' + match[1]);
    }
  }
});

test('browser fetch calls start with a fixed same-origin CRM API path', () => {
  function prefix(expression) {
    if (ts.isStringLiteral(expression) || ts.isNoSubstitutionTemplateLiteral(expression)) return expression.text;
    if (ts.isTemplateExpression(expression)) return expression.head.text;
    if (ts.isBinaryExpression(expression) && expression.operatorToken.kind === ts.SyntaxKind.PlusToken) {
      return prefix(expression.left);
    }
    return '';
  }
  for (const file of sources(path.join(root, 'apps/web/src'), /\.tsx?$/)) {
    const tree = ts.createSourceFile(file, fs.readFileSync(file, 'utf8'), ts.ScriptTarget.Latest, true);
    function visit(node) {
      if (ts.isIdentifier(node) && node.text === 'fetch') {
        const call = node.parent;
        assert(ts.isCallExpression(call) && call.expression === node && call.arguments.length > 0 &&
          /^\/api\/(?:pilot|v1)\//.test(prefix(call.arguments[0])), file);
      }
      ts.forEachChild(node, visit);
    }
    visit(tree);
  }
});
