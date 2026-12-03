// Runs the "Check against the source" Code node from the exported workflow
// against model outputs, with the same $ and $input helpers n8n gives it.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

