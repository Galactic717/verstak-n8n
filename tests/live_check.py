"""Acceptance check against a running n8n with the invoice workflows deployed.

    python tests/live_check.py                write docs/live-check.md
    python tests/live_check.py --chaos        also unpublish the processing workflow for a moment
                                              and check that the failure reaches the error log
    python tests/live_check.py --model-down   run while the model server is stopped: runs must end as failed

