import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from app import create_app

VALID = {
    "position": 1, "category": "Billing & Payments", "priority": "P2",
    "sentiment": "Neutral", "team": "Payments", "reply": "We can review the charges.",
}


class FlowTests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(os.environ, {"GEMINI_API_KEY": "", "GEMINI_MODEL": "test-model"})
        self.environment.start()
        self.addCleanup(self.environment.stop)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.database = Path(directory.name) / "test.sqlite3"
        self.app = create_app({"TESTING": True, "DATABASE": self.database, "ACCESS_CODE": "",
                               "REQUIRE_PUBLIC_CODE": False, "SESSION_COOKIE_SECURE": False,
                               "SEED_SAMPLE_TICKETS": False})
        self.client = self.app.test_client()

    def submit(self, *entries, **options):
        return self.client.post("/api/triage", json={"tickets": entries}, **options)

    def test_offline_single_saves_and_isolates_rows(self):
        with self.client.get("/") as response:
            self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get("/api/config").json["engine"], "demo")
        self.assertEqual(self.submit({"body": "I was charged twice."}).status_code, 201)
        result, = self.client.get("/api/results").json
        self.assertEqual((result["priority"], result["team"], result["engine"]), ("P2", "Payments", "demo"))
        self.assertEqual(self.app.test_client().get("/api/results").json, [])
        with closing(sqlite3.connect(self.database)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM results").fetchone()[0], 1)
            self.assertNotIn("body", [row[1] for row in db.execute("PRAGMA table_info(results)")])

    def test_new_workspace_gets_one_labeled_sample_per_priority(self):
        self.app.config["SEED_SAMPLE_TICKETS"] = True
        samples = self.client.get("/api/results").json
        self.assertEqual(len(samples), 16)
        self.assertEqual({row["engine"] for row in samples}, {"sample"})
        self.assertEqual({row["priority"] for row in samples}, {"P1", "P2", "P3", "P4"})
        self.assertEqual(self.client.get("/api/results").json, samples)
        self.assertEqual(self.submit({"body": "I was charged twice."}).status_code, 201)
        results = self.client.get("/api/results").json
        self.assertEqual(len(results), 17)
        self.assertEqual(results[0]["engine"], "demo")
        self.assertEqual(len(self.app.test_client().get("/api/results").json), 16)

    def test_csv_accepts_bom_and_multiline_and_skips_invalid_row(self):
        contents = '\ufeffid,subject,body\r\n1,Test,"Multiple\r\nlines"\r\n2,Empty,\r\n3,Last,All good\r\n'
        response = self.client.post("/api/csv", data={"file": (io.BytesIO(contents.encode()), "tickets.csv")})
        self.assertEqual(response.status_code, 200)
        self.assertEqual([item["row"] for item in response.json["tickets"]], [3, 5])
        self.assertEqual(response.json["errors"][0]["row"], 4)
        self.assertEqual(self.submit(*(item["ticket"] for item in response.json["tickets"])).status_code, 201)

    def test_full_demo_csv_round_trip(self):
        samples = self.client.get("/samples.csv")
        self.addCleanup(samples.close)
        response = self.client.post("/api/csv", data={"file": (io.BytesIO(samples.data), "samples.csv")})
        self.assertEqual(response.json["errors"], [])
        tickets = [item["ticket"] for item in response.json["tickets"]]
        self.assertEqual(len(tickets), 36)
        for start in range(0, len(tickets), 5):
            response = self.submit(*tickets[start:start + 5])
            self.assertEqual(response.status_code, 201)
        self.assertEqual(len(self.client.get("/api/results").json), 36)

    def test_invalid_and_oversized_input_is_not_saved(self):
        self.assertEqual(self.submit({"body": "   "}).status_code, 400)
        self.assertEqual(self.submit({"body": "x" * 2001}).status_code, 400)
        self.assertEqual(self.submit(*([{"body": "ok"}] * 6)).status_code, 400)
        self.assertEqual(self.client.get("/api/results").json, [])

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"})
    @patch("triage.request_model")
    def test_malformed_output_is_retried_and_valid_result_is_saved(self, request_model):
        request_model.side_effect = ["not JSON", json.dumps({"results": [VALID]})]
        response = self.submit({"body": "I was charged twice."})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(request_model.call_count, 2)
        self.assertTrue(request_model.call_args.args[-1])
        self.assertEqual(self.client.get("/api/results").json[0]["engine"], "test-model")

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"})
    @patch("triage.request_model")
    def test_invalid_route_fails_without_partial_save(self, request_model):
        request_model.return_value = json.dumps({"results": [VALID, {**VALID, "position": 2, "team": "Operations"}]})
        self.assertEqual(self.submit({"body": "A"}, {"body": "B"}).status_code, 502)
        self.assertEqual(request_model.call_count, 2)
        self.assertEqual(self.client.get("/api/results").json, [])

    @patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"})
    @patch("triage.requests.post")
    def test_gemini_request_shape_and_access_control(self, post):
        self.app.config["ACCESS_CODE"] = "judge-code"
        self.assertEqual(self.submit({"body": "A"}).status_code, 403)
        post.assert_not_called()
        post.return_value.ok = True
        post.return_value.status_code = 200
        post.return_value.json.return_value = {
            "candidates": [{"content": {"parts": [{"text": json.dumps({"results": [VALID]})}]}}]
        }
        response = self.submit({"id": "internal-id", "body": "I was charged twice."},
                               headers={"X-Triage-Code": "judge-code"})
        self.assertEqual(response.status_code, 201)
        request_data = post.call_args.kwargs
        self.assertEqual(request_data["headers"]["x-goog-api-key"], "test-key")
        self.assertEqual(request_data["json"]["generationConfig"]["responseMimeType"], "application/json")
        self.assertNotIn("internal-id", json.dumps(request_data["json"]))


if __name__ == "__main__":
    unittest.main()

