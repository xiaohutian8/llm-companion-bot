"""The documented demo should run from a fresh checkout without any site packages."""

import subprocess
import sys
import unittest
from pathlib import Path


class ReminderDemo(unittest.TestCase):
    def test_standalone_without_packages(self):
        root = Path(__file__).resolve().parents[1]
        process = subprocess.run(
            [sys.executable, "-S", "-B", "-X", "utf8", "demo.py"],
            cwd=root,
            timeout=15,
            capture_output=True,
            encoding="utf-8",
            check=True,
        )
        self.assertIn("重启插件", process.stdout)
        self.assertIn("这个功能仅在已配置的主人私聊中可用", process.stdout)
        self.assertIn("14:25:30", process.stdout)
        self.assertEqual(1, process.stdout.count("到时间了，提醒你一下。"))
