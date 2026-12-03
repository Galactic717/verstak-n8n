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
