// Runs the "Check against the source" Code node from the exported workflow
// against model outputs, with the same $ and $input helpers n8n gives it.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const workflow = JSON.parse(readFileSync(new URL('../workflows/process.json', import.meta.url), 'utf8'));
const code = workflow.nodes.find((n) => n.name === 'Check against the source').parameters.jsCode;

function check(sourceText, modelOutput) {
  const run = { run_id: 'run-1', source_text: sourceText };
  const $ = () => ({ first: () => ({ json: run }) });
  const $input = { first: () => ({ json: { output: modelOutput } }) };
  return new Function('$', '$input', code)($, $input)[0].json;
}

