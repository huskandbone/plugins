"""Builds repo.json: one Dalamud plugin list made from each plugin's own repo.json.

Each plugin keeps its own builds, download links and page. This list gathers their entries, with one change:
every download link is pinned to the exact build the entry describes.

Why: Dalamud refuses an install when the zip's version differs from the list's ("Distributed plugin version
does not match repo version"). A plugin's own link like .../main/latest.zip or .../releases/latest/download/...
always gives the newest build, so whenever this list lags behind (GitHub runs timed workflows late), the
listed version and the download would differ. Pinned links (a commit's own copy, a release's own tag) give
the listed build, so an install always works; the next run brings the newer version as an update.

Usage: python3 -I tools/build_repo_json.py   (run from the repo's root; writes repo.json)
GITHUB_TOKEN in the environment is used for GitHub's API if it's there.

If a plugin's list can't be read or pinned this time, its entry from the last repo.json is kept as it was,
so a plugin never drops out of the list because GitHub was slow for a moment.
"""

import io
import json
import os
import re
import sys
import urllib.request
import zipfile

SOURCES = "sources.json"
OUT = "repo.json"
NEEDED = ("InternalName", "Name", "AssemblyVersion", "DownloadLinkInstall", "DalamudApiLevel")
LINKS = ("DownloadLinkInstall", "DownloadLinkUpdate", "DownloadLinkTesting")
RAW = re.compile(r"^https://raw\.githubusercontent\.com/([^/]+)/([^/]+)/([^/]+)/([^?#]+)(\?[^#]*)?$")
LATEST = re.compile(r"^https://github\.com/([^/]+)/([^/]+)/releases/latest/download/([^/?#]+)$")
SHA = re.compile(r"^[0-9a-f]{40}$")


def get(url, accept=None):
    headers = {"User-Agent": "husk-and-bone-plugins"}
    if accept:
        headers["Accept"] = accept
    if url.startswith("https://api.github.com/") and os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=60) as res:
        return res.read()


def api(path):
    return json.loads(get(f"https://api.github.com/{path}", "application/vnd.github+json"))


def head_sha(owner, repo, ref):
    if SHA.match(ref):
        return ref
    return api(f"repos/{owner}/{repo}/commits/{ref}")["sha"]


def same_version(tag, version):
    """v0.1.8 and 0.1.8.0 are the same version."""
    def norm(s):
        parts = s.strip().lstrip("vV").split(".")
        while len(parts) > 1 and parts[-1] == "0":
            parts.pop()
        return parts
    return norm(tag) == norm(version)


def pin(link, version, shas, releases_cache):
    """The same file, but from the build that `version` is. None when it can't be pinned."""
    m = RAW.match(link)
    if m:
        owner, repo, ref, path, query = m.groups()
        key = (owner.lower(), repo.lower(), ref)
        if key not in shas:
            shas[key] = head_sha(owner, repo, ref)
        return f"https://raw.githubusercontent.com/{owner}/{repo}/{shas[key]}/{path}{query or ''}"
    m = LATEST.match(link)
    if m:
        owner, repo, asset = m.groups()
        key = (owner.lower(), repo.lower())
        if key not in releases_cache:
            releases_cache[key] = api(f"repos/{owner}/{repo}/releases?per_page=30")
        for rel in releases_cache[key]:
            if rel.get("draft") or not same_version(rel.get("tag_name", ""), version):
                continue
            for a in rel.get("assets", []):
                if a.get("name") == asset:
                    return a["browser_download_url"]
        return None
    return link  # some other host: leave it as the plugin gives it


def zip_version(link, internal):
    """The AssemblyVersion in the zip's own manifest."""
    with zipfile.ZipFile(io.BytesIO(get(link))) as z:
        name = next(n for n in z.namelist() if n.rsplit("/", 1)[-1].lower() == f"{internal.lower()}.json")
        return json.loads(z.read(name).decode("utf-8-sig"))["AssemblyVersion"]


def previous():
    try:
        with open(OUT, encoding="utf-8") as f:
            return {e["InternalName"]: e for e in json.load(f)}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def read_source(src):
    """The plugin's entry as its own repo.json has it right now, read from one fixed commit."""
    m = RAW.match(src["repoJson"])
    if not m:
        raise ValueError("repoJson must be a raw.githubusercontent.com link")
    owner, repo, ref, path, _ = m.groups()
    sha = head_sha(owner, repo, ref)
    # A commit's own copy never comes out of a cache older than the commit.
    data = json.loads(get(f"https://raw.githubusercontent.com/{owner}/{repo}/{sha}/{path}").decode("utf-8-sig"))
    entry = next((e for e in data if isinstance(e, dict) and e.get("InternalName") == src["internalName"]), None)
    if entry is None:
        raise ValueError(f"no entry with InternalName {src['internalName']}")
    missing = [k for k in NEEDED if not entry.get(k)]
    if missing:
        raise ValueError(f"missing {', '.join(missing)}")
    # Links into the same repo and branch as the list are pinned to the commit the list was read from.
    return entry, {(owner.lower(), repo.lower(), ref): sha}


def main():
    with open(SOURCES, encoding="utf-8") as f:
        sources = json.load(f)
    old = previous()
    entries, problems = [], []

    for src in sources:
        name, internal = src["name"], src["internalName"]
        try:
            entry, shas = read_source(src)
            version = entry["AssemblyVersion"]
            releases = {}
            for k in LINKS:
                if entry.get(k):
                    pinned = pin(entry[k], version, shas, releases)
                    if pinned is None:
                        raise ValueError(f"no release of {version} to pin {k} to")
                    entry[k] = pinned
            # A new version is only listed once its download really is that version.
            if old.get(internal, {}).get("AssemblyVersion") != version or old[internal].get("DownloadLinkInstall") != entry["DownloadLinkInstall"]:
                got = zip_version(entry["DownloadLinkInstall"], internal)
                if got != version:
                    raise ValueError(f"the download is {got}, the list says {version}")
            entries.append(entry)
            print(f"{name}: {version}  {entry['DownloadLinkInstall']}")
        except Exception as e:  # keep the last good entry rather than dropping the plugin
            problems.append(f"{name}: {e}")
            if internal in old:
                entries.append(old[internal])
                print(f"{name}: couldn't read or pin it ({e}); kept {old[internal].get('AssemblyVersion')}")
            else:
                print(f"{name}: couldn't read or pin it ({e}); not listed yet")

    if not entries:
        print("Nothing could be read; repo.json left as it was.")
        return 1

    names = [e["InternalName"] for e in entries]
    if len(names) != len(set(names)):
        print(f"Two entries share an InternalName: {names}")
        return 1

    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        json.dump(entries, f, indent=2, ensure_ascii=False)
        f.write("\n")

    # A problem with one plugin is reported, but the others still update.
    for p in problems:
        print(f"::warning::{p}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
