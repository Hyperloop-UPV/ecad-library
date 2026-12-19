"""Verify a board's Git dependency against a published ECAD release."""

import json
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from tools.library import RELEASE_VERSION, release_manifest

REPOSITORY = "Hyperloop-UPV/ecad-library"
REMOTE = f"https://github.com/{REPOSITORY}.git"
MANIFEST = "parts-manifest.json"


def run(*args, cwd=None):
    return subprocess.check_output(args, cwd=cwd, text=True, timeout=120).strip()


def board_pin(board, project):
    relative = (project.parent / "ecad-library").relative_to(board).as_posix()
    entry = run("git", "ls-tree", "HEAD", "--", relative, cwd=board)
    match = re.fullmatch(r"160000 commit ([a-f0-9]{40})\t.+", entry)
    if not match:
        raise ValueError(f"{relative}: expected a committed Git submodule beside {project.name}")
    config = ["git", "config", "--no-includes", "--file", ".gitmodules"]
    paths = run(*config, "--get-regexp", r"^submodule\..*\.path$", cwd=board)
    keys = [line.removesuffix(f".path {relative}") for line in paths.splitlines()
            if line.endswith(f".path {relative}")]
    if len(keys) != 1 or run(*config, "--get-all", f"{keys[0]}.url", cwd=board) != REMOTE:
        raise ValueError(f"{relative}: expected the canonical submodule URL {REMOTE}")
    return match[1]


def release_tags(commit):
    refs = run("git", "ls-remote", "--refs", "--tags", REMOTE, "refs/tags/v*")
    for line in refs.splitlines():
        sha, ref = line.split("\t")
        tag = ref.removeprefix("refs/tags/")
        if sha == commit and RELEASE_VERSION.fullmatch(tag):
            yield tag


def published_manifest(tag, commit, directory):
    release = json.loads(run("gh", "api", f"repos/{REPOSITORY}/releases/tags/{tag}"))
    if (release.get("tag_name") != tag or release.get("immutable") is not True
            or release.get("draft") is not False or release.get("prerelease") is not False):
        raise ValueError(f"{tag}: expected a published, immutable, stable release")

    path = directory / MANIFEST
    run("gh", "release", "download", tag, "--repo", REPOSITORY, "--pattern", MANIFEST,
        "--dir", directory, "--clobber")
    run("gh", "attestation", "verify", path, "--repo", REPOSITORY,
        "--signer-workflow", f"{REPOSITORY}/.github/workflows/release.yml",
        "--source-ref", "refs/heads/main", "--source-digest", commit, "--deny-self-hosted-runners")
    return path.read_bytes()


def verify_release(library, commit):
    """The board supplies only a gitlink. Fetch evidence independently of its checkout."""
    failures = []
    with TemporaryDirectory() as scratch:
        directory = Path(scratch)
        for tag in release_tags(commit):
            try:
                data = published_manifest(tag, commit, directory)
            except (subprocess.CalledProcessError, ValueError) as error:
                failures.append(f"{tag}: {error}")
                continue
            if not library.exists() or not any(library.iterdir()):
                # CI leaves submodules uninitialized. Never fetch from a PR-provided URL.
                run("git", "clone", "--depth=1", "--branch", tag, "--no-tags", REMOTE, library)
            if (not (library / ".git").exists()
                    or run("git", "rev-parse", "HEAD", cwd=library) != commit):
                raise ValueError(f"{library}: checkout differs from the board pin {commit}")
            if data != release_manifest(library, tag):
                raise ValueError(f"{tag}: catalogue or CAD files differ from the attested manifest")
            return json.loads(data)
    detail = "; ".join(failures) or "no matching release tag; draft commits cannot pass"
    raise ValueError(f"unverified library commit {commit}: {detail}")
