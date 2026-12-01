"""Provider settings survive project onboarding, updates and persistence."""
import threading
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi.testclient import TestClient

from flaiwheel.config import Config
from flaiwheel.project import ProjectConfig, merge_config
from flaiwheel.web import create_web_app


def test_gitlab_api_creation_and_token_rotation(tmp_path):
    cfg = Config(docs_path=str(tmp_path), git_repo_url="https://github.com/org/default.git", git_token="github-only")
    pc = ProjectConfig(name="gitlab", git_repo_url="https://git.company.test/group/sub/docs.git", git_provider="gitlab", git_token="old-token")
    ctx = SimpleNamespace(name="gitlab", project_config=pc, merged_config=merge_config(cfg, pc), indexer=Mock(), watcher=Mock())
    ctx.indexer.stats = {"total_chunks": 0}
    registry = Mock()
    registry.resolve.return_value = ctx
    registry.setup_new_project.return_value = ctx
    app = create_web_app(cfg, registry, threading.Lock(), Mock())
    with TestClient(app, client=("127.0.0.1", 12345)) as client:
        result = client.post("/api/projects", json={"name": "gitlab", "git_repo_url": pc.git_repo_url, "git_provider": "gitlab", "git_username": "deploy-user", "git_token": "private"})
        assert result.status_code == 200
        created = registry.setup_new_project.call_args.args[0]
        assert created.git_provider == "gitlab"
        assert created.git_username == "deploy-user"
        result = client.post("/api/projects/gitlab/config", json={"git_token": "rotated", "git_username": "deploy-user"})
        assert result.status_code == 200
        assert ctx.watcher.config.git_token == "rotated"
        assert ctx.watcher.config.git_provider == "gitlab"
        assert ctx.watcher.config is ctx.merged_config
        assert client.post("/api/projects", json={"name": "invalid", "git_provider": "unknown"}).status_code == 422


def test_project_provider_round_trip_and_redaction():
    pc = ProjectConfig(name="gitlab", git_provider="gitlab", git_username="deploy-user", git_token="secret", git_repo_url="https://git.example/group/sub/docs.git")
    restored = ProjectConfig.model_validate_json(pc.model_dump_json())
    assert restored.git_provider == "gitlab"
    assert restored.git_username == "deploy-user"
    assert restored.to_safe_dict()["git_token"] == "***set***"
