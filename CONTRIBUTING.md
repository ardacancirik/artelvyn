# Contributing to Artelvyn

1. Set up Python 3.12 and `uv`, then run `uv sync --locked --all-extras` and `uv run --no-sync pytest -q`. The core tests use local fixtures. GPU, Blender, Unity, and model downloads are optional for those tests.
2. Keep new workflows behind the existing typed job API. Regenerate public schemas with `uv run --no-sync artelvyn spec schemas --directory schemas` when changing request or manifest types. Include evidence for asset compatibility, visual changes, and runtime integrations when relevant.
3. Use original or redistributable test fixtures and describe their provenance. Keep model weights, generated game assets, local registries, and project tokens out of commits. Include source and license evidence when proposing a new provider or model.
4. Build the source distribution and wheel with `uv build`. The source distribution carries the examples, schemas, Unity package, and documentation. The wheel carries the Python service, browser studio, Blender-side scripts, and their license notices. Install the wheel in a fresh environment to check the console entry point before releasing it.

The Python core and Unity integration use Apache-2.0. The Blender-side scripts carry a separate GPL-3.0-or-later license. The bundled 3D viewer and its dependency licenses are recorded in [the browser notices](src/artelvyn/web/vendor-licenses/NOTICE.txt). See [Architecture](docs/architecture.md) and [Roadmap](docs/roadmap.md) for current boundaries.
