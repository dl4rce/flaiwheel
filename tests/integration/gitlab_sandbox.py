"""Disposable, loopback-only GitLab CE sandbox. Never mounts the source tree."""
import json
import os
import secrets
import socket
import ssl
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from datetime import date, timedelta

IMAGE = "gitlab/gitlab-ce:18.6.1-ce.0"


def docker(*args, stdin=None, timeout=120):
    result = subprocess.run(
        ["docker", *args], input=stdin, text=True, capture_output=True, timeout=timeout,
    )
    if result.returncode:
        raise RuntimeError(f"Docker operation {args[0]} failed (exit {result.returncode})")
    return result.stdout.strip()


class GitLabSandbox:
    def __init__(self, tls_dir=None, network=None):
        self.tls_dir = tls_dir
        self.network = network
        self.ssl_context = ssl.create_default_context(cafile=str(tls_dir / "ca.crt")) if tls_dir else None
        self.name = "flaiwheel-gitlab-it-" + uuid.uuid4().hex[:12]
        self.volumes = [self.name + suffix for suffix in ("-config", "-logs", "-data")]
        self.created_volumes = []
        self.started = False
        self.admin_token = None
        self.tokens = []
        self.base_url = None

    def start(self):
        info = json.loads(docker("info", "--format", "{{json .}}"))
        if info["MemTotal"] < 6 * 1024 ** 3:
            raise RuntimeError("GitLab integration needs at least 6 GiB Docker memory")
        # Inspect the registry before downloading: the official image uses amd64.
        docker("manifest", "inspect", IMAGE)
        docker("pull", "--platform", "linux/amd64", IMAGE, timeout=900)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.base_url = f"http://127.0.0.1:{port}"
        for volume in self.volumes:
            docker("volume", "create", "--label", f"flaiwheel.integration={self.name}", volume)
            self.created_volumes.append(volume)
        config = (
            f"external_url '{self.base_url}'; nginx['listen_port'] = 80; "
            "nginx['listen_https'] = false; letsencrypt['enable'] = false; "
            "prometheus_monitoring['enable'] = false; "
            "puma['worker_processes'] = 0; sidekiq['concurrency'] = 5; "
            "gitlab_rails['signup_enabled'] = false; "
            "gitlab_rails['usage_ping_enabled'] = false; "
            "gitlab_rails['gitlab_default_projects_features_builds'] = false; "
            "gitlab_rails['initial_root_password'] = ENV['SANDBOX_ROOT_PASSWORD'];"
        )
        extra = []
        if self.tls_dir:
            config = config.replace(f"external_url '{self.base_url}'", "external_url 'https://gitlab.test'")
            config = config.replace("nginx['listen_port'] = 80", "nginx['listen_port'] = 443")
            config = config.replace("nginx['listen_https'] = false", "nginx['listen_https'] = true")
            config += " nginx['ssl_certificate'] = '/tls/server.crt'; nginx['ssl_certificate_key'] = '/tls/server.key';"
            self.base_url = f"https://127.0.0.1:{port}"
            extra = ["--network", self.network, "--network-alias", "gitlab.test",
                     "--volume", f"{self.tls_dir.resolve()}:/tls:ro"]
        env = os.environ.copy()
        env["GITLAB_OMNIBUS_CONFIG"] = config
        env["SANDBOX_ROOT_PASSWORD"] = secrets.token_urlsafe(32)
        result = subprocess.run([
            "docker", "run", "--detach", "--name", self.name,
            "--label", f"flaiwheel.integration={self.name}",
            "--platform", "linux/amd64", "--shm-size", "256m", "--memory", "6g",
            "--publish", f"127.0.0.1:{port}:{443 if self.tls_dir else 80}", *extra,
            "--env", "GITLAB_OMNIBUS_CONFIG", "--env", "SANDBOX_ROOT_PASSWORD",
            *[arg for volume, target in zip(self.volumes, ("/etc/gitlab", "/var/log/gitlab", "/var/opt/gitlab"))
              for arg in ("--volume", f"{volume}:{target}")], IMAGE,
        ], env=env, capture_output=True, text=True, timeout=120)
        if result.returncode:
            raise RuntimeError("Unable to start disposable GitLab")
        self.started = True
        print(f"\nDisposable GitLab {self.name} at {self.base_url}; waiting for readiness", flush=True)
        deadline = time.monotonic() + 1200
        opener = self.opener()
        while time.monotonic() < deadline:
            try:
                # GitLab masks health endpoints from Docker bridge client IPs.
                with opener.open(self.base_url + "/users/sign_in", timeout=5) as response:
                    if response.status == 200:
                        break
            except (OSError, urllib.error.URLError):
                pass
            time.sleep(10)
        else:
            state = json.loads(docker("inspect", self.name))[0]["State"]
            raise RuntimeError(f"GitLab readiness timed out (running={state['Running']}, OOM={state['OOMKilled']})")
        ruby = (
            "require 'json'; u = User.find_by_username!('root'); "
            "t = u.personal_access_tokens.create!(name: 'disposable-integration-bootstrap', "
            "scopes: ['api'], expires_at: Date.today + 1); "
            "puts JSON.generate({token: t.token})"
        )
        output = docker("exec", self.name, "gitlab-rails", "runner", ruby, timeout=180)
        self.admin_token = json.loads(output.splitlines()[-1])["token"]
        print("GitLab ready; disposable API bootstrap token created", flush=True)
        return self

    def opener(self):
        return urllib.request.build_opener(urllib.request.ProxyHandler({}),
                                          urllib.request.HTTPSHandler(context=self.ssl_context))

    def api(self, method, path, body=None, token=None):
        request = urllib.request.Request(
            self.base_url + "/api/v4" + path,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"PRIVATE-TOKEN": token or self.admin_token, "Content-Type": "application/json"},
            method=method,
        )
        # Do not honor proxy settings even for the local API.
        opener = self.opener()
        try:
            with opener.open(request, timeout=60) as response:
                payload = response.read()
                return json.loads(payload) if payload else None
        except urllib.error.HTTPError as error:
            raise RuntimeError(f"GitLab API {method} {path} returned {error.code}") from None

    def repository_token(self, group_id):
        result = self.api("POST", f"/groups/{group_id}/access_tokens", {
            "name": "disposable-git-sync", "scopes": ["read_repository", "write_repository"],
            "access_level": 40, "expires_at": (date.today() + timedelta(days=1)).isoformat(),
        })
        self.tokens.append(result["token"])
        return result["token"]

    def close(self):
        if self.started:
            docker("rm", "--force", self.name)
            self.started = False
        for volume in reversed(self.created_volumes):
            docker("volume", "rm", volume)
        self.created_volumes.clear()
        self.admin_token = None
        self.tokens.clear()
