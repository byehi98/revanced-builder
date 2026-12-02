#!/usr/bin/env python3
"""Delete GitHub releases that nothing links to any more.

Every scheduled build publishes a new release whose assets are downloaded from
the README build-status table and the Obtainium catalogue.  Older releases stay
downloadable forever even though nothing points at them, which makes the
release list noisy and slow.

This script collects every release tag that is still referenced by:

* ``README.md`` (the links carried forward for apps that were not rebuilt);
* ``site/data.json`` (the newest asset per app/architecture);
* the ``update`` branch (``*-update.json`` and ``build.md`` module links).

Any release outside that set is deleted together with its git tag.  The newest
release is always kept because the next build derives its version code from it.

By default the script only prints what it would delete.  Pass ``--apply`` to
perform the deletions.  It refuses to delete anything when no references could
be found (unless ``--force`` is given), so a broken checkout or an API outage
cannot wipe the release history.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
API = "https://api.github.com"
RAW = "https://raw.githubusercontent.com"

# `.../releases/download/<tag>/<asset>` and `.../releases/tag/<tag>`.
RELEASE_REF_RE = re.compile(
    r"/releases/(?:download|tag)/([^/\s)\"'<>]+)"
)


class PruneError(Exception):
    pass


def request_json(url: str, token: str | None, method: str = "GET") -> object:
    headers = {
        "User-Agent": "rvb-prune-releases/1.0",
        "Accept": "application/vnd.github+json",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=45) as response:
            body = response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        raise PruneError(f"HTTP {error.code} from {url}") from error
    except (urllib.error.URLError, TimeoutError) as error:
        raise PruneError(f"{type(error).__name__}: {error}") from error
    return json.loads(body) if body else None


def detect_repo(explicit: str | None) -> str:
    if explicit:
        return explicit.strip().strip("/")

    env_repo = os.environ.get("GITHUB_REPOSITORY")
    if env_repo:
        return env_repo.strip().strip("/")

    try:
        remote = subprocess.check_output(
            ["git", "config", "--get", "remote.origin.url"],
            cwd=ROOT,
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        remote = ""

    match = re.search(r"github\.com[^:/]*[:/]([^/]+/[^/]+?)(?:\.git)?$", remote)
    return match.group(1) if match else ""


def fetch_releases(repo: str, token: str | None) -> list[dict]:
    releases: list[dict] = []
    page = 1
    while True:
        url = f"{API}/repos/{repo}/releases?per_page=100&page={page}"
        batch = request_json(url, token)
        if not isinstance(batch, list) or not batch:
            break
        releases.extend(release for release in batch if isinstance(release, dict))
        if len(batch) < 100:
            break
        page += 1
    return releases


def refs_in_text(text: str) -> set[str]:
    return set(RELEASE_REF_RE.findall(text))


def refs_in_file(path: Path) -> set[str]:
    if not path.is_file():
        return set()
    return refs_in_text(path.read_text(encoding="utf-8", errors="replace"))


def refs_in_site_data(path: Path) -> set[str]:
    if not path.is_file():
        return set()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        print(f"warning: cannot read {path}: {error}", file=sys.stderr)
        return set()

    refs: set[str] = set()
    for app in data.get("apps", []) if isinstance(data, dict) else []:
        if not isinstance(app, dict):
            continue
        for asset in app.get("assets") or []:
            if not isinstance(asset, dict):
                continue
            if asset.get("release"):
                refs.add(str(asset["release"]))
            if asset.get("release_url"):
                refs |= refs_in_text(str(asset["release_url"]))
            if asset.get("url"):
                refs |= refs_in_text(str(asset["url"]))
    return refs


def fetch_update_refs(repo: str, token: str | None, branch: str) -> set[str]:
    """Read the module update files from the (orphan) ``update`` branch.

    Those JSON files are the only place the module updater learns which release
    to download, so their tags must survive pruning as well.
    """

    if not branch:
        return set()

    try:
        tree = request_json(
            f"{API}/repos/{repo}/git/trees/{urllib.parse.quote(branch)}?recursive=1",
            token,
        )
    except PruneError as error:
        print(f"warning: cannot read the {branch} branch: {error}", file=sys.stderr)
        return set()

    if not isinstance(tree, dict):
        return set()

    refs: set[str] = set()
    for item in tree.get("tree") or []:
        if not isinstance(item, dict) or item.get("type") != "blob":
            continue
        path = str(item.get("path") or "")
        if path != "build.md" and not path.endswith("-update.json"):
            continue
        url = f"{RAW}/{repo}/{branch}/{urllib.parse.quote(path, safe='/')}"
        try:
            with urllib.request.urlopen(url, timeout=30) as response:
                refs |= refs_in_text(response.read().decode("utf-8", "replace"))
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as error:
            print(f"warning: cannot read {branch}:{path}: {error}", file=sys.stderr)
    return refs


def delete_release(repo: str, release: dict, token: str | None) -> None:
    release_id = release.get("id")
    tag = str(release.get("tag_name") or "")
    if not release_id:
        raise PruneError(f"release {tag or '?'} has no id")
    request_json(f"{API}/repos/{repo}/releases/{release_id}", token, method="DELETE")
    if tag:
        ref = urllib.parse.quote(f"tags/{tag}", safe="")
        try:
            request_json(f"{API}/repos/{repo}/git/refs/{ref}", token, method="DELETE")
        except PruneError as error:
            # The release is gone; a missing tag (or a tag shared with another
            # release) must not fail the whole prune.
            print(f"warning: could not delete tag {tag}: {error}", file=sys.stderr)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Delete GitHub releases that are no longer referenced by "
        "the README, the site catalogue or the module update files."
    )
    parser.add_argument("--repo", help="GitHub repository (owner/name)")
    parser.add_argument(
        "--readme",
        type=Path,
        default=ROOT / "README.md",
        help="README file with release links (default: <root>/README.md)",
    )
    parser.add_argument(
        "--site-data",
        type=Path,
        default=ROOT / "site" / "data.json",
        help="generated Obtainium catalogue (default: <root>/site/data.json)",
    )
    parser.add_argument(
        "--update-branch",
        default="update",
        help="branch with the module update JSON files (empty to disable)",
    )
    parser.add_argument(
        "--keep-tag",
        action="append",
        default=[],
        help="always keep this release tag (repeatable)",
    )
    parser.add_argument(
        "--keep-last",
        type=int,
        default=2,
        help="always keep the newest N releases (default: 2)",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="actually delete releases (default: dry run)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="delete even when no referenced releases were found",
    )
    parser.add_argument(
        "--max-delete",
        type=int,
        default=1000,
        help="refuse to delete more than this many releases (default: 1000)",
    )
    parser.add_argument(
        "--token",
        help="GitHub token (default: GH_TOKEN or GITHUB_TOKEN)",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    repo = detect_repo(args.repo)
    if not repo:
        print("error: no repository given and none could be detected", file=sys.stderr)
        return 2

    token = args.token or os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")

    releases = fetch_releases(repo, token)
    if not releases:
        print("error: the repository has no releases", file=sys.stderr)
        return 1

    referenced = set(args.keep_tag)
    readme_refs = refs_in_file(args.readme)
    site_refs = refs_in_site_data(args.site_data)
    update_refs = fetch_update_refs(repo, token, args.update_branch)
    referenced |= readme_refs | site_refs | update_refs
    referenced.discard("")

    # A missing/empty reference set almost always means a broken checkout or a
    # failed catalogue refresh, not that every release is obsolete.  Refuse to
    # mass-delete on that signal unless the caller explicitly overrides it.
    missing = []
    if not readme_refs:
        missing.append(f"no release links in {args.readme}")
    if not site_refs:
        missing.append(f"no release assets in {args.site_data}")
    if missing and not args.force:
        print(
            "error: " + "; ".join(missing) + "\n"
            "Refusing to prune without these references (pass --force to override).",
            file=sys.stderr,
        )
        return 1

    newest = [str(release.get("tag_name")) for release in releases[: max(args.keep_last, 0)]]
    referenced |= {tag for tag in newest if tag}

    to_delete = [
        release
        for release in releases
        if str(release.get("tag_name")) not in referenced
        and not release.get("draft")
    ]
    kept = len(releases) - len(to_delete)

    print(
        f"{repo}: {len(releases)} releases, {len(referenced)} referenced tags, "
        f"keeping {kept}, deleting {len(to_delete)}"
    )
    if referenced:
        print("keeping tags: " + ", ".join(sorted(referenced, key=str)))
    if to_delete:
        print("deleting tags: " + ", ".join(
            str(release.get("tag_name")) for release in to_delete
        ))

    if not to_delete:
        print("nothing to delete")
        return 0

    if not referenced and not args.force:
        print(
            "error: no referenced releases found; refusing to delete everything "
            "(pass --force to override)",
            file=sys.stderr,
        )
        return 1

    if len(to_delete) > args.max_delete:
        print(
            f"error: {len(to_delete)} releases exceed --max-delete "
            f"{args.max_delete}; raise the limit to continue",
            file=sys.stderr,
        )
        return 1

    if not args.apply:
        print("dry run: pass --apply to delete these releases")
        return 0

    failures = 0
    for release in to_delete:
        tag = str(release.get("tag_name"))
        try:
            delete_release(repo, release, token)
            print(f"deleted {tag}")
        except PruneError as error:
            failures += 1
            print(f"error: could not delete {tag}: {error}", file=sys.stderr)

    if failures:
        print(f"error: {failures} release(s) could not be deleted", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except PruneError as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(1)
