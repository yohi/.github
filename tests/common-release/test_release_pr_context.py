import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class ReleaseContext(unittest.TestCase):
    def test_null_actor_preserved_and_not_queried(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            gh = bin_dir / "gh"
            gh.write_text("""#!/usr/bin/env bash
set -euo pipefail
if [[ "$2" == --paginate ]]; then
  printf '%s\\n' '[{"event":"labeled","label":{"name":"release: rc"},"actor":{"login":"writer"}},{"event":"unlabeled","label":{"name":"release: rc"},"actor":{"login":"writer"}},{"event":"labeled","label":{"name":"release: rc"},"actor":null}]' | jq "$5"
elif [[ "$2" == */collaborators/*/permission ]]; then
  printf '%s\\n' "$2" >> "$QUERY_LOG"
  [[ "$2" == */collaborators/writer/permission ]] || exit 1
  echo write
elif [[ "$2" == */issues/1 ]]; then
  echo '["release: rc"]'
else
  exit 1
fi
""")
            gh.chmod(0o755)
            git = bin_dir / "git"
            git.write_text("#!/bin/sh\necho v4.3.1\n")
            git.chmod(0o755)
            env = dict(os.environ, PATH=str(bin_dir) + os.pathsep + os.environ["PATH"],
                       GITHUB_REPOSITORY="example/repo", QUERY_LOG=str(root / "queries"))
            out = root / "out"
            subprocess.run(["bash", "scripts/common-release/release-pr-context.sh",
                            "1", str(out)], env=env, check=True)
            self.assertEqual(json.loads((out / "events.json").read_text()), [
                {"label": "release: rc", "actor": "writer"},
                {"label": "release: rc", "actor": None},
            ])
            self.assertEqual(json.loads((out / "permissions.json").read_text()), {"writer": "write"})
            self.assertEqual((root / "queries").read_text().splitlines(),
                             ["repos/example/repo/collaborators/writer/permission"])


if __name__ == "__main__":
    unittest.main()
