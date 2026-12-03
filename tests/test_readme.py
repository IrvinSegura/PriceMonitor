"""Every picture the README shows must exist in the repository."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_readme_pictures_exist() -> None:
    pictures = re.findall(r'src="(docs/[^"]+)"', (ROOT / "README.md").read_text(encoding="utf-8"))
    assert pictures
    missing = [picture for picture in pictures if not (ROOT / picture).is_file()]
    assert missing == []
