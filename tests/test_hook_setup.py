import unittest
from pathlib import Path

from cc_langfuse_exporter.hook_setup import (
    build_python_hook_command,
    is_langfuse_hook_command,
    update_settings_with_langfuse_hook,
)

HOME = Path(r"C:\Users\user")
HOOK_PYTHON = HOME / ".claude" / "hooks" / "venv" / "Scripts" / "python.exe"
HOOK_SCRIPT = HOME / ".claude" / "hooks" / "langfuse_hook.py"
OLD_WRAPPER = HOME / ".claude" / "hooks" / "run-langfuse-hook.ps1"


class HookSetupTests(unittest.TestCase):
    def test_build_python_hook_command_uses_utf8(self):
        command = build_python_hook_command(
            HOOK_PYTHON,
            HOOK_SCRIPT,
        )
        self.assertEqual(
            command,
            '"C:\\Users\\user\\.claude\\hooks\\venv\\Scripts\\python.exe" '
            '-X utf8 '
            '"C:\\Users\\user\\.claude\\hooks\\langfuse_hook.py"',
        )

    def test_is_langfuse_hook_command_detects_old_and_new_commands(self):
        self.assertTrue(
            is_langfuse_hook_command(
                {
                    "type": "command",
                    "command": f'powershell.exe -File "{OLD_WRAPPER}"',
                }
            )
        )
        self.assertTrue(
            is_langfuse_hook_command(
                {
                    "type": "command",
                    "command": '"C:\\Users\\user\\.claude\\hooks\\venv\\Scripts\\python.exe" '
                    '-X utf8 '
                    '"C:\\Users\\user\\.claude\\hooks\\langfuse_hook.py"',
                }
            )
        )

    def test_update_settings_replaces_wrapper_and_preserves_other_hooks(self):
        settings = {
            "env": {},
            "hooks": {
                "Stop": [
                    {
                        "hooks": [
                            {
                                "command": 'powershell.exe -NoProfile -ExecutionPolicy Bypass -File '
                                '"C:\\Users\\user\\.claude\\hooks\\run-langfuse-hook.ps1"',
                                "type": "command",
                            },
                            {
                                "command": 'powershell.exe -c "(New-Object Media.SoundPlayer '
                                "'C:\\Windows\\Media\\tada.wav').PlaySync()\"",
                                "type": "command",
                            },
                        ]
                    }
                ]
            },
            "model": "opus",
        }

        updated = update_settings_with_langfuse_hook(
            settings,
            hook_command='"C:\\Users\\user\\.claude\\hooks\\venv\\Scripts\\python.exe" -X utf8 '
            '"C:\\Users\\user\\.claude\\hooks\\langfuse_hook.py"',
            public_key="pk-test",
            secret_key="sk-test",
            base_url="http://127.0.0.1:3000",
        )

        self.assertEqual(updated["env"]["TRACE_TO_LANGFUSE"], "true")
        self.assertEqual(updated["env"]["CC_LANGFUSE_PUBLIC_KEY"], "pk-test")
        self.assertEqual(updated["env"]["CC_LANGFUSE_SECRET_KEY"], "sk-test")
        self.assertEqual(updated["env"]["CC_LANGFUSE_BASE_URL"], "http://127.0.0.1:3000")

        hooks = updated["hooks"]["Stop"][0]["hooks"]
        self.assertEqual(
            hooks[0]["command"],
            '"C:\\Users\\user\\.claude\\hooks\\venv\\Scripts\\python.exe" -X utf8 '
            '"C:\\Users\\user\\.claude\\hooks\\langfuse_hook.py"',
        )
        self.assertEqual(hooks[0]["type"], "command")
        self.assertEqual(len(hooks), 2)
        self.assertIn("tada.wav", hooks[1]["command"])


if __name__ == "__main__":
    unittest.main()
