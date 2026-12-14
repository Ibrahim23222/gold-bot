import unittest
from types import SimpleNamespace

import owner_console


class OwnerConsoleTests(unittest.TestCase):
    def update(self,user_id,chat_type="private"):
        return SimpleNamespace(
            effective_user=SimpleNamespace(id=user_id),
            effective_chat=SimpleNamespace(type=chat_type),
        )

    def test_only_owner_in_private_chat_passes_gate(self):
        self.assertTrue(owner_console._is_owner(self.update(9001),9001))
        self.assertFalse(owner_console._is_owner(self.update(7001),9001))
        self.assertFalse(owner_console._is_owner(self.update(9001,"group"),9001))
        self.assertFalse(owner_console._is_owner(self.update(9001,"channel"),9001))

    def test_invalid_owner_id_rejected_before_handler_registration(self):
        with self.assertRaises(ValueError):
            owner_console.register_owner_console(object(),0)


if __name__=="__main__":
    unittest.main(verbosity=2)
