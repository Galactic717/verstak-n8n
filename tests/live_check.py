"""Acceptance check against a running n8n with the invoice workflows deployed.

    python tests/live_check.py                write docs/live-check.md
    python tests/live_check.py --chaos        also unpublish the processing workflow for a moment
                                              and check that the failure reaches the error log
    python tests/live_check.py --model-down   run while the model server is stopped: runs must end as failed

Needs N8N_API_KEY (to read data tables and, with --chaos, to unpublish a workflow) and .env.local with
INTAKE_KEY, REVIEWER_USER and REVIEWER_PASSWORD. Optional: N8N_URL, MODEL_URL, N8N_VERSION.
Every run uses fresh invoice numbers, so it can be repeated on the same instance.
"""
import base64
import concurrent.futures
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = os.environ.get("N8N_URL", "http://localhost:5678").rstrip("/")
MODEL_URL = os.environ.get("MODEL_URL", "http://127.0.0.1:9932/v1")
API_KEY = os.environ.get("N8N_API_KEY", "")
ENV = dict(line.split("=", 1) for line in (ROOT / ".env.local").read_text().split())
STAMP = datetime.now().strftime("%m%d%H%M%S")
RESULTS = []


# ------------------------------------------------------------------ HTTP helpers
def http(method, url, body=None, headers=None, timeout=120):
    req = urllib.request.Request(url, method=method, data=body, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def n8n_api(method, path, body=None):
    status, text = http(method, f"{BASE}/api/v1{path}", json.dumps(body).encode() if body else None,
                        {"X-N8N-API-KEY": API_KEY, "Content-Type": "application/json"})
    if status >= 300:
        raise RuntimeError(f"n8n API {method} {path}: {status} {text[:200]}")
    return json.loads(text) if text else {}


def reviewer():
    token = base64.b64encode(f"{ENV['REVIEWER_USER']}:{ENV['REVIEWER_PASSWORD']}".encode()).decode()
    return {"Authorization": "Basic " + token}


def submit(text, key=None, intake_key=True):
    headers = {"Content-Type": "application/json"}
    if intake_key:
        headers["X-Intake-Key"] = ENV["INTAKE_KEY"]
    if key:
        headers["Idempotency-Key"] = key
    status, body = http("POST", f"{BASE}/webhook/invoice-intake", json.dumps({"text": text}).encode(), headers)
    try:
        return status, json.loads(body)
    except ValueError:
        return status, {"raw": body[:200]}


def run_status(run_id):
    status, body = http("GET", f"{BASE}/webhook/invoice-runs?run_id={run_id}", headers={"X-Intake-Key": ENV["INTAKE_KEY"]})
    return status, json.loads(body)


def wait_for(run_id, timeout=120):
    """Poll the status API until the run leaves received/extracting."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        _, body = run_status(run_id)
        if body.get("status") not in ("received", "extracting", None):
            return body
        time.sleep(1)
    return body


def multipart(fields, files=()):
    boundary = "----livecheck" + STAMP
    parts = []
    for name, value in fields.items():
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n{value}\r\n".encode())
    for name, filename, data in files:
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"; filename=\"{filename}\"\r\n"
                     "Content-Type: application/pdf\r\n\r\n".encode() + data + b"\r\n")
    return b"".join(parts) + f"--{boundary}--\r\n".encode(), f"multipart/form-data; boundary={boundary}"


def submit_form(text="", pdf=None):
    files = [("field-1", "invoice.pdf", pdf)] if pdf else []
    body, ctype = multipart({"field-0": text}, files)
    status, answer = http("POST", f"{BASE}/form/submit-invoice", body, {"Content-Type": ctype})
    url = json.loads(answer).get("formWaitingUrl") if status == 200 else None
    for _ in range(60):
        if not url:
            break
        _, page = http("GET", url)
        title = re.search(r"<h1>([^<]*)</h1>", page)
        if title and "form-waiting" not in page[:50]:
            message = re.search(r"<p[^>]*>([^<]*run-\d+[^<]*|[^<]{20,})</p>", page)
            return title.group(1).strip(), (message.group(1).strip() if message else "")
        time.sleep(1)
    return None, answer[:200]


def table_rows(name, **match):
    tables = {t["name"]: t["id"] for t in n8n_api("GET", "/data-tables")["data"]}
    rows, cursor = [], None
    while True:
        page = n8n_api("GET", f"/data-tables/{tables[name]}/rows?limit=100" + (f"&cursor={cursor}" if cursor else ""))
        rows += page["data"]
        cursor = page.get("nextCursor")
        if not cursor:
            break
    return [r for r in rows if all(r.get(k) == v for k, v in match.items())]


def review_link(run_id):
    _, page = http("GET", f"{BASE}/webhook/review-inbox", headers=reviewer())
    for row in re.findall(r"<tr>(.*?)</tr>", page, re.S):
        if f"<td>{run_id}</td>" in row:
            return re.search(r'href="([^"]+)"', row).group(1).replace("&amp;", "&")
    return None


def decide(url, decision, comment):
    body, ctype = multipart({"field-1": json.dumps([decision]), "field-2": comment})
    return http("POST", url, body, {**reviewer(), "Content-Type": ctype})[0]


def simple_pdf(lines):
    """A one-page PDF with Helvetica text, enough for n8n's PDF text extraction."""
    def esc(s):
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = "BT /F1 12 Tf 16 TL 72 760 Td " + " ".join(f"({esc(line)}) '" for line in lines) + " ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
        f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n{obj}\nendobj\n".encode("latin-1")
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += "".join(f"{o:010d} 00000 n \n" for o in offsets).encode()
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


# ------------------------------------------------------------------ check runner
def check(area, name):
    def wrap(fn):
        start = time.time()
        try:
            detail = fn() or ""
            ok = True
        except AssertionError as e:
            ok, detail = False, str(e)
        except Exception as e:  # report and keep going
            ok, detail = False, f"{type(e).__name__}: {e}"
        RESULTS.append((area, name, ok, detail, time.time() - start))
        print(("PASS " if ok else "FAIL ") + f"{area} | {name} | {detail}")
        return fn
    return wrap


UA = f"Рахунок № UA-{STAMP} від ТОВ \"Світлопарк\" за світильники на суму 18 450,00 грн. Оплатити до 15.12.2026."
EN = f"Hi team, invoice #EN-{STAMP} from Northwind Analytics LLC. Total due: $1,250.50, due 17 Dec 2026."
state = {}


def main():
    model_down = "--model-down" in sys.argv

    @check("Security", "Intake without the X-Intake-Key header is refused")
    def _():
        status, _ = submit(UA, key=f"nokey-{STAMP}", intake_key=False)
        assert status in (401, 403), f"got {status}"
        return f"HTTP {status}"

    @check("Security", "Reviewer inbox without login is refused")
    def _():
        status, _ = http("GET", f"{BASE}/webhook/review-inbox")
        assert status == 401, f"got {status}"
        return "HTTP 401"

    @check("Intake", "Request without Idempotency-Key gets 400")
    def _():
        status, body = submit(UA)
        assert status == 400, f"got {status} {body}"
        return "HTTP 400"

    @check("Intake", "Request with empty text gets 400")
    def _():
        status, _ = submit("   ", key=f"empty-{STAMP}")
        assert status == 400, f"got {status}"
        return "HTTP 400"

    @check("Intake", "New invoice is accepted with 202 and a status URL")
    def _():
        status, body = submit(UA, key=f"ua-{STAMP}")
        assert status == 202 and body.get("run_id") and "status_url" in body, f"got {status} {body}"
        state["ua"] = body["run_id"]
        return f"HTTP 202, {body['run_id']}"

    @check("Intake", "Same key and same text returns the same run (200)")
    def _():
        status, body = submit(UA, key=f"ua-{STAMP}")
        assert status == 200 and body.get("run_id") == state["ua"] and body.get("duplicate") is True, f"{status} {body}"
        return f"HTTP 200, {body['run_id']}, duplicate"

    @check("Intake", "Same key with different text gets 409")
    def _():
        status, body = submit(UA + " Змінено.", key=f"ua-{STAMP}")
        assert status == 409, f"got {status} {body}"
        return "HTTP 409"

    @check("Intake", "8 parallel requests with one new key create one run")
    def _():
        key, text = f"race-{STAMP}", f"Invoice RACE-{STAMP} from Test LLC, total 100,00 UAH"
        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            answers = list(pool.map(lambda _: submit(text, key=key), range(8)))
        codes = sorted(a[0] for a in answers)
        ids = {a[1].get("run_id") for a in answers}
        rows = table_rows("invoice_runs", idempotency_key=key)
        assert codes == [200] * 7 + [202] and len(ids) == 1 and len(rows) == 1, f"codes {codes}, ids {ids}, rows {len(rows)}"
        state["race"] = ids.pop()
        return f"one 202 and seven 200, all {state['race']}, 1 row"

    @check("Status", "Unknown run id gets 404")
    def _():
        status, _ = run_status("run-does-not-exist")
        assert status == 404, f"got {status}"
        return "HTTP 404"

    if model_down:
        @check("Failure", "With the model server down the run ends as failed")
        def _():
            body = wait_for(state["ua"])
            assert body.get("status") == "failed" and body.get("error"), body
            return f"failed: {body['error']}"
        return

    @check("Extraction", "Ukrainian invoice: fields extracted and all checks pass")
    def _():
        body = wait_for(state["ua"])
        assert body.get("status") == "waiting_approval", body
        assert body["document_number"] == f"UA-{STAMP}" and body["amount"] == 18450 and body["currency"] == "UAH", body
        assert all(body["checks"].values()), body["checks"]
        return f"UA-{STAMP}, 18450 UAH, due {body['due_date']}"

    @check("Extraction", "English invoice with $1,250.50 is read as 1250.5 USD")
    def _():
        status, answer = submit(EN, key=f"en-{STAMP}")
        body = wait_for(answer["run_id"])
        assert body.get("status") == "waiting_approval" and body["amount"] == 1250.5 and body["currency"] == "USD", body
        state["en"] = answer["run_id"]
        return f"EN-{STAMP}, 1250.5 USD"

    @check("Source check", "Amount written only in words never reaches a reviewer")
    def _():
        text = f"Рахунок № PR-{STAMP} від ТОВ \"Будмаркет\" на вісімнадцять тисяч гривень, оплатити до 20.12.2026."
        _, answer = submit(text, key=f"words-{STAMP}")
        body = wait_for(answer["run_id"])
        assert body.get("status") == "needs_correction", body
        return f"needs_correction: {body.get('error')}"

    @check("Source check", "Invoice without an amount is sent back, not guessed")
    def _():
        text = f"Привіт! Рахунок NA-{STAMP} від ФОП Коваленко за консультації, сума як у договорі."
        _, answer = submit(text, key=f"noamount-{STAMP}")
        body = wait_for(answer["run_id"])
        assert body.get("status") == "needs_correction" and "no amount" in (body.get("error") or ""), body
        return f"needs_correction: {body.get('error')}"

    @check("Form", "Pasted text creates a run and shows its id")
    def _():
        text = f"Invoice FT-{STAMP} from Form Test LLC, amount 2 400,00 UAH, due 30.12.2026."
        title, message = submit_form(text)
        assert title == "Invoice received" and "run-" in message, f"{title} {message}"
        state["form_text"] = text
        state["form_run"] = re.search(r"run-\d+", message).group(0)
        return f"{title}: {state['form_run']}"

    @check("Form", "Sending the same text again shows the existing run")
    def _():
        title, message = submit_form(state["form_text"])
        assert title == "Already sent" and state["form_run"] in message, f"{title} {message}"
        return f"{title}: {state['form_run']}"

    @check("Form", "PDF upload is read and the fields are extracted")
    def _():
        pdf = simple_pdf([f"INVOICE PDF-{STAMP}", "Vendor: Paperline LLC", "Total due: 3,150.00 USD",
                          "Due date: 05.01.2027"])
        title, message = submit_form(pdf=pdf)
        assert title == "Invoice received", f"{title} {message}"
        run_id = re.search(r"run-\d+", message).group(0)
        body = wait_for(run_id)
        assert body.get("status") == "waiting_approval" and body["amount"] == 3150 and body["currency"] == "USD", body
        state["pdf_run"] = run_id
        return f"{run_id}: PDF-{STAMP}, 3150 USD"

    @check("Form", "A file that is not a PDF gets a clear message and is logged")
    def _():
        before = len(table_rows("pipeline_errors"))
        title, message = submit_form(pdf=os.urandom(2048))
        time.sleep(1)
        after = len(table_rows("pipeline_errors"))
        assert title == "Could not read the PDF" and after == before + 1, f"{title}, error rows {before}->{after}"
        return f"'{title}', 1 row in pipeline_errors"

    @check("Form", "Empty form asks for the text")
    def _():
        title, _ = submit_form("")
        assert title == "Nothing to send", title
        return title

    @check("Review", "Reviewer inbox lists the waiting runs with links")
    def _():
        missing = [r for r in (state["ua"], state["en"], state["pdf_run"]) if not review_link(r)]
        assert not missing, f"missing {missing}"
        return "3 new runs listed"

    @check("Review", "Approval form refuses requests without the reviewer login")
    def _():
        status, _ = http("GET", review_link(state["ua"]))
        assert status == 401, f"got {status}"
        return "HTTP 401"

    @check("Review", "Approve writes exactly one case with the comment")
    def _():
        state["ua_link"] = review_link(state["ua"])
        decide(state["ua_link"], "Approve", "Live check approval")
        time.sleep(2)
        body = run_status(state["ua"])[1]
        cases = table_rows("invoice_cases", run_id=state["ua"])
        assert body["status"] == "approved" and len(cases) == 1 and cases[0]["reviewer_comment"] == "Live check approval", \
            f"{body['status']}, cases {len(cases)}"
        return f"{state['ua']} approved, 1 case, {cases[0]['amount']} {cases[0]['currency']}"

    @check("Review", "A second submit of the same approval adds nothing")
    def _():
        status = decide(state["ua_link"], "Approve", "again")
        time.sleep(1)
        cases = table_rows("invoice_cases", run_id=state["ua"])
        in_inbox = review_link(state["ua"]) is not None
        assert len(cases) == 1 and not in_inbox, f"cases {len(cases)}, still in inbox: {in_inbox}"
        return f"HTTP {status}, still 1 case, run is no longer in the inbox"

    @check("Review", "Reject records the decision and writes no case")
    def _():
        decide(review_link(state["en"]), "Reject", "Live check rejection")
        time.sleep(2)
        body = run_status(state["en"])[1]
        cases = table_rows("invoice_cases", run_id=state["en"])
        assert body["status"] == "rejected" and not cases, f"{body['status']}, cases {len(cases)}"
        return f"{state['en']} rejected, 0 cases"

    if "--chaos" in sys.argv:
        @check("Failure", "Processing cannot start: error logged, no half-made run left")
        def _():
            workflows = {w["name"]: w["id"] for w in n8n_api("GET", "/workflows?limit=250")["data"]}
            process_id = workflows["Invoice processing · extract, verify, approve"]
            before = len(table_rows("pipeline_errors"))
            n8n_api("POST", f"/workflows/{process_id}/deactivate")
            try:
                first, _ = submit(f"Invoice CH-{STAMP} total 10,00 UAH", key=f"chaos-{STAMP}")
            finally:
                time.sleep(1)
                n8n_api("POST", f"/workflows/{process_id}/activate")
            leftover = []
            for _ in range(10):
                time.sleep(1)
                leftover = table_rows("invoice_runs", idempotency_key=f"chaos-{STAMP}")
                if not leftover:
                    break
            after = len(table_rows("pipeline_errors"))
            assert first >= 500 and after > before and not leftover, \
                f"HTTP {first}, error rows {before}->{after}, leftover runs {len(leftover)}"
            status, retry = submit(f"Invoice CH-{STAMP} total 10,00 UAH", key=f"chaos-{STAMP}")
            assert status == 202, f"retry got {status} {retry}"
            return f"HTTP {first} first, {after - before} error row(s), run row removed, retry accepted with 202"


def report():
    try:
        models = json.loads(http("GET", f"{MODEL_URL}/models", timeout=5)[1])["data"]
        model = ", ".join(m["id"] for m in models)
    except Exception:
        model = "not reachable"
    passed = sum(1 for r in RESULTS if r[2])
    lines = [
        "# Live check" + (", model server stopped" if "--model-down" in sys.argv else ""),
        "",
        f"Run on {datetime.now(timezone.utc).astimezone().strftime('%d %B %Y, %H:%M UTC%z')} against "
        f"n8n {os.environ.get('N8N_VERSION', '(version not set)')} at `{BASE}`, model `{model}`.",
        f"Generated by [`tests/live_check.py`](../tests/live_check.py) {' '.join(sys.argv[1:])}".rstrip() + ".",
        "",
        f"**{passed} of {len(RESULTS)} checks passed.**",
        "",
        "| # | Area | Check | Result | Details | Time |",
        "| ---: | --- | --- | :---: | --- | ---: |",
    ]
    for i, (area, name, ok, detail, seconds) in enumerate(RESULTS, 1):
        detail = detail.replace("|", "\\|")
        lines.append(f"| {i} | {area} | {name} | {'pass' if ok else '**fail**'} | {detail} | {seconds:.1f} s |")
    out = ROOT / "docs" / ("live-check-model-down.md" if "--model-down" in sys.argv else "live-check.md")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(f"\n{passed}/{len(RESULTS)} passed, report: {out.relative_to(ROOT)}")
    return passed == len(RESULTS)


if __name__ == "__main__":
    if not API_KEY:
        sys.exit("Set N8N_API_KEY first.")
    main()
    sys.exit(0 if report() else 1)
