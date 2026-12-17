import tempfile
import unittest
from pathlib import Path
from app import create_app


class CampusFixTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = create_app({
            "TESTING": True,
            "DATABASE": str(Path(self.temp.name) / "test.db"),
            "VERSION": "test"
        })
        self.client = self.app.test_client()
        self.valid = {"title": "Broken projector", "location": "Room 302",
                      "description": "Projector does not start",
                      "category": "Classroom", "priority": "High"}

    def test_home(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"CampusFix", response.data)

    def test_health(self):
        response = self.client.get("/health")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json, {"status": "ok", "version": "test"})

    def test_create_and_list(self):
        response = self.client.post("/api/complaints", json=self.valid)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json["status"], "Pending")
        self.assertEqual(len(self.client.get("/api/complaints").json), 1)

    def test_invalid_category(self):
        response = self.client.post("/api/complaints", json={**self.valid, "category": "Invalid"})
        self.assertEqual(response.status_code, 400)

    def test_empty_title(self):
        response = self.client.post("/api/complaints", json={**self.valid, "title": " "})
        self.assertEqual(response.status_code, 400)

    def test_update_status(self):
        complaint_id = self.client.post("/api/complaints", json=self.valid).json["id"]
        response = self.client.patch(f"/api/complaints/{complaint_id}", json={"status": "Resolved"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json["status"], "Resolved")

    def test_invalid_status(self):
        complaint_id = self.client.post("/api/complaints", json=self.valid).json["id"]
        response = self.client.patch(f"/api/complaints/{complaint_id}", json={"status": "Invalid"})
        self.assertEqual(response.status_code, 400)

    def test_missing_complaint(self):
        self.assertEqual(self.client.patch("/api/complaints/999", json={"status":"Resolved"}).status_code, 404)

    def test_data_persists(self):
        self.client.post("/api/complaints", json=self.valid)
        new_app = create_app({"TESTING": True, "DATABASE": self.app.config["DATABASE"]})
        self.assertEqual(len(new_app.test_client().get("/api/complaints").json), 1)


if __name__ == "__main__":
    unittest.main()
