"""Subprocess crash-window tests for atomic JSON state replacement.

These tests kill a real child process at the two sides of os.replace. They do
not emulate FadeHost's supervisor or prove the provider volume's fsync contract.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class AtomicPersistenceProcessCrashTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.state = self.root / "gold_ai_state.json"
        self.state.write_text(json.dumps({"generation": "old"}), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def _kill_child_at_ready(self, source):
        child = subprocess.Popen(
            [sys.executable, "-c", source, str(self.state)],
            cwd=os.getcwd(), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True,
        )
        try:
            ready = child.stdout.readline().strip()
            self.assertEqual(ready, "READY", msg=child.stderr.read() if ready != "READY" else "")
        finally:
            child.kill()
            child.wait(timeout=10)
        return child

    def test_kill_after_temp_file_fsync_before_replace_keeps_old_state(self):
        source = r'''import sys, time
import state_persistence
path = sys.argv[1]
def pause_before_replace(src, dst):
    print("READY", flush=True)
    while True: time.sleep(1)
state_persistence.os.replace = pause_before_replace
state_persistence.atomic_write_json(path, {"generation": "new"})
'''
        self._kill_child_at_ready(source)
        self.assertEqual(json.loads(self.state.read_text(encoding="utf-8")), {"generation": "old"})

    def test_kill_after_replace_before_directory_fsync_keeps_complete_new_state(self):
        source = r'''import os, sys, time
import state_persistence
path = sys.argv[1]
original_open = state_persistence.os.open
def pause_on_parent_directory(target, flags, *args, **kwargs):
    fd = original_open(target, flags, *args, **kwargs)
    if os.path.abspath(target) == os.path.abspath(os.path.dirname(path)):
        print("READY", flush=True)
        while True: time.sleep(1)
    return fd
state_persistence.os.open = pause_on_parent_directory
state_persistence.atomic_write_json(path, {"generation": "new", "complete": True})
'''
        self._kill_child_at_ready(source)
        self.assertEqual(
            json.loads(self.state.read_text(encoding="utf-8")),
            {"generation": "new", "complete": True},
        )


if __name__ == "__main__":
    unittest.main()
