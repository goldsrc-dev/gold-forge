#!/usr/bin/env node
import { spawnSync } from 'node:child_process';
import { readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const args = process.argv.slice(2);
if (args.length && (args.length !== 1 || args[0] !== '--commitlint')) {
  console.error('Usage: node scripts/verify.mjs [--commitlint]');
  process.exit(2);
}
const validator = fileURLToPath(new URL('validate-message.mjs', import.meta.url));
const tools = [[validator, '-']];
if (args.length) {
  const require = createRequire(resolve('package.json'));
  try {
    const cli = require.resolve('@commitlint/cli/cli.js');
    require.resolve('@commitlint/config-conventional');
    tools.push([cli, '--extends', '@commitlint/config-conventional']);
  } catch (error) {
    console.error('Run --commitlint from a directory with the CLI and conventional preset installed.', error.message);
    process.exit(2);
  }
}

let source;
try {
  source = readFileSync(new URL('../references/examples.md', import.meta.url), 'utf8').replace(/\r\n/g, '\n');
} catch (error) {
  console.error('Cannot read references/examples.md. Check the file path and permissions.', error.message);
  process.exit(2);
}
const examples = Array.from(source.matchAll(/^```text\n([\s\S]*?)\n```$/gm), match => match[1]);
const breaking = examples.find(text => text.includes('BREAKING CHANGE:'));
if (examples.length < 8 || !breaking) {
  console.error('Missing example messages or breaking footer in references/examples.md. Check the text fences.');
  process.exit(2);
}
examples.push(breaking.replace('BREAKING CHANGE:', 'BREAKING-CHANGE:'));
const signoff = 'Signed-off-by: Alex Rivera <alex.rivera@example.com>';
examples.push(breaking + '\n' + signoff);
const invalid = [
  // Message, offline rule, optional differing preset rule (null for offline-only checks).
  ['feat(auth): PROJ-123 add passkey authentication', 'subject-case'],
  ['feat(api): GraphQL query endpoint', 'subject-case'],
  ['[PROJ-123] feat(auth): add passkey authentication', 'header-format', 'type-empty'],
  ['feat(auth): ' + 'a'.repeat(95), 'header-max-length'],
  ['feat(auth): add passkey authentication.', 'subject-full-stop'],
  ['Feat(auth): add passkey authentication', 'header-format', 'type-case'],
  ['feature(auth): add passkey authentication', 'type-enum'],
  ['feat(auth): ', 'subject-empty'],
  ['fix: ' + 'a'.repeat(68), 'header-max-length', null],
  ['fix:  repair token', 'subject-space', null],
  ['fix: change label\nMissing blank', 'body-leading-blank', null],
  ['fix: change label\n\n' + 'a'.repeat(101), 'line-length', 'body-max-line-length'],
  ['fix: change label\n\nText\nRefs: OPS-1', 'footer-leading-blank', null],
  ['fix: change label\n\nFixes #1\n\nRefs: OPS-1', 'footer-block', null],
  [breaking + '\n\n' + signoff, 'footer-block', null],
  ['feat!: drop endpoint\n\nUse v2.', 'breaking-markers', null],
  ['feat: drop endpoint\n\nUse v2.\n\nBREAKING CHANGE: v1 is unavailable', 'breaking-markers', null],
  ['feat!: drop endpoint\n\nBREAKING CHANGE: v1 is unavailable', 'body-required', null],
  ['revert: fix: drop endpoint', 'body-required', null],
  ['', 'header-format', null],
];

let passed = 0;
let failed = 0;
for (const [index, command] of tools.entries()) {
  function check(input, rule) {
    const result = spawnSync(process.execPath, command, { input, encoding: 'utf8', windowsHide: true });
    const output = result.error?.message || result.stdout + result.stderr;
    const ok = rule ? result.status === 1 && output.includes('[' + rule + ']') : result.status === 0;
    if (ok) passed++;
    else {
      failed++;
      console.error(index ? 'commitlint' : 'offline', 'expected', rule || 'success', 'for', JSON.stringify(input), output);
    }
  }
  for (const message of examples) check(message);
  if (!index) {
    check('fix: ' + 'a'.repeat(67));
    check('\uFEFFfix: handle unicode\r\n\r\nСохранять текст.\r\n');
  }
  for (const [message, offline, preset = offline] of invalid) {
    const rule = index ? preset : offline;
    if (rule) check(message, rule);
  }
}
console.log(passed + ' checks passed, ' + failed + ' failed (' + (args.length ? 'offline and commitlint' : 'offline') + ').');
if (failed) process.exitCode = 1;
