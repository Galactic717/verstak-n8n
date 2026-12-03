"""Send demo requests to the local n8n invoice workflows.

python demo.py submit <key> <text>     POST /webhook/invoice-intake
python demo.py status <run_id>         GET  /webhook/invoice-runs?run_id=<run_id>
