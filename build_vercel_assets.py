"""Copy immutable Flask assets into Vercel's static public directory."""

import shutil
from pathlib import Path


ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "app" / "static"
DESTINATION = ROOT / "public" / "static"


def main():
    for source_file in SOURCE.rglob("*"):
        if not source_file.is_file() or "uploads" in source_file.relative_to(SOURCE).parts:
            continue
        destination_file = DESTINATION / source_file.relative_to(SOURCE)
        destination_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_file, destination_file)


if __name__ == "__main__":
    main()
