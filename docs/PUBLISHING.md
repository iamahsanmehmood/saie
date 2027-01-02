# Publishing SAIE (Planned Maintainer Runbook)

> **Current status: Not published yet.** SAIE is currently distributed from source only (`git clone` or `pip install git+https://github.com/iamahsanmehmood/saie.git`). There is no PyPI package, GitHub Release, or MCP registry listing yet. Publishing is the maintainer's decision and will happen when ready.

This document records the planned release channels, pre-flight checks, and steps for shipping a future release.

---

## Planned Release Channels

| Channel | Planned Target | Planned Artifact |
|---|---|---|
| **PyPI** | `https://pypi.org/project/saie/` *(not published yet)* | Python wheel + sdist providing `saie` and `saie-mcp` |
| **GitHub Releases** | `https://github.com/iamahsanmehmood/saie/releases` *(no releases yet)* | Tagged source, Python wheel/sdist, SketchUp plugin (`.rbz`), SHA-256 checksums |
| **MCP Registry** | `https://github.com/modelcontextprotocol/registry` *(not submitted yet)* | Server manifest (`.mcp.json`) |
| **Smithery** | `https://smithery.ai` *(not listed yet)* | Config manifest (`smithery.yaml`) |
| **Community directories** | mcp.so, Cline marketplace *(not submitted yet)* | Directory submissions once a release exists |

---

## Before the First Release

Only the maintainer can do these, once:

- [ ] **Publish an OpenSKP newer than 1.11.0.** The `cut` of a scene needs it. Then ask for it in `pyproject.toml` (`"openskp>=X.Y.Z"`), and replace "an openskp newer than 1.11.0" in `docs/FILE_BUILD_SCHEMA.md` and `CHANGELOG.md` with that version.
- [ ] **Tell PyPI who may publish.** Sign in at <https://pypi.org/manage/account/publishing/> and add a pending publisher: project `saie`, owner `iamahsanmehmood`, repository `saie`, workflow `release.yml`, environment `pypi`. No password or token is stored anywhere.
- [ ] **Make the environment on GitHub:** Settings, Environments, New environment, `pypi`. With yourself as required reviewer, nothing reaches PyPI before you press Approve.
- [ ] The name `saie` is still free: <https://pypi.org/project/saie/> says "not found".

---

## Pre-flight Checklist

- [ ] `CHANGELOG.md` has a dated entry under `## [X.Y.Z] - YYYY-MM-DD`
- [ ] Short release notes are in `docs/releases/X.Y.Z.md`. They become the text of the GitHub release
- [ ] The version is the same in `pyproject.toml`, `src/su_mcp_bridge/__init__.py`, `.mcp.json`, `ruby_plugin/su_mcp_bridge.rb` and `ruby_plugin/su_mcp_bridge/main.rb` (a unit test compares them)
- [ ] `PROTOCOL_VERSION` counted up in `ruby_plugin/su_mcp_bridge/protocol.rb` and `src/su_mcp_bridge/transport/ws_client.py` if a live command changed its meaning (units, what a value stands for)
- [ ] For the first release: `README.md`, `docs/INSTALL.md` and `smithery.yaml` say `pip install saie` and no longer "not on PyPI yet". **Do this before the tag:** the page on PyPI shows the readme of that moment and cannot be changed later
- [ ] All checks on `main` are green
- [ ] Integration tests pass against SketchUp 2025: `pytest tests/integration/test_bridge.py -v`
- [ ] Live SketchUp 2025 smoke test: `saie ping`, wall/opening creation, live stream in browser
- [ ] The trial below is green, and its packages work in an empty environment

---

## 1. Trial Without Publishing

On GitHub: Actions, Release, Run workflow. It runs every check and builds the wheel, the sdist, the plugin and the checksums, and it publishes nothing. Download the results from the page of the run, and try the wheel in an empty environment and folder:

```bash
python -m venv empty
empty/bin/pip install saie-X.Y.Z-py3-none-any.whl     # Windows: empty\Scripts\pip
empty/bin/saie --help
empty/bin/saie file info some.skp
```

Install the `.rbz` in SketchUp with Extensions, Extension Manager, Install Extension, and try `saie ping`.

---

## 2. Publish

**A version on PyPI can never be replaced**, only followed by a new one.

1. Push a version tag on `main`: `git tag vX.Y.Z` and `git push origin vX.Y.Z`. `.github/workflows/release.yml` runs the checks, builds everything, creates the GitHub release with the wheel, the sdist, `saie-plugin-vX.Y.Z.rbz` and `checksums.sha256`, and publishes to PyPI. It stops when the tag is not the version in `pyproject.toml`.
2. A tag such as `vX.Y.Z-rc1` makes a GitHub pre-release and leaves PyPI alone.
3. Install it once as everybody will: `pip install saie` in an empty environment.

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
