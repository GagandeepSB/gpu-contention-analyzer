#!/bin/bash
# Verify a source candidate without relying on a working tree or a display.
set -euo pipefail
umask 077
revision=$(git rev-parse --verify HEAD)
out=$(mktemp -d)
echo "Candidate directory $out"
name=gpucheck-$revision.tar.gz
git archive --format=tar.gz --prefix=source/ -o "$out/$name" "$revision"
cd "$out"
sha256sum "$name" > SHA256SUMS
sha256sum -c SHA256SUMS
tar -xzf "$name"
cd source
if grep -rIlE '/h[o]me/[^/]+/|/U[s]ers/[^/]+/|gh[pousr]_[[:alnum:]]{20,}|sk-[[:alnum:]_-]{24,}|B[E]GIN .*PRIVATE KEY-----' .; then
  echo "Review potential sensitive files before release" >&2
  exit 1
else
  test "$?" = 1
fi
unset WAYLAND_DISPLAY GPUCHECK_URL
cmake -S . -B build -DBUILD_TESTING=ON -DWAYLAND=OFF -DNVML=OFF
cmake --build build --parallel 2
ctest --test-dir build --output-on-failure --timeout 30
python3 lab.py plan plans/example.json > ../plan.json
build/gpucheck record --backend fake --duration 4 --out runs/demo
build/gpucheck report runs/demo > ../demo.txt
grep 'recovered at 3.100 s' ../demo.txt
python3 -c 'from pathlib import Path; from tests.test_evidence import demo; demo(Path("runs/synthetic"))'
for pass in first second; do
  python3 lab.py compare runs/synthetic/demo-* --tolerance 0.2 0.01 --out "runs/$pass" > /dev/null
done
diff -r runs/first runs/second
grep 'B faster' runs/first/report.md
cmp SAMPLE.md runs/first/report.md

# Hide both the extracted checkout and its build before using the install.
cd "$out"
prefix=$(mktemp -d)
cmake --install source/build --prefix "$prefix"
cmp source/LICENSE "$prefix/share/licenses/gpucheck/LICENSE"
mv source relocated
trap 'mv relocated source' EXIT
(
  cd "$prefix"
  bin/gpucheck record --backend fake --duration 4 --out "$out/standalone"
  bin/gpucheck report "$out/standalone" > "$out/standalone.txt"
)
cmp demo.txt standalone.txt
sha256sum standalone/synthetic-summary.json > standalone.sha256
rm "$prefix/bin/gpucheck" "$prefix/bin/gpucheck-report.py"
rm "$prefix/share/licenses/gpucheck/LICENSE"
rmdir "$prefix/share/licenses/gpucheck" "$prefix/share/licenses" "$prefix/share"
rmdir "$prefix/bin" "$prefix"
sha256sum -c standalone.sha256
