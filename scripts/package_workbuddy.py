#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build the WorkBuddy distribution package from the portable Agent Skill.

WorkBuddy's open platform expects marketplace metadata in SKILL.md frontmatter
(display_name, display_name_en, description_zh, description_en, version,
author, optional examples). The repository root SKILL.md stays in the portable
Agent Skills format, while this script generates dist/workbuddy/ packages.

Usage:
    python scripts/package_workbuddy.py
"""
from __future__ import annotations

import json
import shutil
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL_NAME = "eimc-revit-dynamo"
# WorkBuddy derives the skill ID from SKILL.md `name`; use a new ID so the
# marketplace creates a fresh asset instead of colliding with an existing one.
WORKBUDDY_SKILL_NAME = "modular-building-revit-dynamo"

WORKBUDDY_META = {
    "display_name": "模块化建筑箱体 Revit Dynamo 生成器",
    "display_name_en": "Modular Building Box Revit Dynamo Generator",
    "description_zh": (
        "按 settings.json 生成六面模块化混凝土箱体的离线规划、BOM 与 Revit Dynamo 写入图，"
        "覆盖 30+180+30 模壳墙、预留波纹管、预留块、配筋组、模壳网，以及按各板重量自动计算重心、"
        "6 个顶面吊点布置、反力与 WLL 选型。"
    ),
    "description_en": (
        "Generate validated planning data, BOM and Revit Dynamo graphs for six-panel "
        "modular concrete boxes, including layered shell/core walls, reserved "
        "ducts, embedded blocks, rebar groups and shell meshes; also computes panel weights, "
        "center of gravity, six roof lifting points, reactions and WLL selection."
    ),
    "examples_zh": [
        "按分层模壳墙配置生成 plan.json、BOM 和 Revit 2022 的 Dynamo 写入图",
        "给顶板安装 6 个吊点，改墙板/洞口/附加质量后自动重算重心、各点反力和 WLL",
        "把 30+180+30 模壳墙改成 30+200+30，并重新校核 D01–D24 预留管余量",
    ],
    "examples_en": [
        "Generate plan.json, BOM and a Revit 2022 Dynamo graph from a layered shell/core wall settings file",
        "Install six roof lifting points and recompute center of gravity, reactions and WLL when wall panel weights change",
        "Change the wall layers to 30+200+30 and re-check reserved duct clearances",
    ],
    "version": "1.1.2",
    "author": "Renchang",
}

COPY_DIRS = ("assets", "references", "scripts")
EXCLUDE_NAMES = {"package_workbuddy.py", "__pycache__"}


def yaml_str(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def split_frontmatter(text: str) -> tuple[str, str]:
    if not text.startswith("---"):
        raise ValueError("SKILL.md 缺少 YAML frontmatter")
    parts = text.split("---", 2)
    if len(parts) != 3:
        raise ValueError("SKILL.md frontmatter 格式错误")
    return parts[1], parts[2].lstrip("\n")


def parse_name_description(frontmatter: str) -> dict[str, str]:
    result: dict[str, str] = {}
    for line in frontmatter.splitlines():
        if line.startswith("name:"):
            result["name"] = line.split(":", 1)[1].strip()
        elif line.startswith("description:"):
            result["description"] = line.split(":", 1)[1].strip()
    if not result.get("name") or not result.get("description"):
        raise ValueError("通用 SKILL.md 缺少 name 或 description")
    return result


def build_skill_md(base_fm: dict[str, str]) -> str:
    lines = ["---"]
    lines.append("name: %s" % WORKBUDDY_SKILL_NAME)
    for key in ("display_name", "display_name_en"):
        lines.append("%s: %s" % (key, yaml_str(WORKBUDDY_META[key])))
    lines.append("description: %s" % yaml_str(base_fm["description"]))
    for key in ("description_zh", "description_en"):
        lines.append("%s: %s" % (key, yaml_str(WORKBUDDY_META[key])))
    for key in ("examples_zh", "examples_en"):
        lines.append("%s:" % key)
        for item in WORKBUDDY_META[key]:
            lines.append("- %s" % yaml_str(item))
    lines.append("version: %s" % WORKBUDDY_META["version"])
    lines.append("author: %s" % yaml_str(WORKBUDDY_META["author"]))
    lines.append("---")
    return "\n".join(lines) + "\n"


def copy_tree(src: Path, dst: Path) -> None:
    for item in sorted(src.rglob("*")):
        rel = item.relative_to(src)
        if any(part in EXCLUDE_NAMES or part == "__pycache__" for part in rel.parts):
            continue
        if item.is_dir():
            continue
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(item, target)


def zip_dir(src: Path, zip_path: Path, prefix: str = "") -> None:
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for item in sorted(src.rglob("*")):
            if item.is_file():
                rel = item.relative_to(src).as_posix()
                zf.write(item, (prefix + rel) if prefix else rel)


def main() -> int:
    source_text = (ROOT / "SKILL.md").read_text(encoding="utf-8")
    frontmatter, body = split_frontmatter(source_text)
    base = parse_name_description(frontmatter)
    if base["name"] != SKILL_NAME:
        raise ValueError("name 必须为 %s，当前为 %s" % (SKILL_NAME, base["name"]))

    out_root = ROOT / "dist" / "workbuddy"
    pkg_dir = out_root / WORKBUDDY_SKILL_NAME
    if pkg_dir.exists():
        shutil.rmtree(pkg_dir)
    pkg_dir.mkdir(parents=True, exist_ok=True)

    wb_skill = build_skill_md(base) + "\n" + body
    (pkg_dir / "SKILL.md").write_text(wb_skill, encoding="utf-8", newline="\n")

    for dirname in COPY_DIRS:
        src_dir = ROOT / dirname
        if src_dir.exists():
            copy_tree(src_dir, pkg_dir / dirname)

    flat_zip = out_root / (WORKBUDDY_SKILL_NAME + "-workbuddy.zip")
    folder_zip = out_root / (WORKBUDDY_SKILL_NAME + "-workbuddy-folder.zip")
    zip_dir(pkg_dir, flat_zip, prefix="")
    zip_dir(pkg_dir, folder_zip, prefix=WORKBUDDY_SKILL_NAME + "/")

    print(json.dumps({
        "ok": True,
        "package_dir": str(pkg_dir),
        "flat_zip": str(flat_zip),
        "folder_zip": str(folder_zip),
        "files": len([p for p in pkg_dir.rglob("*") if p.is_file()]),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())