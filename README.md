# verstak-n8n

Invoice and request intake with human approval, built in self-hosted n8n.
It is the n8n version of [verstak-agent](https://github.com/Galactic717/verstak-agent):
a local LLM reads the invoice, a separate step checks the result against the original text,
and nothing is recorded until a person approves it.

![An approved run in the n8n executions view](docs/01-execution-approved.png)

## What it does

- Takes invoices two ways: an HTTP API with an `Idempotency-Key` header, and an n8n form where people paste text or attach a PDF.
