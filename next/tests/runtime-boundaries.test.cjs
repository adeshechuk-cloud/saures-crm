const assert = require('node:assert/strict');
const { test } = require('node:test');
const fs = require('node:fs');
const path = require('node:path');
const ts = require('typescript');

const root = path.join(__dirname, '..');

function sources(directory) {
  return fs.readdirSync(directory, { withFileTypes: true }).flatMap(entry => {
    const target = path.join(directory, entry.name);
    if (entry.isDirectory()) return sources(target);
    return entry.name.endsWith('.ts') ? [target] : [];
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
