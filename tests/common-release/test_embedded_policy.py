from pathlib import Path
import unittest

class EmbeddedPolicy(unittest.TestCase):
    def test_embedded_sources(self):
        for workflow in ("common-release-please.yml", "common-release-version-guard.yml"):
            data = Path(".github/workflows", workflow).read_text()
            for source in Path("scripts/common-release").iterdir():
                if not source.is_file():
                    continue
                if source.name == "dispatch-target.mjs" and workflow == "common-release-version-guard.yml":
                    continue
                expected = "\n".join(("          " + line if line else "") for line in source.read_text().rstrip().split("\n"))
                self.assertIn(expected, data, (workflow, source))

if __name__ == "__main__":
    unittest.main()
