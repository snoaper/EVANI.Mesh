"""Index a project's existing E.Mesh models for the custom tab without moving the jobs.

From the E.Mesh checkout, with backend on PYTHONPATH:
    python tools/register_models.py --jobs .evani/tmp/capability-eval/outputs/jobs
Run again to refresh the snapshot. Repeat --jobs to add other project-relative job folders.
"""
from __future__ import annotations

import argparse
import time
from pathlib import Path

from emesh.jobs import JobStore
from emesh.tab_bridge import CATALOG, TAB_DIR, _write_json, discover_project_models, model_entry, read_catalog


def register(project: Path, jobs: list[Path]) -> dict:
    project = project.resolve()
    tab = project / TAB_DIR
    roots = set(read_catalog(project).get("roots", []))
    for folder in jobs:
        folder = (project / folder).resolve()
        if not folder.is_relative_to(project) or not folder.is_dir():
            raise ValueError(f"Expected a jobs folder inside the project: {folder}")
        roots.add(folder.relative_to(project).as_posix())
    # Read the real job metadata. No changes to the main server's index or any job folder.
    tab.mkdir(parents=True, exist_ok=True)
    store = JobStore(tab)
    discover_project_models(store, project, sorted(roots))
    catalog = {"at": time.time(), "roots": sorted(roots), "models": [model_entry(m, project) for m in store.list()]}
    _write_json(tab / CATALOG, catalog)
    return catalog


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path.cwd())
    parser.add_argument("--jobs", type=Path, action="append", default=[])
    args = parser.parse_args()
    try:
        catalog = register(args.project, args.jobs)
    except ValueError as exc:
        parser.error(str(exc))
    print(f"Indexed {len(catalog['models'])} saved models for the E.Mesh tab.")


if __name__ == "__main__":
    main()
