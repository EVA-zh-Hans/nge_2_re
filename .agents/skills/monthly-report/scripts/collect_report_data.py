"""Collect code, trans_pic, and ParaTranz stats for EVA 2 monthly reports.

Usage:
    uv run python .agents/skills/monthly-report/scripts/collect_report_data.py \
        --since 2026-09-29 --until 2026-12-01 --out temp/monthly_report_data.json
"""

from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
PIC_REPO = REPO_ROOT / "resources" / "trans_pic"
PARATRANZ_SCRIPTS = REPO_ROOT / "scripts" / "paratranz"


def _run_git(repo: Path, args: list[str]) -> str:
    return subprocess.check_output(
        ["git", "-C", str(repo), *args],
        text=True,
        stderr=subprocess.PIPE,
    ).strip()


def collect_main_repo(since: str, until: str) -> dict:
    tags_raw = _run_git(
        REPO_ROOT,
        [
            "for-each-ref",
            "--sort=-creatordate",
            "--format=%(refname:short)\t%(creatordate:short)\t%(subject)",
            "refs/tags",
        ],
    )
    tags = [line.split("\t", 2) for line in tags_raw.splitlines()[:10] if line]

    merges_raw = _run_git(
        REPO_ROOT,
        [
            "log",
            "origin/main",
            "--merges",
            f"--since={since} 00:00:00",
            f"--until={until} 23:59:59",
            "--date=short",
            "--pretty=format:%h\t%ad\t%s\t%b",
        ],
    )
    commits_raw = _run_git(
        REPO_ROOT,
        [
            "log",
            "origin/main",
            "--no-merges",
            f"--since={since} 00:00:00",
            f"--until={until} 23:59:59",
            "--date=short",
            "--pretty=format:%h\t%ad\t%an\t%s",
        ],
    )
    return {
        "recent_tags": tags,
        "merges": [line for line in merges_raw.splitlines() if line.strip()],
        "commits": [
            line.split("\t", 3) for line in commits_raw.splitlines() if line.strip()
        ],
    }


def collect_pic_repo(since: str, until: str, *, fetch: bool = True) -> dict:
    if not PIC_REPO.exists():
        return {"error": f"missing submodule directory: {PIC_REPO}"}

    if fetch:
        subprocess.run(
            ["git", "-C", str(PIC_REPO), "fetch", "origin", "main"],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    base_rev = _run_git(
        PIC_REPO,
        [
            "rev-list",
            "-n",
            "1",
            f"--before={since} 00:00:00",
            "origin/main",
        ],
    )
    head_rev = _run_git(
        PIC_REPO,
        [
            "rev-list",
            "-n",
            "1",
            f"--before={until} 23:59:59",
            "origin/main",
        ],
    )
    commits_raw = _run_git(
        PIC_REPO,
        [
            "log",
            f"{base_rev}..{head_rev}" if base_rev and head_rev else "origin/main",
            "--date=short",
            "--pretty=format:%h\t%ad\t%an\t%s",
        ],
    )

    added_by_dir: collections.Counter[str] = collections.Counter()
    modified_by_dir: collections.Counter[str] = collections.Counter()
    added_files: list[str] = []
    modified_files: list[str] = []

    if base_rev and head_rev and base_rev != head_rev:
        diff_raw = _run_git(
            PIC_REPO,
            ["diff", "--name-status", f"{base_rev}..{head_rev}", "--", "*.png"],
        )
        for line in diff_raw.splitlines():
            parts = line.split("\t")
            if len(parts) < 2:
                continue
            status, rel_path = parts[0], parts[-1]
            folder = "/".join(rel_path.split("/")[:2])
            if status.startswith("A"):
                added_by_dir[folder] += 1
                added_files.append(rel_path)
            elif status.startswith("M"):
                modified_by_dir[folder] += 1
                modified_files.append(rel_path)

    return {
        "base_rev": base_rev[:7] if base_rev else None,
        "head_rev": head_rev[:7] if head_rev else None,
        "added_png_count": len(added_files),
        "modified_png_count": len(modified_files),
        "added_by_dir": dict(added_by_dir.most_common()),
        "modified_by_dir": dict(modified_by_dir.most_common()),
        "commits": [
            line.split("\t", 3) for line in commits_raw.splitlines() if line.strip()
        ],
    }


def collect_paratranz(
    project_id: int,
    since: str,
    until: str,
    sample_per_user: int = 12,
) -> dict:
    sys.path.insert(0, str(PARATRANZ_SCRIPTS))
    import daily_changelog as dc  # type: ignore[import-not-found]

    tz = dc._local_tz()
    since_utc = dt.datetime.fromisoformat(f"{since}T00:00:00").replace(
        tzinfo=tz
    ).astimezone(dt.timezone.utc)
    until_utc = dt.datetime.fromisoformat(f"{until}T23:59:59").replace(
        tzinfo=tz
    ).astimezone(dt.timezone.utc)

    items = dc._fetch_history_between(project_id, since_utc, until_utc)
    tids = {it.get("tid") for it in items if it.get("tid") is not None}
    fields = collections.Counter(it.get("field") for it in items)

    by_user: dict[str, collections.Counter[str]] = collections.defaultdict(
        collections.Counter
    )
    edits_by_user: dict[str, list[dict]] = collections.defaultdict(list)

    for it in items:
        user = it.get("user") or {}
        nick = user.get("nickname") or user.get("username") or str(it.get("uid"))
        field = it.get("field") or "other"
        by_user[nick][field] += 1
        by_user[nick]["total"] += 1

        if field == "translation":
            old_val = (it.get("from") or "").strip()
            new_val = (it.get("to") or "").strip()
            if new_val and old_val != new_val:
                edits_by_user[nick].append(
                    {
                        "date": (it.get("createdAt") or "")[:10],
                        "original": ((it.get("target") or {}).get("original") or "").strip(),
                        "from": old_val,
                        "to": new_val,
                    }
                )

    contributors = [
        {
            "name": name,
            "translation": counts.get("translation", 0),
            "stage": counts.get("stage", 0),
            "total": counts.get("total", 0),
        }
        for name, counts in sorted(
            by_user.items(), key=lambda kv: -kv[1].get("total", 0)
        )
    ]

    samples: dict[str, list[dict]] = {}
    for name, edits in edits_by_user.items():
        step = max(1, len(edits) // max(1, sample_per_user))
        samples[name] = edits[::step][:sample_per_user]

    return {
        "project_id": project_id,
        "total_edits": len(items),
        "unique_entries": len(tids),
        "translation_ops": fields.get("translation", 0),
        "stage_ops": fields.get("stage", 0),
        "contributors": contributors,
        "sample_edits": samples,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Collect code, trans_pic, and ParaTranz stats for monthly reports."
    )
    parser.add_argument("--since", required=True, help="Start date (YYYY-MM-DD, Asia/Shanghai)")
    parser.add_argument("--until", required=True, help="End date (YYYY-MM-DD, Asia/Shanghai)")
    parser.add_argument("--project-id", type=int, default=10882, help="ParaTranz project ID")
    parser.add_argument("--no-fetch", action="store_true", help="Skip git fetch in resources/trans_pic")
    parser.add_argument("--skip-paratranz", action="store_true", help="Skip ParaTranz API fetch")
    parser.add_argument("--out", type=Path, help="Optional JSON output path")
    args = parser.parse_args()

    report = {
        "window": {"since": args.since, "until": args.until},
        "main_repo": collect_main_repo(args.since, args.until),
        "pic_repo": collect_pic_repo(args.since, args.until, fetch=not args.no_fetch),
    }
    if not args.skip_paratranz:
        report["paratranz"] = collect_paratranz(args.project_id, args.since, args.until)

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    # Print concise Markdown summary
    pic = report["pic_repo"]
    print(f"# Report Data Summary ({args.since} — {args.until})\n")
    print(f"- Main repo commits: {len(report['main_repo']['commits'])}")
    if "error" in pic:
        print(f"- Pic repo: {pic['error']}")
    else:
        print(
            f"- Pic repo ({pic['base_rev']}..{pic['head_rev']}): "
            f"+{pic['added_png_count']} added, {pic['modified_png_count']} modified PNGs"
        )
    if "paratranz" in report:
        pt = report["paratranz"]
        print(
            f"- ParaTranz #{pt['project_id']}: {pt['total_edits']} edits, "
            f"{pt['unique_entries']} unique entries "
            f"(translation={pt['translation_ops']}, stage={pt['stage_ops']})"
        )
        print("\n| 贡献者 | 译文操作 | 状态调整 | 合计 |")
        print("| --- | --- | --- | --- |")
        for row in pt["contributors"]:
            print(
                f"| {row['name']} | {row['translation']} | {row['stage']} | {row['total']} |"
            )


if __name__ == "__main__":
    main()
