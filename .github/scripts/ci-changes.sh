#!/usr/bin/env bash
# Which CI jobs a change can affect (.github/workflows/ci.yml, job changes).
# Reads the changed paths, one per line, on stdin; prints name=true|false for
# each job, for $GITHUB_OUTPUT. A path not listed here runs everything, so
# a new folder is tested until it is given its own line.
#
#   git diff --name-only BASE HEAD | .github/scripts/ci-changes.sh
#   .github/scripts/ci-changes.sh --all     every job (no diff to go by)
#
# What reads what, beyond its own folder:
#   backend tests   native/ (the dHash library, feedvlt-front), userscript/,
#                   packaging/feedvlt.spec, .github/workflows/release.yml,
#                   docs/API.md, scripts/ (make_demo, gen_pyunicode)
#   frontend tests  userscript/, run.sh, testapp.sh, .github/workflows/ci.yml
#   e2e             frontend/, backend/ (its tests' guard and fakes too),
#                   native/, scripts/make_demo.py
#   bundle          backend/ but its tests, native/, packaging/, userscript/,
#                   bundle.sh, scripts/smoke_test.sh, the UI's dependencies
#   mcp             mcp/ alone (its tests run against a fake FeedVlt)
#   cache           (on main) the native build or a dependency list changed:
#                   what pull requests restore is made again
set -euo pipefail

JOBS=(backend mcp frontend e2e bundle cache)
declare -A on
for j in "${JOBS[@]}"; do on[$j]=false; done
all() { for j in "${JOBS[@]}"; do on[$j]=true; done; }
set_on() { for j in "$@"; do on[$j]=true; done; }

if [ "${1:-}" = "--all" ]; then
  all
else
  while IFS= read -r f; do
    [ -n "$f" ] || continue
    case "$f" in
      # CI itself: everything, so a change to it is seen working.
      .github/workflows/ci.yml|.github/scripts/*|.github/actions/*) all ;;
      .github/workflows/release.yml) set_on backend bundle ;;
      .github/*) ;;
      native/*) set_on backend e2e bundle cache ;;
      # A test file is read by pytest alone; the rest of backend/tests (the
      # guard, guard_site, the fakes) the browser tests use too.
      backend/tests/test_*.py) set_on backend ;;
      backend/tests/*) set_on backend e2e ;;
      backend/requirements-dev.txt) set_on backend cache ;;
      backend/requirements.txt) set_on backend e2e bundle cache ;;
      backend/*) set_on backend e2e bundle ;;
      mcp/requirements*.txt) set_on mcp cache ;;
      mcp/*) set_on mcp ;;
      frontend/scripts/*.test.js) set_on frontend ;;
      frontend/package.json|frontend/package-lock.json) set_on frontend e2e bundle cache ;;
      frontend/*) set_on frontend e2e ;;
      userscript/*) set_on frontend backend bundle ;;
      packaging/requirements-build.txt) set_on backend bundle cache ;;
      packaging/*|bundle.sh) set_on backend bundle ;;
      scripts/smoke_test.sh) set_on bundle ;;
      scripts/*) set_on backend e2e ;;
      run.sh|testapp.sh) set_on frontend ;;
      docs/API.md) set_on backend ;;
      docs/*|*.md|.gitignore|LICENSE*) ;;
      *) all ;;
    esac
  done
fi

for j in "${JOBS[@]}"; do echo "$j=${on[$j]}"; done
