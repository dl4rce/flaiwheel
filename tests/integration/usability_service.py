"""Synthetic scale fixture for an explicitly opted-in, owned Docker service."""
from dataclasses import dataclass
import os
from pathlib import Path

from local_service import LocalService


@dataclass(frozen=True)
class ScaleFixture:
    projects: tuple[str, ...]
    project: str
    paths: tuple[str, ...]


class UsabilityService(LocalService):
    def start(self):
        if os.environ.get("FLAIWHEEL_USABILITY_E2E") != "1":
            raise RuntimeError("Scale fixture requires FLAIWHEEL_USABILITY_E2E=1")
        return super().start()

    def seed_scale(self, *, count=1000, projects=18):
        """Only generated documents enter this service's disposable docs volume."""
        names = tuple(f"usability-{index:02d}" for index in range(projects))
        for name in names:
            self.create_project(name)
        project = names[0]
        registered = self.api("GET", "/api/projects")["projects"]
        target = next(item["docs_path"] for item in registered if item["name"] == project)
        if target != f"/docs/{project}":
            raise AssertionError("Unexpected owned fixture project path")
        generated = self.root / "generated-scale"
        docs = generated / "best-practices"
        docs.mkdir(parents=True)
        paths = []
        for index in range(count):
            name = f"usability-catalog-{index:04d}.md"
            marker = f"Syntheticquartz{index:04d}"
            (docs / name).write_text(
                f"---\nid: synthetic-guide-{index:04d}\ntype: best-practice\nstatus: active\n---\n"
                f"# {marker} synthetic operating guidance\n\n"
                "## Context\nGenerated non-sensitive instructions for a disposable knowledge usability fixture.\n\n"
                f"## Rule\n{marker}: keep each task's evidence traceable and review changes before reuse.\n\n"
                "## Rationale\nSynthetic examples measure browsing behavior without using real project documents.\n"
            )
            paths.append("best-practices/" + name)
        # Copy generated fixture inputs only; no application/container files are read.
        self._docker("cp", str(generated) + "/.", self.name + ":" + target)
        result = self.api("POST", "/api/reindex", params={"project": project})
        if result.get("status") != "success" or result.get("files_indexed", 0) < count:
            raise AssertionError("Generated scale fixture did not index")
        return ScaleFixture(names, project, tuple(paths))
