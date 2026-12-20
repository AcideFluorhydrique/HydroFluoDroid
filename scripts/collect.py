#!/usr/bin/env python3
"""Gather the APKs listed in apps.yml into an fdroidserver repository folder.

    collect.py plan  --apps apps.yml --out plan.json [--live URL]
        Asks each source for its releases and writes the APKs to offer to
        plan.json. With --live (the published index-v2.json), also says
        whether they differ from what is published: "changed=true|false" is
        appended to $GITHUB_OUTPUT when it is set.

    collect.py fetch --apps apps.yml --plan plan.json --fdroid fdroid
        Downloads the planned APKs into fdroid/repo, checking size and,
        when the host gives one, SHA-256, then writes fdroid/metadata for
        each app found in them. Needs fdroidserver (for the app IDs).
"""

import argparse
import calendar
import fnmatch
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

import yaml

HOSTS = {
    "github": {"api": "https://api.github.com", "web": "https://github.com"},
    "codeberg": {"api": "https://codeberg.org/api/v1", "web": "https://codeberg.org"},
}
USER_AGENT = "HydroFluoDroid-collect"


def log(msg):
    print(msg, file=sys.stderr, flush=True)


def warn(msg):
    # Shown as an annotation on the workflow run.
    print(f"::warning::{msg}", flush=True)


def http_json(url, token=None):
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def as_list(v):
    if v is None:
        return []
    return [v] if isinstance(v, str) else list(v)


def load_apps(path):
    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    default_max = cfg.get("max_mb", 100)
    apps = []
    keys = set()
    for a in cfg["apps"]:
        if not re.fullmatch(r"[A-Za-z0-9-]+", a["key"]):
            sys.exit(f"apps.yml: bad key {a['key']!r}")
        if a["key"] in keys:
            sys.exit(f"apps.yml: key {a['key']!r} used twice")
        keys.add(a["key"])
        host = a.get("host", "github")
        base = dict(HOSTS.get(host, {}))
        base.update({k: a[k] for k in ("api", "web") if k in a})
        if "api" not in base:
            sys.exit(f"apps.yml: {a['key']}: unknown host {host!r}, give api and web")
        a = dict(a, host=host, **base)
        a.setdefault("keep", 1)
        a["include"] = as_list(a.get("include")) or ["*.apk"]
        a["exclude"] = as_list(a.get("exclude"))
        a.setdefault("max_mb", default_max)
        apps.append(a)
    return apps


def releases(app):
    token = os.environ.get("GH_TOKEN") if app["host"] == "github" else None
    url = f"{app['api']}/repos/{app['repo']}/releases?per_page=50&limit=50"
    out = []
    for r in http_json(url, token):
        if r.get("draft"):
            continue
        if r.get("prerelease") and not app.get("prerelease"):
            continue
        if not r["tag_name"].startswith(app.get("tag_prefix", "")):
            continue
        out.append(r)
    # Newest first; both APIs already list them so, but be explicit.
    out.sort(key=lambda r: r.get("published_at") or r.get("created_at") or "", reverse=True)
    return out


def safe(s):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", s)


def plan(apps):
    files = []
    for app in apps:
        try:
            rels = releases(app)
        except (urllib.error.URLError, OSError) as e:
            # One unreachable host must not take the other apps down with it.
            warn(f"{app['key']}: cannot list releases of {app['repo']}: {e}")
            continue
        taken = 0
        for r in rels:
            picked = []
            for asset in r.get("assets", []):
                name = asset["name"]
                if not any(fnmatch.fnmatch(name, p) for p in app["include"]):
                    continue
                if any(fnmatch.fnmatch(name, p) for p in app["exclude"]):
                    continue
                if asset["size"] > app["max_mb"] * 1024 * 1024:
                    warn(f"{app['key']}: skipping {name} ({asset['size'] >> 20} MiB > {app['max_mb']} MiB)")
                    continue
                digest = asset.get("digest") or ""
                picked.append({
                    "app": app["key"],
                    "tag": r["tag_name"],
                    "name": safe(f"{app['key']}_{r['tag_name']}_{name}"),
                    "url": asset["browser_download_url"],
                    "size": asset["size"],
                    "sha256": digest[7:] if digest.startswith("sha256:") else None,
                    # When the release was published, as an ISO 8601 time.
                    "date": r.get("published_at") or r.get("created_at"),
                })
            if not picked:
                continue
            files += picked
            taken += 1
            if taken >= app["keep"]:
                break
        if taken == 0:
            warn(f"{app['key']}: no release of {app['repo']} has a matching APK")
        else:
            log(f"{app['key']}: {taken} release(s)")
    return files


def live_files(url):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=60) as r:
            index = json.load(r)
    except (urllib.error.URLError, OSError, ValueError) as e:
        log(f"no published index at {url} ({e})")
        return None
    out = set()
    for pkg in index.get("packages", {}).values():
        for v in pkg.get("versions", {}).values():
            out.add((v["file"]["name"].lstrip("/"), v["file"]["size"]))
    return out


def cmd_plan(args):
    files = plan(load_apps(args.apps))
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(files, f, indent=1)
    total = sum(x["size"] for x in files)
    log(f"{len(files)} APKs, {total / 2**20:.0f} MiB in all")
    if total > 900 * 2**20:
        warn(f"the APKs take {total / 2**20:.0f} MiB; GitHub Pages sites are limited to 1 GB. Lower keep in apps.yml.")
    changed = True
    if args.live:
        live = live_files(args.live)
        if live is not None:
            changed = live != {(x["name"], x["size"]) for x in files}
    log(f"changed={str(changed).lower()}")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"changed={str(changed).lower()}\n")


def download(item, dest):
    req = urllib.request.Request(item["url"], headers={"User-Agent": USER_AGENT})
    h = hashlib.sha256()
    size = 0
    with urllib.request.urlopen(req, timeout=300) as r, open(dest, "wb") as f:
        while chunk := r.read(1 << 20):
            f.write(chunk)
            h.update(chunk)
            size += len(chunk)
    if size != item["size"]:
        raise RuntimeError(f"{item['name']}: got {size} bytes, expected {item['size']}")
    if item["sha256"] and h.hexdigest() != item["sha256"]:
        raise RuntimeError(f"{item['name']}: SHA-256 {h.hexdigest()} does not match {item['sha256']}")


def set_release_date(item, dest):
    """Give the file the time its release was published.

    fdroid update --use-date-from-apk takes the date an APK was added from
    its file's time; without it, every run would date every APK to the run.
    """
    date = item.get("date")
    if not date:
        return
    try:
        # "2026-12-17T15:49:00Z", or with an offset ("+08:00") on Forgejo.
        stamp = date.replace("Z", "+00:00")
        main, offset = stamp[:19], stamp[19:]
        t = calendar.timegm(time.strptime(main, "%Y-%m-%dT%H:%M:%S"))
        if offset and offset[0] in "+-":
            sign = 1 if offset[0] == "+" else -1
            hours, minutes = offset[1:].split(":")
            t -= sign * (int(hours) * 3600 + int(minutes) * 60)
    except ValueError:
        warn(f"{item['app']}: cannot read the release date {date!r}")
        return
    os.utime(dest, (t, t))


def copy_fastlane(app, dest):
    """Copy the fastlane folder of the source repository into dest."""
    path = app["fastlane"].strip("/")
    with tempfile.TemporaryDirectory() as tmp:
        cmd = ["git", "clone", "--depth", "1", "--filter=blob:none", "--sparse", "--quiet"]
        if app.get("fastlane_ref"):
            cmd += ["--branch", app["fastlane_ref"]]
        try:
            subprocess.run(cmd + [f"{app['web']}/{app['repo']}.git", tmp], check=True)
            subprocess.run(["git", "-C", tmp, "sparse-checkout", "set", path], check=True)
        except subprocess.CalledProcessError as e:
            # The listing is only missing its texts and images; the app stays.
            warn(f"{app['key']}: cannot fetch {path} from {app['repo']}: {e}")
            return
        src = os.path.join(tmp, path)
        if not os.path.isdir(src):
            warn(f"{app['key']}: no {path} in {app['repo']}")
            return
        shutil.copytree(src, dest, dirs_exist_ok=True)


def cmd_fetch(args):
    from fdroidserver.common import get_apk_id  # noqa: needs fdroidserver

    apps = {a["key"]: a for a in load_apps(args.apps)}
    with open(args.plan, encoding="utf-8") as f:
        files = json.load(f)
    repo = os.path.join(args.fdroid, "repo")
    meta = os.path.join(args.fdroid, "metadata")
    os.makedirs(repo, exist_ok=True)
    os.makedirs(meta, exist_ok=True)

    app_ids = {}  # appid -> app key
    for item in files:
        dest = os.path.join(repo, item["name"])
        log(f"downloading {item['name']} ({item['size'] >> 20} MiB)")
        try:
            download(item, dest)
            set_release_date(item, dest)
        except Exception as e:  # noqa: one bad asset must not stop the others
            warn(f"{item['app']}: {e}; left out")
            if os.path.exists(dest):
                os.remove(dest)
            continue
        appid = get_apk_id(dest)[0]
        if app_ids.setdefault(appid, item["app"]) != item["app"]:
            sys.exit(f"{appid} comes from both {app_ids[appid]} and {item['app']} in apps.yml")

    for appid, key in sorted(app_ids.items()):
        app = apps[key]
        web = f"{app['web']}/{app['repo']}"
        fields = {
            "SourceCode": web,
            "IssueTracker": f"{web}/issues",
            "Changelog": f"{web}/releases",
        }
        fields.update(app.get("metadata") or {})
        with open(os.path.join(meta, f"{appid}.yml"), "w", encoding="utf-8") as f:
            yaml.safe_dump(fields, f, allow_unicode=True, sort_keys=False)
        if app.get("fastlane"):
            copy_fastlane(app, os.path.join(meta, appid))
        log(f"{key}: {appid}")

    if not app_ids:
        sys.exit("no APK could be downloaded")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("plan")
    a.add_argument("--apps", default="apps.yml")
    a.add_argument("--out", default="plan.json")
    a.add_argument("--live")
    a = sub.add_parser("fetch")
    a.add_argument("--apps", default="apps.yml")
    a.add_argument("--plan", default="plan.json")
    a.add_argument("--fdroid", default="fdroid")
    args = p.parse_args()
    {"plan": cmd_plan, "fetch": cmd_fetch}[args.cmd](args)


if __name__ == "__main__":
    main()
