# Publishing SAIE (Planned Maintainer Runbook)

> **Current status: Not published yet.** SAIE is currently distributed from source only (`git clone` or `pip install git+https://github.com/iamahsanmehmood/saie.git`). There is no PyPI package, GitHub Release, or MCP registry listing yet. Publishing is the maintainer's decision and will happen when ready.

This document records the planned release channels, pre-flight checks, and steps for shipping a future release.

---

## Planned Release Channels

| Channel | Planned Target | Planned Artifact |
|---|---|---|
| **PyPI** | `https://pypi.org/project/saie/` *(not published yet)* | Python wheel + sdist providing `saie` and `saie-mcp` |
| **GitHub Releases** | `https://github.com/iamahsanmehmood/saie/releases` *(no releases yet)* | Tagged source, Python wheel/sdist, Ruby plugin zip, SHA-256 checksums |
| **MCP Registry** | `https://github.com/modelcontextprotocol/registry` *(not submitted yet)* | Server manifest (`.mcp.json`) |
| **Smithery** | `https://smithery.ai` *(not listed yet)* | Config manifest (`smithery.yaml`) |
| **Community directories** | mcp.so, Cline marketplace *(not submitted yet)* | Directory submissions once a release exists |

---

## Pre-flight Checklist

- [ ] `CHANGELOG.md` has a dated entry under `## [X.Y.Z] - YYYY-MM-DD`
- [ ] `pyproject.toml` `version` bumped
- [ ] `ruby_plugin/su_mcp_bridge.rb` and `ruby_plugin/su_mcp_bridge/main.rb` `PLUGIN_VERSION` bumped
- [ ] `PROTOCOL_VERSION` counted up in `ruby_plugin/su_mcp_bridge/protocol.rb` and `src/su_mcp_bridge/transport/ws_client.py` if a live command changed its meaning (units, what a value stands for)
- [ ] `src/su_mcp_bridge/__init__.py` `__version__` bumped (re-exported by `src/saie/__init__.py`)
- [ ] `.mcp.json` `version` bumped
- [ ] All unit tests pass: `pytest tests/unit -v`
- [ ] Integration tests pass against SketchUp 2025: `pytest tests/integration/test_bridge.py -v`
- [ ] Lint and format clean: `ruff check src/` and `ruff format --check src/`
- [ ] Ruby syntax clean: `find ruby_plugin/ -name "*.rb" -print0 | xargs -0 ruby -c`
- [ ] Wheel builds and installs cleanly in a fresh venv (`python -m build`, `twine check dist/*`, `saie --help`, `saie-mcp --help`)
- [ ] Every live tool passes in SketchUp 2025, with the plugin of this version installed: `saie livetest`. Look at the pictures in `report.html`, and keep the report

---

## 1. Building Distributions Locally

```bash
pip install -U build twine
python -m build           # produces dist/saie-X.Y.Z-py3-none-any.whl and .tar.gz
twine check dist/*
```

---

## 2. GitHub Releases & PyPI (via `.github/workflows/release.yml`)

When the maintainer is ready to publish a release:

1. Configure PyPI Trusted Publishing for `iamahsanmehmood/saie` (workflow `release.yml`, environment `pypi`) or upload manually with `twine upload dist/*`.
2. Push a version tag (`vX.Y.Z`). `.github/workflows/release.yml` runs the CI workflow, builds the wheel, sdist, Ruby plugin zip (`saie-plugin-vX.Y.Z.zip`), and `checksums.sha256`, creates a GitHub Release, and publishes to PyPI on non-prerelease tags.
3. Update `README.md`, `docs/INSTALL.md`, `.mcp.json`, and `smithery.yaml` to reference `pip install saie` once the package is live on PyPI.

---

## 3. MCP Registries & Directories (After PyPI Release)

- **MCP Registry:** Update `.mcp.json` to use `pip install saie` and submit according to <https://github.com/modelcontextprotocol/registry>.
- **Smithery:** Update `smithery.yaml` and connect the repo at <https://smithery.ai/new>.
- **mcp.so / Cline marketplace:** Submit listings only after a live release is verified.

---

## Versioning Policy

SAIE plans to follow [Semantic Versioning](https://semver.org):

- **MAJOR** — breaking changes to MCP tool names/parameters, `saie.toml` schema, or Python public API.
- **MINOR** — new tools, additive config fields with safe defaults, additive Python API.
- **PATCH** — bug fixes, doc fixes, performance improvements.
