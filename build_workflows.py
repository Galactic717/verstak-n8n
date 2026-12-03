"""Build the invoice-approval n8n workflows and deploy them to a self-hosted n8n.

python build_workflows.py            build everything offline and print a summary
python build_workflows.py --deploy   create or update the workflows by name, publish them
                                     and export them to workflows/*.json

Deploying needs N8N_API_KEY (an n8n API key) and optionally N8N_URL (default http://localhost:5678).
Set PROJECT, TABLES and CREDS below to the ids from your own n8n instance first.
"""
import json
import os
import sys
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).parent
OUT = ROOT / "workflows"
N8N = os.environ.get("N8N_URL", "http://localhost:5678").rstrip("/") + "/api/v1"
# Ids from your n8n instance: project, data tables and credentials.
PROJECT = "Mq3o22OZHPj8KdI1"
TABLES = {
    "invoice_runs": "fa1BIN4QZdp3ouZM",
    "invoice_cases": "NCRGFEPDRQ3OBy19",
    "pipeline_errors": "b70FGEC0eoSYgO2P",
}
CREDS = {
    "llm": {"openAiApi": {"id": "oR17zCvrU8bp1JE6", "name": "Local Gemma 4 12B (llama.cpp)"}},
    "intake": {"httpHeaderAuth": {"id": "0D4AG37hRaK6bPwb", "name": "Invoice intake key"}},
    "reviewer": {"httpBasicAuth": {"id": "hklPFsoOqtgUKHAo", "name": "Reviewer inbox login"}},
}
MODEL = "gemma-4-12b-it-Q8_0"

NAMES = {
    "errors": "Invoice pipeline · error log",
    "process": "Invoice processing · extract, verify, approve",
    "register": "Invoice intake · register run (shared)",
    "api": "Invoice API · intake, status, reviewer inbox",
    "form": "Invoice form · paste text or upload PDF",
}


# Canvas layout: node name -> (x, y), sticky name -> (x, y, width, height).
LAYOUT = {
    # processing
    "Note: extract": (-80, -320, 1040, 720), "Note: approve": (1000, -320, 1460, 720),
    "When intake starts a run": (0, 0), "Mark as extracting": (240, 0), "Extract invoice fields": (480, 0),
    "Gemma 4 12B (local)": (500, 220), "Check against the source": (760, 0), "Mark extraction failed": (760, 200),
    "All key fields found?": (1060, 0), "Save fields, wait for reviewer": (1300, -100),
    "Mark needs correction": (1300, 160), "Reviewer decision": (1540, -100), "Approved?": (1780, -100),
    "Record the approved case": (2020, -160), "Mark approved": (2260, -160), "Mark rejected": (2020, 60),
    # register
    "Note: register": (-80, -520, 2480, 920),
    "When a channel registers a run": (0, 0), "SHA-256 of the text": (240, 0),
    "Resolve the idempotency key": (480, 0), "Find a run with this key": (720, 0),
    "New, repeat or conflict?": (960, 0), "Save the new run": (1200, -240), "First run with this key": (1440, -240),
    "Did this request win?": (1680, -240), "Start processing": (1920, -340), "Outcome: new": (2160, -340),
    "Remove the duplicate row": (1920, -140), "Answer with the first run": (2160, -140),
    "Outcome: repeat": (1200, 60), "Outcome: conflict": (1200, 240),
    # api
    "Note: intake": (-80, -300, 1240, 560), "Note: status": (-80, 300, 1240, 300),
    "Note: inbox": (-80, 640, 1240, 300),
    "POST /invoice-intake": (0, 0), "Read the request": (240, 0), "Key and text present?": (480, 0),
    "Reply to the client": (980, -80), "400 bad request": (740, 120),
    "GET /invoice-runs": (0, 440), "Look up the run": (240, 440), "Reply with the status": (480, 440),
    "GET /review-inbox": (0, 780), "Runs waiting for review": (240, 780), "Render the inbox page": (480, 780),
    "Send the page": (720, 780),
    # form
    "Note: form": (-80, -480, 1720, 800),
    "Invoice form": (0, 0), "PDF attached?": (240, 0), "Read text from the PDF": (480, -120),
    "Log the unreadable PDF": (720, -280), "Explain the PDF problem": (960, -280),
    "Collect the text": (720, 0), "Any text?": (960, 0), "Show the result": (1440, -100),
    "Ask for the text": (1200, 140),
    # errors
    "Note: errors": (-80, -300, 1060, 480),
    "On any pipeline error": (0, 0), "Log the error": (240, 0), "Did a run fail to start?": (480, 0),
    "Remove the run that did not start": (720, -100),
}


def apply_layout(nodes):
    for n in nodes:
        spot = LAYOUT.get(n["name"])
        if not spot:
            continue
        n["position"] = [spot[0], spot[1]]
        if len(spot) == 4:
            n["parameters"]["width"], n["parameters"]["height"] = spot[2], spot[3]
    return nodes


def uid(seed: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "invoice-approval/" + seed))


def node(name, type_, version, pos, params, **extra):
    n = {"id": uid(name), "name": name, "type": type_, "typeVersion": version,
         "position": list(pos), "parameters": params}
    n.update(extra)
    return n


def table(name):
    return {"__rl": True, "value": TABLES[name], "mode": "list", "cachedResultName": name,
            "cachedResultUrl": f"/projects/{PROJECT}/datatables/{TABLES[name]}"}


COLUMN_TYPES = {"amount": "number", "approved_at": "dateTime", "at": "dateTime"}


def columns(values: dict):
    schema = [{"id": k, "displayName": k, "required": False, "defaultMatch": False, "display": True,
               "type": COLUMN_TYPES.get(k, "string"), "readOnly": False, "removed": False}
              for k in values]
    return {"mappingMode": "defineBelow", "value": values, "matchingColumns": [], "schema": schema,
            "attemptToConvertTypes": False, "convertFieldsToString": False}


def where(column, value):
    return {"matchType": "allConditions",
            "filters": {"conditions": [{"keyName": column, "condition": "eq", "keyValue": value}]}}


def cond(left, op_type, operation, right="", single=False):
    c = {"id": uid(left + operation + str(right)), "leftValue": left, "rightValue": right,
         "operator": {"type": op_type, "operation": operation}}
    if single:
        c["operator"]["singleValue"] = True
    return c


def conditions(*items, combinator="and"):
    return {"options": {"caseSensitive": True, "leftValue": "", "typeValidation": "loose", "version": 2},
            "conditions": list(items), "combinator": combinator}


def assign(name, value, type_="string"):
    return {"id": uid(name + str(value)), "name": name, "value": value, "type": type_}


def set_node(name, pos, assignments, keep_other=False):
    params = {"assignments": {"assignments": assignments}, "options": {}}
    if keep_other:
        params["includeOtherFields"] = True
    return node(name, "n8n-nodes-base.set", 3.4, pos, params)


def sticky(name, pos, size, content, color=7):
    return node(name, "n8n-nodes-base.stickyNote", 1, pos,
                {"content": content, "width": size[0], "height": size[1], "color": color})


def link(connections, src, dst, out=0, kind="main"):
    outs = connections.setdefault(src, {}).setdefault(kind, [])
    while len(outs) <= out:
        outs.append([])
    outs[out].append({"node": dst, "type": kind, "index": 0})


def workflow(name, nodes, connections, error_workflow=None):
    settings = {"executionOrder": "v1", "saveManualExecutions": True,
                "saveDataSuccessExecution": "all", "saveDataErrorExecution": "all",
                "timezone": "Europe/Kyiv"}
    if error_workflow:
        settings["errorWorkflow"] = error_workflow
    return {"name": name, "nodes": apply_layout(nodes), "connections": connections, "settings": settings}


# ---------------------------------------------------------------- error log
def build_errors():
    failed = "$('On any pipeline error').first().json"
    nodes = [
        sticky("Note: errors", (-60, -200), (900, 420),
               "## Error log\nEvery invoice workflow reports unexpected failures here. The error is saved to "
               "`pipeline_errors`. If the shared register step failed, its run never started processing, so the "
               "run row (`run-` + execution id) is removed and a retry with the same key starts clean.", 3),
        node("On any pipeline error", "n8n-nodes-base.errorTrigger", 1, (0, 0), {}),
        node("Log the error", "n8n-nodes-base.dataTable", 1.1, (260, 0), {
            "resource": "row", "operation": "insert", "dataTableId": table("pipeline_errors"),
            "columns": columns({
                "at": "={{ $now.toISO() }}",
                "workflow": "={{ $json.workflow.name }}",
                "node": "={{ $json.execution.lastNodeExecuted }}",
                "message": "={{ $json.execution.error.message }}",
                "execution_url": "={{ $json.execution.url }}",
            })}),
        node("Did a run fail to start?", "n8n-nodes-base.if", 2.2, (500, 0), {
            "conditions": conditions(cond(f"={{{{ {failed}.workflow.name }}}}", "string", "equals",
                                          NAMES["register"])),
            "options": {}}),
        node("Remove the run that did not start", "n8n-nodes-base.dataTable", 1.1, (740, -80), {
            "resource": "row", "operation": "deleteRows", "dataTableId": table("invoice_runs"),
            **where("run_id", f"={{{{ 'run-' + {failed}.execution.id }}}}"), "options": {}},
            alwaysOutputData=True),
    ]
    c = {}
    link(c, "On any pipeline error", "Log the error")
    link(c, "Log the error", "Did a run fail to start?")
    link(c, "Did a run fail to start?", "Remove the run that did not start", 0)
    return workflow(NAMES["errors"], nodes, c)


# ---------------------------------------------------------------- processing
VERIFY_JS = r"""// Why Code: amounts appear as "18 450,00", "1,250.50" or "18450" and currencies as "грн", "₴" or "UAH",
// so every value is normalised before it is compared with the original text.
const run = $('When intake starts a run').first().json;
const text = String(run.source_text ?? '');
const upperText = text.toUpperCase();
const found = $input.first().json.output ?? {};

const squash = (v) => String(v ?? '').toUpperCase().replace(/[\s '"«»„“”]/g, '');
const parseAmount = (raw) => {
  const s = String(raw).replace(/[\s ']/g, '');
  const m = s.match(/^(.*?)(?:[.,](\d{1,2}))?$/);
  return Number(m[1].replace(/[.,]/g, '') + (m[2] ? '.' + m[2] : ''));
};
const CURRENCIES = {
  UAH: ['UAH', 'ГРН', '₴', 'ГРИВ'],
  USD: ['USD', '$', 'ДОЛ', 'DOLLAR'],
  EUR: ['EUR', '€', 'ЄВРО', 'EURO'],
};

const problems = [];
const checks = {};

const documentNumber = found.document_number ? String(found.document_number).trim() : null;
checks.document_number = !!documentNumber && squash(documentNumber).length >= 3
  && squash(text).includes(squash(documentNumber));
if (!checks.document_number) problems.push(documentNumber ? `number ${documentNumber} is not in the text` : 'no document number');

const amount = found.amount === undefined || found.amount === null || found.amount === ''
  ? null : (typeof found.amount === 'number' ? found.amount : parseAmount(found.amount));
const amountsInText = (text.match(/\d+(?:[\s .,']\d{3})*(?:[.,]\d{1,2})?/g) ?? []).map(parseAmount);
checks.amount = Number.isFinite(amount) && amountsInText.some((a) => Math.abs(a - amount) < 0.005);
if (!checks.amount) problems.push(amount === null ? 'no amount' : `amount ${amount} is not in the text`);

const rawCurrency = squash(found.currency);
const currency = Object.keys(CURRENCIES).find((code) => code === rawCurrency
  || CURRENCIES[code].some((word) => rawCurrency.startsWith(word))) ?? null;
checks.currency = !!currency && CURRENCIES[currency].some((word) => upperText.includes(word));
if (!checks.currency) problems.push(found.currency ? `currency ${found.currency} is not in the text` : 'no currency');

const vendor = found.vendor ? String(found.vendor).trim() : null;
const vendorCore = squash(vendor).replace(/^(ТОВ|ФОП|ПП|ПАТ|АТ|LLC|LTD|INC)/, '');
checks.vendor = vendor ? squash(text).includes(vendorCore) : null;

const dueDate = found.due_date ? String(found.due_date).trim() : null;
checks.due_date = dueDate ? text.includes(dueDate) : null;

return [{
  json: {
    run_id: run.run_id,
    document_number: documentNumber,
    vendor,
    amount,
    currency,
    due_date: dueDate,
    checks,
    verified: checks.document_number && checks.amount && checks.currency,
    problems,
  },
}];
"""

EXTRACT_PROMPT = (
    "You read invoices and payment requests written in Ukrainian or English.\n"
    "Copy each value exactly as it is written in the text. Never calculate, translate or guess a value.\n"
    "If a value is not written in the text, use null for it. Never invent a value."
)

# Every field is required but may be null. With optional fields a correct "not in the text" answer (null)
# fails the output parser, and n8n's retry prompt no longer contains the invoice, so the model makes values up.
EXTRACT_FIELDS = [
    ("document_number", "string", "Invoice or request number exactly as written"),
    ("vendor", "string", "Company or person that issued the invoice"),
    ("amount", "number", "Total amount to pay as written in the text"),
    ("currency", "string", "Currency as ISO 4217 code: UAH, USD or EUR"),
    ("due_date", "string", "Payment due date exactly as written"),
]
EXTRACT_SCHEMA = json.dumps({
    "type": "object",
    "properties": {name: {"type": [kind, "null"], "description": text} for name, kind, text in EXTRACT_FIELDS},
    "required": [name for name, _, _ in EXTRACT_FIELDS],
    "additionalProperties": False,
}, indent=2)

REVIEW_HTML = (
    "=<table style=\"width:100%;border-collapse:collapse;font-size:15px\">"
    "<tr><td>Document</td><td><b>{{ $json.document_number }}</b></td></tr>"
    "<tr><td>Vendor</td><td>{{ $json.vendor ?? '-' }} {{ $json.checks.vendor === false ? '(not found in text)' : '' }}</td></tr>"
    "<tr><td>Amount</td><td><b>{{ Number($json.amount).toLocaleString('uk-UA', { minimumFractionDigits: 2 }) }} {{ $json.currency }}</b></td></tr>"
    "<tr><td>Due date</td><td>{{ $json.due_date ?? '-' }}</td></tr>"
    "<tr><td>Checks</td><td>number, amount and currency were found in the original text</td></tr>"
    "</table>"
    "<p style=\"margin-top:16px;font-size:13px;color:#555\">Original text:<br>"
    "{{ $('When intake starts a run').first().json.source_text.slice(0, 600).replace(/</g, '&lt;') }}</p>"
)


def run_update(name, pos, values):
    return node(name, "n8n-nodes-base.dataTable", 1.1, pos, {
        "resource": "row", "operation": "update", "dataTableId": table("invoice_runs"),
        **where("run_id", "={{ $('When intake starts a run').first().json.run_id }}"),
        "columns": columns(values)})


def build_process():
    fields = {
        "document_number": "={{ $json.document_number }}",
        "vendor": "={{ $json.vendor }}",
        "amount": "={{ $json.amount }}",
        "currency": "={{ $json.currency }}",
        "due_date": "={{ $json.due_date }}",
        "checks": "={{ JSON.stringify($json.checks) }}",
    }
    decided = "$('Reviewer decision').first().json"
    nodes = [
        sticky("Note: extract", (-60, -260), (980, 620),
               "## 1. Extract and verify\nA local Gemma 4 12B (llama.cpp, OpenAI-compatible API) reads the text. "
               "The check step then looks for the number, amount and currency in the original text, "
               "so a value the model made up never reaches a reviewer.", 7),
        sticky("Note: approve", (960, -260), (1000, 620),
               "## 2. Human approval\nThe run pauses on a form protected by the reviewer login. "
               "Only an approved run is written to `invoice_cases`, and the upsert by run_id keeps it to one row.", 4),
        node("When intake starts a run", "n8n-nodes-base.executeWorkflowTrigger", 1.1, (0, 0),
             {"inputSource": "passthrough"}),
        run_update("Mark as extracting", (220, 0), {"status": "extracting"}),
        node("Extract invoice fields", "@n8n/n8n-nodes-langchain.informationExtractor", 1.2, (440, 0), {
            "text": "={{ $('When intake starts a run').first().json.source_text }}",
            "schemaType": "manual",
            "inputSchema": EXTRACT_SCHEMA,
            "options": {"systemPromptTemplate": EXTRACT_PROMPT}},
            retryOnFail=True, maxTries=2, waitBetweenTries=3000, onError="continueErrorOutput"),
        node("Gemma 4 12B (local)", "@n8n/n8n-nodes-langchain.lmChatOpenAi", 1.3, (440, 220), {
            "model": {"__rl": True, "value": MODEL, "mode": "id"},
            "responsesApiEnabled": False,
            "options": {"temperature": 0, "timeout": 120000, "maxRetries": 1,
                        "extraBody": "{\n  \"chat_template_kwargs\": {\"enable_thinking\": false}\n}"}},
            credentials=CREDS["llm"]),
        node("Check against the source", "n8n-nodes-base.code", 2, (720, -100), {"jsCode": VERIFY_JS},
             notes="Why Code: number and currency formats need normalising before the comparison."),
        run_update("Mark extraction failed", (720, 140), {
            "status": "failed",
            "error": "={{ String($json.error?.message ?? $json.error ?? 'extraction failed') }}"}),
        node("All key fields found?", "n8n-nodes-base.if", 2.2, (1000, -100), {
            "conditions": conditions(cond("={{ $json.verified }}", "boolean", "true", single=True)),
            "options": {}}),
        run_update("Save fields, wait for reviewer", (1220, -180), {
            "status": "waiting_approval", **fields, "review_url": "={{ $execution.resumeFormUrl }}"}),
        run_update("Mark needs correction", (1220, 60), {
            "status": "needs_correction", **fields,
            "error": "={{ $('Check against the source').first().json.problems.join('; ') }}"}),
        node("Reviewer decision", "n8n-nodes-base.wait", 1.1, (1440, -180), {
            "resume": "form", "incomingAuthentication": "basicAuth",
            "formTitle": "=Approve invoice {{ $('Check against the source').first().json.document_number }}?",
            "formDescription": "=Run {{ $('Check against the source').first().json.run_id }}",
            "formFields": {"values": [
                {"fieldLabel": "Summary", "fieldType": "html",
                 "html": REVIEW_HTML.replace("$json.", "$('Check against the source').first().json.")},
                {"fieldLabel": "Decision", "fieldType": "radio", "requiredField": True,
                 "fieldOptions": {"values": [{"option": "Approve"}, {"option": "Reject"}]}},
                {"fieldLabel": "Comment", "fieldType": "textarea",
                 "placeholder": "Optional note for the accountant"},
            ]},
            "limitWaitTime": True, "resumeAmount": 7, "resumeUnit": "days",
            "options": {"appendAttribution": False, "respondWithOptions": {"values": {
                "respondWith": "text", "formSubmittedText": "Decision saved. The run status is updated."}}}},
            credentials=CREDS["reviewer"], webhookId=uid("reviewer-decision")),
        node("Approved?", "n8n-nodes-base.if", 2.2, (1660, -180), {
            "conditions": conditions(cond("={{ $json.Decision }}", "string", "equals", "Approve")),
            "options": {}}),
        node("Record the approved case", "n8n-nodes-base.dataTable", 1.1, (1880, -280), {
            "resource": "row", "operation": "upsert", "dataTableId": table("invoice_cases"),
            **where("run_id", "={{ $('Check against the source').first().json.run_id }}"),
            "columns": columns({
                "run_id": "={{ $('Check against the source').first().json.run_id }}",
                "document_number": "={{ $('Check against the source').first().json.document_number }}",
                "vendor": "={{ $('Check against the source').first().json.vendor }}",
                "amount": "={{ $('Check against the source').first().json.amount }}",
                "currency": "={{ $('Check against the source').first().json.currency }}",
                "due_date": "={{ $('Check against the source').first().json.due_date }}",
                "approved_at": "={{ $now.toISO() }}",
                "reviewer_comment": f"={{{{ {decided}.Comment ?? '' }}}}",
            })}),
        run_update("Mark approved", (2100, -280), {
            "status": "approved", "reviewer_comment": f"={{{{ {decided}.Comment ?? '' }}}}"}),
        run_update("Mark rejected", (1880, -60), {
            "status": "rejected", "reviewer_comment": f"={{{{ {decided}.Comment ?? '' }}}}"}),
    ]
    c = {}
    link(c, "When intake starts a run", "Mark as extracting")
    link(c, "Mark as extracting", "Extract invoice fields")
    link(c, "Gemma 4 12B (local)", "Extract invoice fields", kind="ai_languageModel")
    link(c, "Extract invoice fields", "Check against the source", 0)
    link(c, "Extract invoice fields", "Mark extraction failed", 1)
    link(c, "Check against the source", "All key fields found?")
    link(c, "All key fields found?", "Save fields, wait for reviewer", 0)
    link(c, "All key fields found?", "Mark needs correction", 1)
    link(c, "Save fields, wait for reviewer", "Reviewer decision")
    link(c, "Reviewer decision", "Approved?")
    link(c, "Approved?", "Record the approved case", 0)
    link(c, "Approved?", "Mark rejected", 1)
    link(c, "Record the approved case", "Mark approved")
    return nodes, c


# ---------------------------------------------------------------- reviewer inbox + status
INBOX_JS = r"""// Why Code: loops over the waiting runs and HTML-escapes text that came from users and the model.
const esc = (v) => String(v ?? '').replace(/[&<>"]/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const runs = $input.all().map((i) => i.json).filter((r) => r.run_id);
const rows = runs.map((r) => `<tr><td>${esc(r.run_id)}</td><td>${esc(r.document_number)}</td><td>${esc(r.vendor)}</td>`
  + `<td style="text-align:right">${esc(Number(r.amount).toLocaleString('uk-UA', { minimumFractionDigits: 2 }))} ${esc(r.currency)}</td><td>${esc(r.due_date)}</td>`
  + `<td><a href="${esc(r.review_url)}">Review</a></td></tr>`).join('');
const html = `<!doctype html><html><head><meta charset="utf-8"><title>Invoices waiting for review</title>
<style>body{font-family:system-ui,sans-serif;margin:40px;color:#222}table{border-collapse:collapse;width:100%}
td,th{border-bottom:1px solid #ddd;padding:10px;text-align:left}th{background:#f4f4f6}a{color:#ff6d5a;font-weight:600}</style></head>
<body><h1>Invoices waiting for review</h1><p>${runs.length} waiting</p>
<table><tr><th>Run</th><th>Number</th><th>Vendor</th><th>Amount</th><th>Due</th><th></th></tr>
${rows || '<tr><td colspan="6">Nothing to review</td></tr>'}</table></body></html>`;
return [{ json: { html } }];
"""

STATUS_BODY = (
    "={{ $json.run_id ? { run_id: $json.run_id, status: $json.status, document_number: $json.document_number, "
    "vendor: $json.vendor, amount: $json.amount, currency: $json.currency, due_date: $json.due_date, "
    "checks: $json.checks ? JSON.parse($json.checks) : null, error: $json.error } : { error: 'run not found' } }}"
)


def call_workflow(name, pos, target_id, target_key, inputs, wait=True, **extra):
    schema = [{"id": k, "displayName": k, "required": False, "defaultMatch": False, "display": True,
               "canBeUsedToMatch": True, "type": "string", "removed": False} for k in inputs]
    return node(name, "n8n-nodes-base.executeWorkflow", 1.2, pos, {
        "workflowId": {"__rl": True, "value": target_id, "mode": "list", "cachedResultName": NAMES[target_key]},
        "workflowInputs": {"mappingMode": "defineBelow", "value": inputs, "matchingColumns": [],
                           "schema": schema, "attemptToConvertTypes": False, "convertFieldsToString": True},
        "options": {"waitForSubWorkflow": wait}}, **extra)


# ---------------------------------------------------------------- shared: register a run
def build_register(process_id):
    resolved = "$('Resolve the idempotency key').first().json"
    saved = "$('Save the new run').first().json"
    first = "$('First run with this key').first().json"
    nodes = [
        sticky("Note: register", (-60, -260), (1840, 660),
               "## Shared step: register a run\nThe API and the form both call this sub-workflow. "
               "The text is hashed with SHA-256: a repeated key with the same text returns the existing run, "
               "and the same key with different text is a conflict.\n\n"
               "Data tables have no unique key, so two requests with the same new key can both get past the lookup. "
               "Each one saves its row and reads the rows for that key again: the row with the lowest id wins. "
               "The losing request removes its own row and answers with the winner, so only one run is processed.\n\n"
               "If processing cannot start, this workflow fails and the error log workflow removes the run row, "
               "so a retry with the same key starts clean.", 5),
        node("When a channel registers a run", "n8n-nodes-base.executeWorkflowTrigger", 1.1, (0, 0), {
            "inputSource": "workflowInputs",
            "workflowInputs": {"values": [{"name": "channel", "type": "string"},
                                          {"name": "idempotency_key", "type": "string"},
                                          {"name": "text", "type": "string"}]}}),
        node("SHA-256 of the text", "n8n-nodes-base.crypto", 2, (220, 0), {
            "action": "hash", "type": "SHA256", "value": "={{ $json.text }}",
            "dataPropertyName": "fingerprint"}),
        set_node("Resolve the idempotency key", (440, 0), [
            assign("idempotency_key", "={{ $json.idempotency_key || 'form-' + $json.fingerprint.slice(0, 32) }}"),
        ], keep_other=True),
        node("Find a run with this key", "n8n-nodes-base.dataTable", 1.1, (660, 0), {
            "resource": "row", "operation": "get", "dataTableId": table("invoice_runs"),
            **where("idempotency_key", "={{ $json.idempotency_key }}"), "limit": 1,
            "orderBy": True, "orderByColumn": "id", "orderByDirection": "ASC"},
            alwaysOutputData=True),
        node("New, repeat or conflict?", "n8n-nodes-base.switch", 3.2, (880, 0), {
            "rules": {"values": [
                {"conditions": conditions(cond("={{ !$json.run_id }}", "boolean", "true", single=True)),
                 "renameOutput": True, "outputKey": "new"},
                {"conditions": conditions(cond(f"={{{{ $json.fingerprint === {resolved}.fingerprint }}}}",
                                               "boolean", "true", single=True)),
                 "renameOutput": True, "outputKey": "repeat"},
                {"conditions": conditions(cond(f"={{{{ $json.fingerprint !== {resolved}.fingerprint }}}}",
                                               "boolean", "true", single=True)),
                 "renameOutput": True, "outputKey": "conflict"},
            ]}, "options": {}}),
        node("Save the new run", "n8n-nodes-base.dataTable", 1.1, (1120, -160), {
            "resource": "row", "operation": "insert", "dataTableId": table("invoice_runs"),
            "columns": columns({
                "run_id": "={{ 'run-' + $execution.id }}",
                "status": "received",
                "channel": f"={{{{ {resolved}.channel }}}}",
                "idempotency_key": f"={{{{ {resolved}.idempotency_key }}}}",
                "fingerprint": f"={{{{ {resolved}.fingerprint }}}}",
                "source_text": f"={{{{ {resolved}.text }}}}",
            })}),
        node("First run with this key", "n8n-nodes-base.dataTable", 1.1, (1340, -160), {
            "resource": "row", "operation": "get", "dataTableId": table("invoice_runs"),
            **where("idempotency_key", f"={{{{ {resolved}.idempotency_key }}}}"), "limit": 1,
            "orderBy": True, "orderByColumn": "id", "orderByDirection": "ASC"}),
        node("Did this request win?", "n8n-nodes-base.if", 2.2, (1560, -160), {
            "conditions": conditions(cond(f"={{{{ $json.run_id === {saved}.run_id }}}}", "boolean", "true",
                                          single=True)),
            "options": {}}),
        call_workflow("Start processing", (1780, -260), process_id, "process", {}, wait=False),
        set_node("Outcome: new", (2000, -260), [
            assign("outcome", "new"),
            assign("run_id", f"={{{{ {saved}.run_id }}}}"),
            assign("status", "received"),
        ]),
        node("Remove the duplicate row", "n8n-nodes-base.dataTable", 1.1, (1780, -60), {
            "resource": "row", "operation": "deleteRows", "dataTableId": table("invoice_runs"),
            **where("run_id", f"={{{{ {saved}.run_id }}}}"), "options": {}}),
        set_node("Answer with the first run", (2000, -60), [
            assign("run_id", f"={{{{ {first}.run_id }}}}"),
            assign("status", f"={{{{ {first}.status }}}}"),
            assign("fingerprint", f"={{{{ {first}.fingerprint }}}}"),
        ]),
        set_node("Outcome: repeat", (1120, 40), [
            assign("outcome", "repeat"), assign("run_id", "={{ $json.run_id }}"),
            assign("status", "={{ $json.status }}"),
        ]),
        set_node("Outcome: conflict", (1120, 220), [
            assign("outcome", "conflict"), assign("run_id", "={{ $json.run_id }}"),
            assign("status", "={{ $json.status }}"),
        ]),
    ]
    c = {}
    link(c, "When a channel registers a run", "SHA-256 of the text")
    link(c, "SHA-256 of the text", "Resolve the idempotency key")
    link(c, "Resolve the idempotency key", "Find a run with this key")
    link(c, "Find a run with this key", "New, repeat or conflict?")
    link(c, "New, repeat or conflict?", "Save the new run", 0)
    link(c, "New, repeat or conflict?", "Outcome: repeat", 1)
    link(c, "New, repeat or conflict?", "Outcome: conflict", 2)
    link(c, "Save the new run", "First run with this key")
    link(c, "First run with this key", "Did this request win?")
    link(c, "Did this request win?", "Start processing", 0)
    link(c, "Did this request win?", "Remove the duplicate row", 1)
    link(c, "Start processing", "Outcome: new")
    link(c, "Remove the duplicate row", "Answer with the first run")
    link(c, "Answer with the first run", "New, repeat or conflict?")
    return nodes, c


# ---------------------------------------------------------------- HTTP API: intake, status, reviewer inbox
HTTP_BODY = (
    "={{ $json.outcome === 'conflict' ? { error: 'Idempotency-Key was already used for a different request', "
    "run_id: $json.run_id } : { run_id: $json.run_id, status: $json.status, duplicate: $json.outcome === 'repeat', "
    "status_url: '/webhook/invoice-runs?run_id=' + $json.run_id } }}"
)


def build_api(register_id):
    nodes = [
        sticky("Note: intake", (-60, -240), (1360, 480),
               "## POST /webhook/invoice-intake\nJSON `{\"text\": ...}` with an `Idempotency-Key` header and the "
               "intake key. 202 for a new run, 200 for a repeat of the same request, 409 when the key was used "
               "for different text, 400 without a key or text.", 7),
        sticky("Note: status", (-60, 260), (1360, 300),
               "## GET /webhook/invoice-runs?run_id=...\nRun status and extracted fields for the API client "
               "that submitted it (intake key).", 7),
        sticky("Note: inbox", (-60, 580), (1360, 300),
               "## GET /webhook/review-inbox\nReviewer page behind basic auth: runs waiting for approval, "
               "each with a link to its approval form.", 4),
        node("POST /invoice-intake", "n8n-nodes-base.webhook", 2.1, (0, 0), {
            "httpMethod": "POST", "path": "invoice-intake", "authentication": "headerAuth",
            "responseMode": "responseNode", "options": {}},
            credentials=CREDS["intake"], webhookId=uid("invoice-intake")),
        set_node("Read the request", (220, 0), [
            assign("idempotency_key", "={{ $json.headers['idempotency-key'] ?? '' }}"),
            assign("text", "={{ String($json.body?.text ?? '').trim() }}"),
        ]),
        node("Key and text present?", "n8n-nodes-base.if", 2.2, (440, 0), {
            "conditions": conditions(
                cond("={{ $json.idempotency_key }}", "string", "notEmpty", single=True),
                cond("={{ $json.text }}", "string", "notEmpty", single=True)),
            "options": {}}),
        call_workflow("Register the run", (740, -80), register_id, "register", {
            "channel": "api", "idempotency_key": "={{ $json.idempotency_key }}", "text": "={{ $json.text }}"}),
        node("Reply to the client", "n8n-nodes-base.respondToWebhook", 1.4, (900, -100), {
            "respondWith": "json", "responseBody": HTTP_BODY,
            "options": {"responseCode": "={{ ({ new: 202, repeat: 200, conflict: 409 })[$json.outcome] }}"}}),
        node("400 bad request", "n8n-nodes-base.respondToWebhook", 1.4, (680, 100), {
            "respondWith": "json",
            "responseBody": "{\n  \"error\": \"Send JSON {\\\"text\\\": ...} with an Idempotency-Key header\"\n}",
            "options": {"responseCode": 400}}),
        node("GET /invoice-runs", "n8n-nodes-base.webhook", 2.1, (0, 380), {
            "path": "invoice-runs", "authentication": "headerAuth", "responseMode": "responseNode",
            "options": {}}, credentials=CREDS["intake"], webhookId=uid("invoice-runs-status")),
        node("Look up the run", "n8n-nodes-base.dataTable", 1.1, (220, 380), {
            "resource": "row", "operation": "get", "dataTableId": table("invoice_runs"),
            **where("run_id", "={{ $json.query.run_id }}"), "limit": 1},
            alwaysOutputData=True),
        node("Reply with the status", "n8n-nodes-base.respondToWebhook", 1.4, (440, 380), {
            "respondWith": "json", "responseBody": STATUS_BODY,
            "options": {"responseCode": "={{ $json.run_id ? 200 : 404 }}"}}),
        node("GET /review-inbox", "n8n-nodes-base.webhook", 2.1, (0, 700), {
            "path": "review-inbox", "authentication": "basicAuth", "responseMode": "responseNode",
            "options": {}}, credentials=CREDS["reviewer"], webhookId=uid("review-inbox")),
        node("Runs waiting for review", "n8n-nodes-base.dataTable", 1.1, (220, 700), {
            "resource": "row", "operation": "get", "dataTableId": table("invoice_runs"),
            **where("status", "waiting_approval"), "returnAll": True,
            "orderBy": True, "orderByColumn": "createdAt", "orderByDirection": "DESC"},
            alwaysOutputData=True),
        node("Render the inbox page", "n8n-nodes-base.code", 2, (440, 700), {"jsCode": INBOX_JS},
             notes="Why Code: loops over rows and escapes user and model text for HTML."),
        node("Send the page", "n8n-nodes-base.respondToWebhook", 1.4, (660, 700), {
            "respondWith": "text", "responseBody": "={{ $json.html }}",
            "options": {"responseHeaders": {"entries": [
                {"name": "Content-Type", "value": "text/html; charset=utf-8"}]}}}),
    ]
    c = {}
    link(c, "POST /invoice-intake", "Read the request")
    link(c, "Read the request", "Key and text present?")
    link(c, "Key and text present?", "Register the run", 0)
    link(c, "Key and text present?", "400 bad request", 1)
    link(c, "Register the run", "Reply to the client")
    link(c, "GET /invoice-runs", "Look up the run")
    link(c, "Look up the run", "Reply with the status")
    link(c, "GET /review-inbox", "Runs waiting for review")
    link(c, "Runs waiting for review", "Render the inbox page")
    link(c, "Render the inbox page", "Send the page")
    return nodes, c


# ---------------------------------------------------------------- form
def build_form(register_id):
    nodes = [
        sticky("Note: form", (-60, -260), (1600, 620),
               "## Invoice form\nPeople paste the invoice text or attach a PDF, and n8n reads the PDF text. "
               "The shared step registers the run, then the page shows its id. "
               "Sending the same text twice returns the run that already exists. "
               "A file that is not a readable PDF is logged and the person gets a clear message.", 7),
        node("Invoice form", "n8n-nodes-base.formTrigger", 2.5, (0, 0), {
            "formTitle": "Send an invoice for approval",
            "formDescription": "Paste the invoice text or attach the PDF. "
                               "A reviewer approves it before anything is recorded.",
            "formFields": {"values": [
                {"fieldLabel": "Invoice text", "fieldName": "text", "fieldType": "textarea",
                 "placeholder": "e.g. Invoice INV-2026-0412 from Svitlopark LLC, 18 450,00 UAH, due 15.12.2026"},
                {"fieldLabel": "Or attach a PDF", "fieldName": "pdf", "fieldType": "file",
                 "multipleFiles": False, "acceptFileTypes": ".pdf"},
            ]},
            "options": {"path": "submit-invoice", "buttonLabel": "Send for approval",
                        "appendAttribution": False}},
            webhookId=uid("invoice-form")),
        node("PDF attached?", "n8n-nodes-base.if", 2.2, (220, 0), {
            "conditions": conditions(cond("={{ $binary.pdf !== undefined }}", "boolean", "true", single=True)),
            "options": {}}),
        node("Read text from the PDF", "n8n-nodes-base.extractFromFile", 1.1, (440, -120), {
            "operation": "pdf", "binaryPropertyName": "pdf", "options": {"joinPages": True}},
            onError="continueErrorOutput"),
        node("Log the unreadable PDF", "n8n-nodes-base.dataTable", 1.1, (720, -280), {
            "resource": "row", "operation": "insert", "dataTableId": table("pipeline_errors"),
            "columns": columns({
                "at": "={{ $now.toISO() }}",
                "workflow": "={{ $workflow.name }}",
                "node": "Read text from the PDF",
                "message": "={{ String($json.error?.message ?? $json.error ?? 'unreadable PDF') }}",
                "execution_url": "={{ '/workflow/' + $workflow.id + '/executions/' + $execution.id }}",
            })}),
        node("Explain the PDF problem", "n8n-nodes-base.form", 1, (960, -280), {
            "operation": "completion", "respondWith": "text", "completionTitle": "Could not read the PDF",
            "completionMessage": "The file is not a readable PDF. Paste the invoice text or upload the original PDF.",
            "options": {}}, webhookId=uid("form-bad-pdf")),
        set_node("Collect the text", (660, 0), [
            assign("text", "={{ [$('Invoice form').first().json.text, $json.text !== $('Invoice form').first().json.text "
                           "? $json.text : ''].filter(Boolean).join('\\n').trim() }}"),
        ]),
        node("Any text?", "n8n-nodes-base.if", 2.2, (880, 0), {
            "conditions": conditions(cond("={{ $json.text }}", "string", "notEmpty", single=True)),
            "options": {}}),
        call_workflow("Register the run", (1200, -100), register_id, "register", {
            "channel": "form", "idempotency_key": "", "text": "={{ $json.text }}"}),
        node("Show the result", "n8n-nodes-base.form", 1, (1320, -120), {
            "operation": "completion", "respondWith": "text",
            "completionTitle": "={{ $json.outcome === 'new' ? 'Invoice received' : 'Already sent' }}",
            "completionMessage": "={{ $json.outcome === 'new' ? 'Run ' + $json.run_id + ' is being checked and "
                                 "will go to a reviewer.' : 'This invoice was already sent as ' + $json.run_id + "
                                 "' (status: ' + $json.status + ').' }}",
            "options": {}}, webhookId=uid("form-result")),
        node("Ask for the text", "n8n-nodes-base.form", 1, (1100, 100), {
            "operation": "completion", "respondWith": "text", "completionTitle": "Nothing to send",
            "completionMessage": "Paste the invoice text or attach a PDF that has a text layer.",
            "options": {}}, webhookId=uid("form-empty")),
    ]
    c = {}
    link(c, "Invoice form", "PDF attached?")
    link(c, "PDF attached?", "Read text from the PDF", 0)
    link(c, "PDF attached?", "Collect the text", 1)
    link(c, "Read text from the PDF", "Collect the text", 0)
    link(c, "Read text from the PDF", "Log the unreadable PDF", 1)
    link(c, "Log the unreadable PDF", "Explain the PDF problem")
    link(c, "Collect the text", "Any text?")
    link(c, "Any text?", "Register the run", 0)
    link(c, "Any text?", "Ask for the text", 1)
    link(c, "Register the run", "Show the result")
    return nodes, c


# ---------------------------------------------------------------- deploy
def api(method, path, body=None):
    key = os.environ.get("N8N_API_KEY")
    if not key:
        raise SystemExit("Set N8N_API_KEY to an n8n API key to deploy.")
    req = urllib.request.Request(N8N + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"X-N8N-API-KEY": key, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise SystemExit(f"{method} {path} -> {e.code}: {e.read().decode()[:800]}")


def upsert(wf, existing):
    wid = existing.get(wf["name"])
    if wid:
        api("POST", f"/workflows/{wid}/deactivate")
        api("PUT", f"/workflows/{wid}", wf)
    else:
        wid = api("POST", "/workflows", wf)["id"]
    try:
        api("POST", f"/workflows/{wid}/activate")
    except SystemExit as e:
        print("  not published:", str(e)[:160])
    return wid


def build_all(ids):
    """All five workflows in deploy order. ids maps workflow keys to n8n workflow ids."""
    return {
        "errors": build_errors(),
        "process": workflow(NAMES["process"], *build_process(), error_workflow=ids["errors"]),
        "register": workflow(NAMES["register"], *build_register(ids["process"]), error_workflow=ids["errors"]),
        "api": workflow(NAMES["api"], *build_api(ids["register"]), error_workflow=ids["errors"]),
        "form": workflow(NAMES["form"], *build_form(ids["register"]), error_workflow=ids["errors"]),
    }


def main():
    if "--deploy" not in sys.argv:
        for key, wf in build_all({k: f"<{k}-id>" for k in NAMES}).items():
            print(f"{key}: {wf['name']} ({len(wf['nodes'])} nodes)")
        return
    OUT.mkdir(exist_ok=True)
    existing = {w["name"]: w["id"] for w in api("GET", "/workflows?limit=250")["data"]}
    ids = {k: existing.get(v, f"<{k}-id>") for k, v in NAMES.items()}
    # Deploy one at a time: each workflow needs the id of the one it calls.
    for key in ("errors", "process", "register", "api", "form"):
        wf = build_all(ids)[key]
        ids[key] = upsert(wf, existing)
        text = json.dumps(wf, ensure_ascii=False, indent=2) + "\n"
        # Keep LF line endings on every OS so the exports do not change between machines.
        (OUT / f"{key}.json").write_text(text, encoding="utf-8", newline="\n")
        print(f"{key}: {ids[key]}")


if __name__ == "__main__":
    main()
