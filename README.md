# verstak-n8n

Invoice and request intake with human approval, built in self-hosted n8n.
It is the n8n version of [verstak-agent](https://github.com/Galactic717/verstak-agent):
a local LLM reads the invoice, a separate step checks the result against the original text,
and nothing is recorded until a person approves it.

![An approved run in the n8n executions view](docs/01-execution-approved.png)

## What it does

- Takes invoices two ways: an HTTP API with an `Idempotency-Key` header, and an n8n form where people paste text or attach a PDF.
- A local Gemma 4 12B (llama.cpp, OpenAI-compatible API) pulls out the number, vendor, amount, currency and due date.
- A check step looks for the number, amount and currency in the original text. If one is missing, the run stops as `needs_correction` and never reaches a reviewer.
- The run then waits on an approval form behind a reviewer login. Only an approved run is written to `invoice_cases`, once per run.
- A repeated request returns the run that already exists, and the same key with different text gets `409`.
- A reviewer inbox page lists runs waiting for approval, and a status endpoint shows any run to the client that sent it.
- If the model is down, the run is marked `failed` with the error instead of hanging. Unexpected errors go to an error log table.

## Workflows

| Workflow | Nodes | What it is for |
| --- | ---: | --- |
| [Invoice API](workflows/api.json) | 13 | `POST /webhook/invoice-intake`, `GET /webhook/invoice-runs?run_id=...`, `GET /webhook/review-inbox` |
| [Invoice form](workflows/form.json) | 8 | Form with a text field and a PDF upload, PDF text extraction, result page |
| [Register run](workflows/register.json) | 10 | Shared sub-workflow: SHA-256 of the text, idempotency lookup, new / repeat / conflict |
| [Processing](workflows/process.json) | 14 | LLM extraction, check against the source, approval form, write the case |
| [Error log](workflows/errors.json) | 2 | Error Trigger that saves failures to the `pipeline_errors` table |

