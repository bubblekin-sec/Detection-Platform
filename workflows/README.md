# Workflow library

The latest version of every skill and workflow in the Detection Platform's library (the built-in definitions, and
`coverage-eval*`, which `cli eval-coverage` saves), written here by:

```sh
cd api
uv run python -m app.cli export-workflows        # or --dir <another folder>
```

Nothing is committed or pushed automatically: review the diff, then commit.

| Path | Contents |
| --- | --- |
| `skills/<slug>.json` | A skill document, exactly as stored (format version 1, `api/workflow_engine/schema/skill-v1.schema.json`). |
| `workflows/<slug>.json` | A workflow document (`api/workflow_engine/schema/workflow-v1.schema.json`), trigger included. |
| `.platform-manifest.json` | Every file the export wrote, its sha256 and the library version it holds. |

Edit definitions in the library (`/library`), not here: a file changed by hand since the last export is reported as a
conflict and left alone (exit code 1).

To load this folder into a library (another device, or a new environment):

```sh
cd api
uv run python -m app.cli import-workflows          # says what would change; saves nothing
uv run python -m app.cli import-workflows --save   # saves the new and changed ones as new versions
```

Add slugs to take only those. Saving makes a workflow's trigger live, and the preview says which start by themselves. If
any file is refused, nothing is saved; a file the library has moved past since is left alone ("behind").
