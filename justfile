# HyperAdmin — justfile
set shell := ["bash", "-cu"]
set dotenv-load := true

# List available recipes
default:
    @just --list

# ── Setup ─────────────────────────────────────────────────────

# Bootstrap development environment (.venv + pre-commit)
bootstrap:
    uv sync --all-extras
    uv run pre-commit install
    @echo "✓ Environment ready"

setup: bootstrap

# ── Quality ───────────────────────────────────────────────────

# Run all linters (pre-commit hooks: ruff, mypy, commitizen)
lint:
    uv run poe lint

# Alias for lint
fmt: lint

# Run the type checker (basedpyright)
type-check:
    uv run poe typecheck

# Run security checks (license + vulnerability audit)
audit:
    uv run poe security-check

# Run full quality suite
qa: lint type-check audit test-cov
    @echo "✓ Project is healthy"

# Run tests
test:
    uv run poe test:unit

# Unit tests + 100% coverage of lines changed vs origin/develop
test-cov:
    uv run poe test:cov-diff

# Run e2e tests
test-e2e:
    uv run poe test:e2e

# ── Build ─────────────────────────────────────────────────────

# Build distribution packages (wheel + sdist)
build:
    uv build

# ── Docs ──────────────────────────────────────────────────────

# Serve documentation locally (Zensical)
docs:
    uv run poe docs:serve

# Build documentation (deployed to GitHub Pages by .github/workflows/pages.yml)
docs-build:
    uv run poe docs:build


# ── Release ───────────────────────────────────────────────────

# Create a new release using commitizen (automated semver)
release:
    #!/usr/bin/env bash
    if [ -n "$(git status --porcelain)" ]; then
        echo "❌ Working directory is not clean. Commit or stash changes first."
        exit 1
    fi
    CURRENT_BRANCH=$(git branch --show-current)
    if [ "$CURRENT_BRANCH" != "master" ] && [ "$CURRENT_BRANCH" != "develop" ]; then
        echo "❌ Not on release branch (master or develop). Current: $CURRENT_BRANCH"
        exit 1
    fi
    echo "==> Bumping version and generating changelog..."
    uv run cz bump --changelog
    echo "==> Pushing changes and tags..."
    git push origin "$CURRENT_BRANCH" --tags
    echo "✓ Release successful"

# ── Infrastructure ────────────────────────────────────────────

# Create the GitHub labels the project uses (size, epic, community, lifecycle)
setup-github repo="":
    bash scripts/setup-github.sh {{ repo }}


# Harden repository security and branch rules
secure repo="":
    bash scripts/secure-repo.sh {{ repo }}

# -- Local dev -------------────────────────────────────────────

# Run erp example
run-erp:
    uv run uvicorn examples.erp.main:app --log-level debug --reload --port 8001

run-simple:
    uv run uvicorn examples.simple.main:app --log-level debug --reload --port 8002

# ── Utils ─────────────────────────────────────────────────────

# Remove build artifacts and caches
clean:
    #!/usr/bin/env bash
    rm -rf dist/ site/ .pytest_cache/ __pycache__/ *.egg-info/ .ruff_cache/ .mypy_cache/ .pyright_cache/
    find . -type d -name "__pycache__" -exec rm -rf {} +
    @echo "✓ Cleaned"
