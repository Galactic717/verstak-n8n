"""Send demo requests to the local n8n invoice workflows.

python demo.py submit <key> <text>     POST /webhook/invoice-intake
python demo.py status <run_id>         GET  /webhook/invoice-runs?run_id=<run_id>
python demo.py inbox                   GET  /webhook/review-inbox (prints run ids and links)
python demo.py decide <url> <Approve|Reject> [comment]   submit the reviewer form
Secrets are read from .env.local (INTAKE_KEY, REVIEWER_USER, REVIEWER_PASSWORD).
"""
import base64
import json
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "http://localhost:5678"
ENV = dict(line.split("=", 1) for line in (Path(__file__).parent / ".env.local").read_text().split())


def call(method, url, body=None, headers=None):
    req = urllib.request.Request(url, method=method, data=body, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def basic():
    token = base64.b64encode(f"{ENV['REVIEWER_USER']}:{ENV['REVIEWER_PASSWORD']}".encode()).decode()
    return {"Authorization": "Basic " + token}


def main():
    cmd, *args = sys.argv[1:]
    if cmd == "submit":
        key, text = args
        headers = {"Content-Type": "application/json", "X-Intake-Key": ENV["INTAKE_KEY"]}
        if key != "-":
            headers["Idempotency-Key"] = key
        print(*call("POST", f"{BASE}/webhook/invoice-intake", json.dumps({"text": text}).encode(), headers))
    elif cmd == "status":
        print(*call("GET", f"{BASE}/webhook/invoice-runs?run_id={args[0]}", headers={"X-Intake-Key": ENV["INTAKE_KEY"]}))
    elif cmd == "inbox":
        code, html = call("GET", f"{BASE}/webhook/review-inbox", headers=basic())
        print(code, re.findall(r"<td>(run-\d+)</td>.*?href=\"([^\"]+)\"", html))
    elif cmd == "decide":
        url, decision, *comment = args
        # Same fields the browser sends: the radio group as a JSON list, the comment as text.
        fields = {"field-1": json.dumps([decision]), "field-2": " ".join(comment)}
        boundary = "----demo" + "x" * 16
        body = "".join(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n"
                       for k, v in fields.items()) + f"--{boundary}--\r\n"
        print(*call("POST", url, body.encode("utf-8"),
                    {**basic(), "Content-Type": f"multipart/form-data; boundary={boundary}"}))


if __name__ == "__main__":
    main()
