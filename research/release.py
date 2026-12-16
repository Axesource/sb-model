"""Files kept on a GitHub release of this repository (outside the database and outside git): list, download and
upload with replace. Needs GITHUB_TOKEN (contents: write to upload) and GITHUB_REPOSITORY, as GitHub Actions sets."""
from __future__ import annotations

import os
from pathlib import Path

import httpx

API = "https://api.github.com"
UPLOADS = "https://uploads.github.com"


class Release:
    def __init__(self, tag: str, title: str, body: str, token: str | None = None, repo: str | None = None):
        token = token or os.environ.get("GITHUB_TOKEN")
        self.repo = repo or os.environ.get("GITHUB_REPOSITORY")
        if not token or not self.repo:
            raise RuntimeError("release: GITHUB_TOKEN and GITHUB_REPOSITORY are needed")
        self.http = httpx.Client(timeout=600, follow_redirects=True, headers={
            "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "sb-model/0.1"})
        r = self.http.get(f"{API}/repos/{self.repo}/releases/tags/{tag}")
        if r.status_code == 404:
            r = self.http.post(f"{API}/repos/{self.repo}/releases",
                               json={"tag_name": tag, "name": title, "prerelease": True, "body": body})
        r.raise_for_status()
        self.id = r.json()["id"]

    def assets(self) -> dict[str, dict]:
        out, page = {}, 1
        while True:
            r = self.http.get(f"{API}/repos/{self.repo}/releases/{self.id}/assets",
                              params={"per_page": 100, "page": page})
            r.raise_for_status()
            rows = r.json()
            out.update({a["name"]: a for a in rows})
            if len(rows) < 100:
                return out
            page += 1

    def download(self, asset: dict, path: Path) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.http.stream("GET", asset["url"], headers={"Accept": "application/octet-stream"}) as r:
            r.raise_for_status()
            with open(path, "wb") as f:
                for chunk in r.iter_bytes(1 << 20):
                    f.write(chunk)
        return path

    def upload(self, path: Path, name: str | None = None, replace: bool = True) -> None:
        name = name or path.name
        if replace:
            old = self.assets().get(name)
            if old:
                self.http.delete(f"{API}/repos/{self.repo}/releases/assets/{old['id']}").raise_for_status()
        data = path.read_bytes()
        ctype = "application/gzip" if name.endswith(".gz") else "application/json"
        u = self.http.post(f"{UPLOADS}/repos/{self.repo}/releases/{self.id}/assets", params={"name": name},
                           content=data, headers={"Content-Type": ctype})
        u.raise_for_status()
        if u.json().get("size") != len(data):
            raise RuntimeError(f"release: {name} uploaded {u.json().get('size')} of {len(data)} bytes")
