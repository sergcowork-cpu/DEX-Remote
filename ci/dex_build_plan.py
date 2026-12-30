#!/usr/bin/env python3
"""Detect DEX product changes since the last successful component build."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

COMPONENTS = {
    "server": {
        "tag_prefix": "dex-server-build-",
        "artifact": "DEX-Server-Ubuntu24.04-amd64",
        "paths": ("dex-server", "ci/dex_install_ru.txt", "ci/dex_bundle.py", "ci/test_dex_relay.py", ".github/workflows/dex-release.yml"),
    },
    "windows": {
        "tag_prefix": "dex-windows-build-",
        "artifact": "DEX-Remote-Windows-x64-experimental",
        "paths": (
            "src", "flutter", "libs", "res", ".cargo",
            ".github/actions", ".github/patches", ".github/scripts",
            ".github/requirements",
            ".github/workflows/dex-windows.yml",
            ".github/workflows/dex-bridge.yml",
            ".gitmodules", "Cargo.toml", "Cargo.lock", "build.py",
            "ci/test_dex_windows_exit.ps1", "build.rs", "vcpkg.json", "Dockerfile", "README-WINDOWS.txt",
        ),
    },
}

def git(root: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-C", str(root), *args], text=True, stderr=subprocess.PIPE
    ).strip()

def api_json(url: str, token: str):
    request = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "DEX-Remote-build-planner",
        },
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.load(response)

def tag_baseline(root: Path, component: str):
    prefix = COMPONENTS[component]["tag_prefix"]
    refs = git(
        root, "for-each-ref", "--format=%(refname:short)",
        f"refs/tags/{prefix}*"
    ).splitlines()
    candidates = []
    for tag in refs:
        if git(root, "cat-file", "-t", f"refs/tags/{tag}") != "tag":
            raise ValueError(f"{tag}: build baseline must be an annotated tag")
        raw = git(root, "for-each-ref", "--format=%(contents)", f"refs/tags/{tag}")
        try:
            metadata = json.loads(raw)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{tag}: invalid build baseline metadata") from exc
        source = metadata.get("source_commit")
        run_id = metadata.get("run_id")
        attempt = metadata.get("run_attempt")
        if (
            metadata.get("schema") != 1
            or metadata.get("component") != component
            or not isinstance(source, str)
            or not re.fullmatch(r"[0-9a-f]{40}", source)
            or not isinstance(run_id, str)
            or not run_id.isdigit()
            or not isinstance(attempt, str)
            or not attempt.isdigit()
            or git(root, "rev-parse", f"{tag}^{{commit}}") != source
        ):
            raise ValueError(f"{tag}: inconsistent build baseline metadata")
        candidates.append((int(run_id), int(attempt), tag, metadata))
    if not candidates:
        return None
    _, _, tag, metadata = max(candidates, key=lambda row: (row[0], row[1]))
    return {
        "source_commit": metadata["source_commit"],
        "run_id": str(metadata["run_id"]),
        "run_attempt": str(metadata["run_attempt"]),
        "artifact": metadata.get("artifact", COMPONENTS[component]["artifact"]),
        "version": metadata.get("version", "1.2"),
        "baseline": "tag",
        "tag": tag,
        "artifact_expired": None,
    }

def actions_baseline(repo: str, branch: str, workflow_file: str, current_run: str,
                     token: str, component: str):
    """Bootstrap from an earlier successful pipeline run before the first DEX tag exists."""
    if not token:
        return None
    encoded_branch = urllib.parse.quote(branch, safe="")
    workflow = urllib.parse.quote(Path(workflow_file).name, safe="")
    base = f"https://api.github.com/repos/{repo}/actions/workflows/{workflow}/runs"
    try:
        payload = api_json(f"{base}?branch={encoded_branch}&per_page=50", token)
        for run in payload.get("workflow_runs", []):
            run_id = str(run.get("id", ""))
            source = run.get("head_sha", "")
            if (
                run_id == current_run
                or run.get("conclusion") != "success"
                or run.get("head_branch") != branch
                or not re.fullmatch(r"[0-9a-f]{40}", source)
            ):
                continue
            artifacts = api_json(
                f"https://api.github.com/repos/{repo}/actions/runs/{run_id}/artifacts?per_page=100",
                token,
            ).get("artifacts", [])
            match = next(
                (a for a in artifacts if a.get("name") == COMPONENTS[component]["artifact"]),
                None,
            )
            if match:
                return {
                    "source_commit": source,
                    "run_id": run_id,
                    "run_attempt": str(run.get("run_attempt", "1")),
                    "artifact": match["name"],
                    "baseline": "previous successful Actions run",
                    "tag": None,
                    "artifact_expired": bool(match.get("expired", False)),
                }
    except (OSError, ValueError, KeyError, urllib.error.URLError):
        # No usable API baseline means build; never skip on an API uncertainty.
        return None
    return None

def changed_paths(root: Path, base: str, head: str, paths):
    try:
        subprocess.run(
            ["git", "-C", str(root), "merge-base", "--is-ancestor", base, head],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        return git(root, "diff", "--name-only", "--no-renames", base, head, "--", *paths).splitlines()
    except (subprocess.CalledProcessError, OSError):
        return None

def make_plan(root: Path, repo: str, branch: str, workflow_file: str,
              current_run: str, force: bool, token: str):
    head = git(root, "rev-parse", "HEAD")
    result = {
        "schema": 1,
        "source_commit": head,
        "branch": branch,
        "force": force,
        "components": {},
    }
    for component, config in COMPONENTS.items():
        previous = tag_baseline(root, component)
        if previous is None:
            previous = actions_baseline(
                repo, branch, workflow_file, current_run, token, component
            )
        if force:
            paths = []
            changed = True
            reason = "forced rebuild requested"
        elif previous is None:
            paths = []
            changed = True
            reason = "no successful build baseline; initial build required"
        else:
            paths = changed_paths(
                root, previous["source_commit"], head, config["paths"]
            )
            if paths is None:
                changed = True
                reason = "baseline is not available in current Git history; build required"
                paths = []
            else:
                changed = bool(paths)
                reason = "product inputs changed" if changed else "same product inputs"
        result["components"][component] = {
            "changed": changed,
            "decision": "BUILD" if changed else "UNCHANGED",
            "reason": reason,
            "previous": previous,
            "changed_paths": paths,
        }
    return result

def next_version(tags):
    numbers = [int(m[1] or 0) for tag in tags
               if (m := re.fullmatch(r"dex-v1[.]3(?:[.]([0-9]+))?", tag))]
    return f"1.3.{max(numbers) + 1}" if numbers else "1.3"


def plan_release(plan, root, repo, token):
    items = plan["components"]
    if not any(item["changed"] for item in items.values()):
        return
    plan["version"] = next_version(git(root, "tag", "--list", "dex-v1.3*").splitlines())
    for name, item in items.items():
        if item["changed"]:
            continue
        previous = item["previous"]
        run = previous["run_id"]
        url = f"https://api.github.com/repos/{repo}/actions/runs/{run}/artifacts?per_page=100"
        try:
            available = any(a["name"] == COMPONENTS[name]["artifact"] and not a["expired"]
                            for a in api_json(url, token)["artifacts"])
        except (OSError, ValueError, KeyError) as error:
            print(f"Could not confirm {name} artifact: {error}")
            available = False
        if not available:
            item.update(changed=True, decision="BUILD", reason="previous artifact unavailable")


def write_plan_outputs(plan, output_path: Path):
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n")
    server = plan["components"]["server"]["changed"]
    windows = plan["components"]["windows"]["changed"]
    github_output = os.environ.get("GITHUB_OUTPUT")
    if github_output:
        with open(github_output, "a", encoding="utf-8") as stream:
            stream.write("version=" + plan.get("version", "") + "\n")
            stream.write(f"server_changed={str(server).lower()}\n")
            stream.write(f"windows_changed={str(windows).lower()}\n")
            stream.write(f"has_changes={str(server or windows).lower()}\n")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        lines = [
            "### DEX Remote — план сборки", "",
            f"Исходный commit: {plan['source_commit']}", "",
            "| Компонент | Решение | Причина |",
            "|---|---|---|",
        ]
        for component in ("server", "windows"):
            item = plan["components"][component]
            lines.append(f"| {component} | **{item['decision']}** | {item['reason']} |")
            previous = item["previous"]
            if previous:
                lines.append(
                    f"\nПредыдущая сборка {component}: commit {previous['source_commit']}, "
                    f"run {previous['run_id']}, артефакт {previous['artifact']}."
                )
                if previous.get("artifact_expired"):
                    lines.append("Предыдущий артефакт истёк; для повторной публикации используйте force rebuild.")
            if item["changed_paths"]:
                lines.append("\nИзменённые входные файлы:")
                lines.extend(f"- {path}" for path in item["changed_paths"])
        if not server and not windows:
            lines += ["", "**NO CHANGES:** продуктовые файлы не изменились; сборки и новые артефакты не запускаются."]
        with open(summary, "a", encoding="utf-8") as stream:
            stream.write("\n".join(lines) + "\n")

def publish(root: Path, plan_path: Path, server_result: str, windows_result: str,
            run_id: str, run_attempt: str):
    plan = json.loads(plan_path.read_text())
    head = git(root, "rev-parse", "HEAD")
    if plan.get("schema") != 1 or plan.get("source_commit") != head:
        raise ValueError("Build plan does not match checked-out source commit")
    results = {"server": server_result, "windows": windows_result}
    refs = []
    failures = []
    for component, config in COMPONENTS.items():
        item = plan["components"][component]
        if not item["changed"]:
            continue
        if results[component] != "success":
            failures.append(f"{component}: expected successful build, got {results[component]}")
            continue
        tag = f"{config['tag_prefix']}{run_id}-{run_attempt}"
        if git(root, "tag", "--list", tag):
            raise ValueError(f"Build baseline tag already exists: {tag}")
        metadata = {
            "schema": 1,
            "component": component,
            "source_commit": head,
            "artifact": config["artifact"],
            "run_id": run_id,
            "run_attempt": run_attempt,
            "version": plan.get("version"),
        }
        message = json.dumps(metadata, ensure_ascii=False, sort_keys=True)
        subprocess.run(
            ["git", "-C", str(root), "-c", "user.name=github-actions[bot]",
             "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
             "tag", "-a", tag, "-m", message, head],
            check=True,
        )
        refs.append("refs/tags/" + tag)
    if failures:
        raise ValueError("; ".join(failures))
    if refs:
        if plan.get("version"):
            tag = "dex-v" + plan["version"]
            git(root, "tag", tag, head)
            refs.append("refs/tags/" + tag)
        subprocess.run(
            ["git", "-C", str(root), "push", "--atomic", "origin", *refs],
            check=True,
        )
        print("PUBLISHED BUILD BASELINES: " + " ".join(refs), flush=True)
    elif not failures:
        print("NO CHANGES: no product builds and no baseline tags published", flush=True)

def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    plan_parser = sub.add_parser("plan")
    plan_parser.add_argument("--root", type=Path, required=True)
    plan_parser.add_argument("--repo", required=True)
    plan_parser.add_argument("--branch", required=True)
    plan_parser.add_argument("--workflow-file", default=".github/workflows/dex-release.yml")
    plan_parser.add_argument("--run-id", default="")
    plan_parser.add_argument("--force", default="false")
    plan_parser.add_argument("--output", type=Path, required=True)
    publish_parser = sub.add_parser("publish")
    publish_parser.add_argument("--root", type=Path, required=True)
    publish_parser.add_argument("--plan", type=Path, required=True)
    publish_parser.add_argument("--server-result", required=True)
    publish_parser.add_argument("--windows-result", required=True)
    publish_parser.add_argument("--run-id", required=True)
    publish_parser.add_argument("--run-attempt", required=True)
    args = parser.parse_args()
    if args.command == "plan":
        force = args.force.strip().lower() in ("1", "true", "yes", "on")
        plan = make_plan(
            args.root, args.repo, args.branch, args.workflow_file,
            args.run_id, force, os.environ.get("GH_TOKEN", ""),
        )
        plan_release(plan, args.root, args.repo, os.environ.get("GH_TOKEN", ""))
        write_plan_outputs(plan, args.output)
        print(json.dumps(plan["components"], ensure_ascii=False, indent=2))
    else:
        publish(
            args.root, args.plan, args.server_result, args.windows_result,
            args.run_id, args.run_attempt,
        )

if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as exc:
        print(f"DEX BUILD PLAN ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
