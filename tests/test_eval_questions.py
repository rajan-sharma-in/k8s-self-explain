from __future__ import annotations

import json
from pathlib import Path
import unittest


class EvalQuestionsTests(unittest.TestCase):
    def test_questions_catalog_shape(self):
        path = Path("brain/eval/questions.json")
        self.assertTrue(path.exists())
        rows = json.loads(path.read_text())
        self.assertIsInstance(rows, list)
        self.assertGreaterEqual(len(rows), 300)
        required = {"id", "text", "expected_intent", "allowed_templates", "oracle_type", "notes"}
        for row in rows:
            self.assertTrue(required.issubset(set(row.keys())))


if __name__ == "__main__":
    unittest.main()
