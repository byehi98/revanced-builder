#!/usr/bin/env python3
"""Helpers for the patch/CLI source providers.

A source is one of:

* ``owner/repo`` -- GitHub (the default, so existing configs keep working)
* ``GitLab:owner/repo`` -- GitLab
* ``Codeberg:owner/repo`` -- Codeberg (Forgejo/Gitea)

Keeping the provider prefix separate from the ``owner/repo`` path lets the
config tooling build the right web, API and download URLs without repeating
provider checks everywhere.
"""

from __future__ import annotations

import re

SOURCE_PREFIXES = ("GitLab:", "Codeberg:")

HOSTS = {
    "": "github.com",
    "GitLab:": "gitlab.com",
    "Codeberg:": "codeberg.org",
}
HOST_PREFIXES = {host: prefix for prefix, host in HOSTS.items()}

SOURCE_RE = re.compile(
    r"^(?:(?:GitLab|Codeberg):)?"
    r"[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*$"
)
# For header lines, where the provider is implied by the URL host.
BARE_SOURCE_RE = r"(?:(?:GitLab|Codeberg):)?[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+"
HOST_RE = r"(?:github\.com|gitlab\.com|codeberg\.org)"
HOST_CAPTURE_RE = r"(github\.com|gitlab\.com|codeberg\.org)"


def split_source(source: str) -> tuple[str, str]:
    """Return ``(prefix, owner/repo)`` for *source*."""
    source = source.strip()
    for prefix in SOURCE_PREFIXES:
        if source.startswith(prefix):
            return prefix, source[len(prefix) :]
    return "", source


def source_repo(source: str) -> str:
    """Return the ``owner/repo`` part, without a provider prefix."""
    return split_source(source)[1]


def source_host(source: str) -> str:
    """Return the web host for *source*."""
    return HOSTS[split_source(source)[0]]


def with_prefix(host: str, repo: str) -> str:
    """Add the provider prefix that belongs to *host*."""
    return HOST_PREFIXES.get(host, "") + repo


def source_url(source: str) -> str:
    """Return the repository web URL for *source*."""
    repo = source_repo(source)
    return f"https://{source_host(source)}/{repo}"


def source_author(source: str) -> str:
    """Return the lower-case owner used in build-log lookups."""
    return source_repo(source).split("/", 1)[0].lower()


def releases_api_url(source: str) -> str:
    """Return the releases API URL for *source*."""
    prefix, repo = split_source(source)
    if prefix == "GitLab:":
        return (
            "https://gitlab.com/api/v4/projects/"
            + repo.replace("/", "%2F")
            + "/releases"
        )
    if prefix == "Codeberg:":
        return f"https://codeberg.org/api/v1/repos/{repo}/releases"
    return f"https://api.github.com/repos/{repo}/releases"


def release_url(source: str, tag: str) -> str:
    """Return the human-facing release page URL for *tag*."""
    prefix, repo = split_source(source)
    if prefix == "GitLab:":
        return f"https://gitlab.com/{repo}/-/releases/{tag}"
    return f"https://{source_host(source)}/{repo}/releases/tag/{tag}"
