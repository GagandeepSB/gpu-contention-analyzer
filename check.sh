#!/bin/bash
# Run repository hygiene, style and CPU checks.
set -euo pipefail
git diff --check HEAD
git show --check --format= HEAD
if git ls-files | grep -E '(^|/)(runs|private|\.local|build[^/]*)/|\.(jsonl|log|key|gguf)$|(^|/)\.env'; then
  echo "Remove private or generated files from Git" >&2
  exit 1
fi
test -s README.md
echo "cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30  LICENSE" | sha256sum -c -
python3 -c 'import xml.etree.ElementTree as ET; ET.parse("assets/icon.svg")'
shellcheck ./*.sh tests/*.sh
if test -f CMakeLists.txt; then
  ruff check lab.py gpucheck tests
  ruff format --check lab.py gpucheck tests
  clang-format --dry-run --Werror src/*.cc src/*/*.cc src/*/*.h tests/cpp/*.cc
  cmake -S . -B build-check -DBUILD_TESTING=ON -DWAYLAND=OFF -DNVML=OFF
  cmake --build build-check --parallel 2
  ctest --test-dir build-check --output-on-failure
fi
