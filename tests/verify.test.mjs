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

const invoice = 'Рахунок № INV-2026-0412 від ТОВ "Світлопарк" на суму 18 450,00 грн. Оплатити до 15.12.2026.';
const fields = {
  document_number: 'INV-2026-0412', vendor: 'ТОВ "Світлопарк"', amount: 18450, currency: 'UAH', due_date: '15.12.2026',
};

test('fields that are in the text pass', () => {
  const result = check(invoice, fields);
  assert.equal(result.verified, true);
  assert.deepEqual(result.problems, []);
});

test('an amount written as text is parsed the same way', () => {
  assert.equal(check(invoice, { ...fields, amount: '18 450,00' }).verified, true);
});

test('an amount the model calculated from words is rejected', () => {
  const text = 'Рахунок № ПР-118 від ТОВ "Будмаркет" на вісімнадцять тисяч гривень, оплатити до 20.12.2026.';
  const result = check(text, { document_number: 'ПР-118', amount: 18000, currency: 'UAH' });
  assert.equal(result.verified, false);
  assert.deepEqual(result.problems, ['amount 18000 is not in the text']);
});

test('a document number that is not in the text is rejected', () => {
  const result = check(invoice, { ...fields, document_number: 'INV-2026-9999' });
  assert.equal(result.verified, false);
  assert.equal(result.checks.document_number, false);
});

test('a currency the text does not mention is rejected', () => {
  const result = check('Invoice A-7 total 1 200,00, due 01.01.2027', { document_number: 'A-7', amount: 1200, currency: 'EUR' });
  assert.equal(result.checks.currency, false);
  assert.equal(result.verified, false);
});

test('US number format and the dollar sign are understood', () => {
  const text = 'Invoice #A-7731 from Northwind Analytics LLC. Total due: $1,250.50 (due 17 Dec 2026).';
  const result = check(text, { document_number: 'A-7731', amount: 1250.5, currency: 'USD' });
  assert.equal(result.verified, true);
});

test('a missing amount is reported, not guessed', () => {
  const text = 'Рахунок INV-2026-0415 від ФОП Коваленко, сума як у договорі.';
  const result = check(text, { document_number: 'INV-2026-0415' });
  assert.equal(result.amount, null);
  assert.ok(result.problems.includes('no amount'));
});
