# gameplan — install helpers
#
# NOT a build orchestrator (the rust+npm toolchains do that).
# Just three idempotent targets: build, install (locally),
# status (versions + summary).

.DEFAULT_GOAL := status

PYTHON ?= python3
VENV ?= ./venv

.PHONY: status clean wheel tauri-app install

status:
	@echo "gameplan"
	@$(PYTHON) -c "import tomllib; m = tomllib.load(open('pyproject.toml','rb'))['project']; print(f'  python package: {m[\"name\"]} {m[\"version\"]}')" 2>/dev/null || \
		echo "  python package: gameplan 0.1.0 (fallback; install tomli)"
	@echo "  tauri GUI:       $$(grep -E '\"version\"' v2/package.json | head -1 | sed -E 's/.*\"([0-9.]+)\".*/\1/')"
	@echo "  rust crate:      $$(grep -E '^version' v2/src-tauri/Cargo.toml | head -1 | awk '{print $$3}')"
	@ls -lh dist/*.whl dist/*.tar.gz 2>/dev/null | awk '{print "  wheel:           "$$NF}' || true
	@ls -ld v2/src-tauri/target/release/bundle/macos/gameplan-ui.app 2>/dev/null | awk '{print "  tauri app:       "$$NF}' || echo "  tauri app:       (not built)"
	@git describe --tags --always 2>/dev/null | awk '{print "  git describe:    "$$0}'

wheel:
	$(PYTHON) -m pip install --quiet build
	$(PYTHON) -m build
	@echo "built: $(shell ls dist/*.whl | head -1)"

tauri-app:
	cd v2 && pnpm exec tauri build --no-bundle
	@echo "built: $(shell ls v2/src-tauri/target/release/bundle/macos/gameplan-ui.app 2>/dev/null | head -1 || echo 'BUNDLE FAILED')"

install: wheel
	$(PYTHON) -m venv $(VENV)
	$(VENV)/bin/pip install --quiet --force-reinstall dist/gameplan-*.whl
	@$(VENV)/bin/gameplan --version
	@echo "installed into: $(VENV)"

clean:
	rm -rf dist build *.egg-info
	rm -rf v2/src-tauri/target/release/bundle
