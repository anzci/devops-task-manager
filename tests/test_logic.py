import unittest

from app import hash_password, validate_task, verify_password


class PasswordTests(unittest.TestCase):
    def test_password_hash_verifies_only_matching_password(self):
        stored = hash_password("qwerty", salt=bytes.fromhex("00112233445566778899aabbccddeeff"))
        self.assertTrue(verify_password("qwerty", stored))
        self.assertFalse(verify_password("wrong", stored))


class TaskValidationTests(unittest.TestCase):
    def test_valid_task_uses_expected_defaults(self):
        task = validate_task({"title": "  Подготовить отчёт  "})
        self.assertEqual(task["title"], "Подготовить отчёт")
        self.assertEqual(task["category"], "Личное")
        self.assertEqual(task["priority"], "обычный")
        self.assertIsNone(task["due_date"])

    def test_rejects_empty_title(self):
        with self.assertRaises(ValueError):
            validate_task({"title": "   "})

    def test_rejects_unknown_category(self):
        with self.assertRaises(ValueError):
            validate_task({"title": "Задача", "category": "Другое"})

    def test_partial_update_can_change_completion(self):
        self.assertEqual(validate_task({"completed": True}, partial=True), {"completed": True})

    def test_rejects_invalid_date(self):
        with self.assertRaises(ValueError):
            validate_task({"title": "Задача", "due_date": "завтра"})


if __name__ == "__main__":
    unittest.main()
