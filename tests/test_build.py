import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import build_workflows as bw  # noqa: E402

PLACEHOLDERS = {key: f"<{key}-id>" for key in bw.NAMES}


def without_ids(wf):
    """Drop the values that differ per n8n instance: workflow ids and the error workflow id."""
    wf = json.loads(json.dumps(wf))
    wf["settings"].pop("errorWorkflow", None)
    for node in wf["nodes"]:
        workflow_id = node["parameters"].get("workflowId")
        if isinstance(workflow_id, dict):
            workflow_id["value"] = "<id>"
    return wf


class WorkflowBuildTest(unittest.TestCase):
    def setUp(self):
        self.workflows = bw.build_all(PLACEHOLDERS)

    def test_connections_point_to_existing_nodes(self):
        for key, wf in self.workflows.items():
            names = {n["name"] for n in wf["nodes"]}
            for source, kinds in wf["connections"].items():
                self.assertIn(source, names, f"{key}: unknown source {source}")
                for outputs in kinds.values():
                    for output in outputs:
                        for target in output:
                            self.assertIn(target["node"], names, f"{key}: unknown target {target['node']}")

    def test_node_names_are_unique(self):
        for key, wf in self.workflows.items():
            names = [n["name"] for n in wf["nodes"]]
            self.assertEqual(len(names), len(set(names)), key)

    def test_code_nodes_say_why_they_exist(self):
        for wf in self.workflows.values():
            for node in wf["nodes"]:
                if node["type"] == "n8n-nodes-base.code":
                    self.assertTrue(node.get("notes", "").startswith("Why Code:"), node["name"])

    def test_workflows_hold_no_secret_values(self):
        text = json.dumps(self.workflows)
        for marker in ("apiKey", "password", "X-N8N-API-KEY"):
            self.assertNotIn(marker, text)

    def test_exports_match_the_builder(self):
        for key, wf in self.workflows.items():
            exported = json.loads((ROOT / "workflows" / f"{key}.json").read_text(encoding="utf-8"))
            self.assertEqual(without_ids(exported), without_ids(wf), f"workflows/{key}.json is stale")

    def test_only_an_approved_run_reaches_the_cases_table(self):
        wf = self.workflows["process"]
        approved = wf["connections"]["Approved?"]["main"]
        self.assertEqual([t["node"] for t in approved[0]], ["Record the approved case"])
        self.assertEqual([t["node"] for t in approved[1]], ["Mark rejected"])
        checked = wf["connections"]["All key fields found?"]["main"]
        self.assertEqual([t["node"] for t in checked[1]], ["Mark needs correction"])

    def test_a_request_that_loses_the_race_answers_with_the_first_run(self):
        links = self.workflows["register"]["connections"]
        won = links["Did this request win?"]["main"]
        self.assertEqual([t["node"] for t in won[0]], ["Start processing"])
        self.assertEqual([t["node"] for t in won[1]], ["Remove the duplicate row"])
        self.assertEqual(links["Answer with the first run"]["main"][0][0]["node"], "New, repeat or conflict?")
        first = next(n for n in self.workflows["register"]["nodes"] if n["name"] == "First run with this key")
        self.assertEqual((first["parameters"]["orderByColumn"], first["parameters"]["orderByDirection"]), ("id", "ASC"))

    def test_error_log_removes_a_run_that_never_started(self):
        wf = self.workflows["errors"]
        check = next(n for n in wf["nodes"] if n["name"] == "Did a run fail to start?")
        self.assertEqual(check["parameters"]["conditions"]["conditions"][0]["rightValue"], bw.NAMES["register"])
        branch = wf["connections"]["Did a run fail to start?"]["main"][0]
        self.assertEqual([t["node"] for t in branch], ["Remove the run that did not start"])

    def test_every_extracted_field_may_be_null(self):
        extractor = next(n for n in self.workflows["process"]["nodes"] if n["name"] == "Extract invoice fields")
        schema = json.loads(extractor["parameters"]["inputSchema"])
        self.assertEqual(sorted(schema["required"]), sorted(schema["properties"]))
        for name, field in schema["properties"].items():
            self.assertIn("null", field["type"], name)


if __name__ == "__main__":
    unittest.main()
