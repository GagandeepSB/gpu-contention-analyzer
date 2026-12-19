#!/bin/sh
set -eu
git diff --check HEAD
git show --check --format= HEAD
if git ls-files | grep -E '(^|/)(runs|private|\.local|build[^/]*)/|\.(jsonl|log|key|gguf)$|(^|/)\.env'; then
  echo "Remove private or generated files from Git" >&2
  exit 1
fi
test -s README.md
python3 -c 'import xml.etree.ElementTree as ET; ET.parse("assets/icon.svg")'
shellcheck ./*.sh
if test -f CMakeLists.txt; then
  ruff check ./*.py
  ruff format --check ./*.py
  clang-format --dry-run --Werror ./*.cpp ./*.hpp
  cmake -S . -B build-check -DBUILD_TESTING=ON -DWAYLAND=OFF -DNVML=OFF
  cmake --build build-check --parallel 2
  ctest --test-dir build-check --output-on-failure
fi
