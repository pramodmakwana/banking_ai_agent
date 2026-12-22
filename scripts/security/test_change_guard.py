"""Run with: python3 -m unittest discover -s scripts/security"""

import unittest
from datetime import UTC, datetime, timedelta
from unittest import mock

import change_guard as guard


def diff(path: str, *lines: str) -> dict:
    return guard.changed_lines(
        "\n".join([f"diff --git a/{path} b/{path}", f"--- a/{path}", f"+++ b/{path}", "@@ -1 +1 @@", *lines])
    )


class ChangeGuardTest(unittest.TestCase):
    def test_hidden_characters(self) -> None:
        for bad in ("\u202e", "\u200b", "\U000e0041"):
            self.assertTrue(guard.hidden_characters(diff("CLAUDE.md", f"+run tests{bad}")))
        self.assertFalse(guard.hidden_characters(diff("a.py", "+name = 'Zoë €'", "-old\u200b")))

    def test_new_packages(self) -> None:
        now = datetime.now(UTC)
        known = {"old": now - timedelta(days=900), "fresh": now - timedelta(days=3), "invented": None}
        after = {(n, True) for n in known} | {("from-a-url", False)}
        with mock.patch.object(guard, "first_release", lambda _, name: known[name]):
            found = guard.new_packages("PyPI", set(), after)
            self.assertFalse(guard.new_packages("PyPI", after, after))
        self.assertEqual(len(found), 3)
        self.assertFalse([f for f in found if "`old`" in f])

    def test_lock_files(self) -> None:
        npm = '{"packages": {"": {}, "node_modules/a/node_modules/@s/b": {"resolved": "https://evil.example/b.tgz"}}}'
        self.assertEqual(guard.node_packages(npm), {("@s/b", False)})
        uv = '[[package]]\nname = "x"\nsource = { registry = "https://pypi.org/simple" }\n'
        self.assertEqual(guard.python_packages(uv), {("x", True)})

    def test_weaker_gates(self) -> None:
        for path, line in {
            "evals/thresholds.yaml": "+  min: 0.1",
            ".trivyignore": "+CVE-2026-1",
            "backend/app/x.py": "+eval(x)  # nosemgrep",
            "backend/tests/test_x.py": "-def test_login() -> None:",
            "infra/ec2/main.tf": "+  # checkov:skip=CKV_AWS_1: later",
        }.items():
            self.assertTrue(guard.weaker_gates(diff(path, line)), path)

    def test_normal_changes_pass(self) -> None:
        pin = f"uses: actions/checkout@{'a' * 40} # v7"
        self.assertFalse(guard.weaker_gates(diff(".github/workflows/ci.yml", f"-      - {pin}", f"+      - {pin}")))
        self.assertFalse(guard.weaker_gates(diff("t/test_x.py", "-def test_a() -> None:", "+def test_a(api) -> None:")))
        self.assertFalse(guard.weaker_gates(diff("backend/app/x.py", "+x = 1", "-y = 2  # noqa: E1")))

    def test_declaration(self) -> None:
        used, unused = "- [x] An AI assistant wrote or changed code", "- [x] No AI assistant was used"
        read = "- [x] I read every changed line and can explain it"
        self.assertFalse(guard.declaration(f"{used}\n{read}"))
        self.assertFalse(guard.declaration(unused))
        for body in ("", used, f"{used}\n{unused}\n{read}", "- [ ] No AI assistant was used"):
            self.assertTrue(guard.declaration(body), body)


if __name__ == "__main__":
    unittest.main()
