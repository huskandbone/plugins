"""Builds repo.json: one Dalamud plugin list made from each plugin's own repo.json.

Each plugin keeps its own builds, download links and page. This list only gathers their entries, so a
plugin's update shows here as soon as its own repo.json has it.

Usage: python3 -I tools/build_repo_json.py   (run from the repo's root; writes repo.json)

If a plugin's list can't be read this time, its entry from the last repo.json is kept as it was, so a
plugin never drops out of the list because GitHub was slow for a moment.
"""

import json
import sys
import time
import urllib.request

SOURCES = "sources.json"
OUT = "repo.json"
NEEDED = ("InternalName", "Name", "AssemblyVersion", "DownloadLinkInstall", "DalamudApiLevel")


def fetch(url):
    # The ?t= gets past raw.githubusercontent.com's few minutes of caching.
    sep = "&" if "?" in url else "?"
    req = urllib.request.Request(f"{url}{sep}t={int(time.time())}", headers={"User-Agent": "husk-and-bone-plugins"})
    with urllib.request.urlopen(req, timeout=30) as res:
        return json.loads(res.read().decode("utf-8-sig"))


def previous():
    try:
        with open(OUT, encoding="utf-8") as f:
            return {e["InternalName"]: e for e in json.load(f)}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def main():
    with open(SOURCES, encoding="utf-8") as f:
        sources = json.load(f)
    old = previous()
    entries, problems = [], []

    for src in sources:
        name, internal = src["name"], src["internalName"]
        try:
            data = fetch(src["repoJson"])
            entry = next((e for e in data if isinstance(e, dict) and e.get("InternalName") == internal), None)
            if entry is None:
                raise ValueError(f"no entry with InternalName {internal}")
            missing = [k for k in NEEDED if not entry.get(k)]
            if missing:
                raise ValueError(f"missing {', '.join(missing)}")
            entries.append(entry)
            print(f"{name}: {entry['AssemblyVersion']}")
        except Exception as e:  # keep the last good entry rather than dropping the plugin
            problems.append(f"{name}: {e}")
            if internal in old:
                entries.append(old[internal])
                print(f"{name}: couldn't read its list ({e}); kept {old[internal].get('AssemblyVersion')}")
            else:
                print(f"{name}: couldn't read its list ({e}); not listed yet")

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
