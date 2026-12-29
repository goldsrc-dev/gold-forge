#!/usr/bin/env node
import { readFileSync } from 'node:fs';

const usage = 'Usage: node scripts/validate-message.mjs <message-file | ->';
const [file, ...extra] = process.argv.slice(2);
if (file === '--help') {
  console.log(usage);
  process.exit(0);
}
if (!file || extra.length) {
  console.error(usage);
  process.exit(2);
}

let message;
try {
  message = readFileSync(file === '-' ? 0 : file, 'utf8');
} catch (error) {
  console.error('Cannot read message. Check the file path and permissions:', error.message);
  process.exit(2);
}

function fail(rule, hint) {
  console.error('[' + rule + '] ' + hint);
  process.exitCode = 1;
}

const [header, ...lines] = message.replace(/^\uFEFF/, '').replace(/\r\n/g, '\n').replace(/\n+$/, '').split('\n');
const types = 'build chore ci docs feat fix perf refactor revert style test'.split(' ');
const parts = /^([a-z]+)(?:\(([^()\r\n]+)\))?(!)?: (.*)$/.exec(header);
if (!parts) {
  fail('header-format', 'Use a lowercase type, optional (scope) and !, a colon, one space and a subject.');
} else {
  const [, type, scope, , subject] = parts;
  if (!types.includes(type)) fail('type-enum', 'Choose one of: ' + types.join(', '));
  if (scope && scope !== scope.trim()) fail('scope', 'Remove whitespace around the scope.');
  if (!subject.trim()) fail('subject-empty', 'Describe the change after the colon.');
  else if (subject !== subject.trim()) fail('subject-space', 'Remove extra spaces around the subject.');
  else if (/^\p{Lu}/u.test(subject)) fail('subject-case', 'Start with a lowercase verb. Move names or tickets after it.');
  if (subject.endsWith('.')) fail('subject-full-stop', 'Remove the final period.');
}

if ([...header].length > 72) fail('header-max-length', 'Shorten the complete header to 72 characters or fewer.');
if (lines.length && (lines[0] !== '' || lines[1] === '')) {
  fail('body-leading-blank', 'Leave one blank line after the header.');
}
for (const [i, line] of lines.entries()) {
  if ([...line].length > 100) fail('line-length', 'Wrap line ' + (i + 2) + ' at 100 characters or fewer.');
}

const breaking = /^BREAKING[ -]CHANGE: \S/;
const trailer = /^(?:BREAKING[ -]CHANGE: |(?:Refs|Fixes|Closes)(?:: | #)|Signed-off-by: |Co-authored-by: )\S/i;
const first = lines.findIndex(line => trailer.test(line));
if (first >= 0) {
  if (lines[first - 1] !== '' || lines[first - 2] === '') {
    fail('footer-leading-blank', 'Leave one blank line before the footer block.');
  }
  if (lines.slice(first).includes('')) fail('footer-block', 'Keep all trailers in one contiguous block.');
}
if (Boolean(parts?.[3]) !== lines.some(line => breaking.test(line))) {
  fail('breaking-markers', 'For this default format, include both ! and a descriptive BREAKING CHANGE: footer.');
}
if ((parts?.[3] || parts?.[1] === 'revert') && !lines.slice(0, first < 0 ? lines.length : first).some(line => line.trim())) {
  fail('body-required', 'Explain the migration or reason for reverting before the footer block.');
}

if (!process.exitCode) console.log('Message passes the default structural checks.');
