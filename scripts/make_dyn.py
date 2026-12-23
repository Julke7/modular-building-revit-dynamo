#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Generate a ready-to-open Dynamo graph that embeds eimc_revit_writer.py.

Version 2022 -> JSON graph (Dynamo 2.10, three visible input nodes).
Version 2019 -> XML graph (Dynamo 1.3.3, one Code Block with three values).

Usage:
  python make_dyn.py --plan C:/work/M04/plan.json --out C:/work/M04/EIMC_M04.dyn
  python make_dyn.py --version 2019 --plan C:/work/M04/plan.json --out C:/work/M04/EIMC_M04_2019.dyn
"""
from __future__ import print_function

import argparse
import copy
import io
import json
import os
import sys
import uuid
import xml.etree.ElementTree as ET

PLAN_SCHEMA = "eimc-plan/v1"
ACTIONS = ("preview", "build", "replace", "hide", "isolate", "reset")
CODING_PLACEHOLDER = "# __EIMC_WRITER_CODE__"
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_WRITER = os.path.normpath(os.path.join(HERE, "..", "assets", "eimc_revit_writer.py"))
TEMPLATES = os.path.join(HERE, "templates")


def load_writer(path):
    with io.open(path, "r", encoding="utf-8") as handle:
        code = handle.read()
    if CODING_PLACEHOLDER in code:
        raise ValueError("writer 文件中仍含占位符")
    return code


def validate_plan_arg(plan_path, action):
    if not plan_path:
        return ""
    abs_path = os.path.abspath(plan_path)
    if not os.path.exists(abs_path):
        raise ValueError("找不到 plan.json：%s" % abs_path)
    with io.open(abs_path, "r", encoding="utf-8-sig") as handle:
        plan = json.loads(handle.read())
    if plan.get("schema") != PLAN_SCHEMA:
        raise ValueError("plan.json schema 不是 %s" % PLAN_SCHEMA)
    if plan.get("status") != "OK" or plan.get("checks", {}).get("errors"):
        raise ValueError("plan.json 不是 OK 状态；先修复 settings.json 并重跑 eimc_kernel.py")
    if action in ("hide", "isolate", "reset"):
        # visibility action may run on a stale plan; only project_id is needed
        pass
    return abs_path


def code_block_literal(action, plan_path, target):
    path_text = plan_path.replace("\\", "/") if plan_path else ""
    values = [action, path_text, target]
    escaped = []
    for item in values:
        text = str(item).replace("\\", "\\\\").replace('"', '\\"')
        escaped.append('"%s"' % text)
    return "{%s};" % ",".join(escaped)


def make_2022(plan_path, action, target, code, out_path):
    with io.open(os.path.join(TEMPLATES, "dynamo_2022.json"), "r", encoding="utf-8") as handle:
        graph = json.loads(handle.read())
    graph["Uuid"] = str(uuid.uuid4())
    graph["Name"] = "EIMC_Box_Write_2022"
    graph["Description"] = (
        "EI-MC modular box writer (Dynamo 2.10 / Revit 2022 target). "
        "Inputs: plan.json path, action, target panel. Run preview first."
    )
    nodes = graph["Nodes"]
    string_nodes = sorted(
        [n for n in nodes if n.get("NodeType") == "StringInputNode"],
        key=lambda n: n["Id"],
    )
    # Template order is preserved through View.NodeViews; map by view name to avoid UUID ordering drift.
    views = graph["View"]["NodeViews"]
    view_by_id = {v["Id"]: v for v in views}
    name_map = {"plan.json 路径": plan_path, "动作 action": action, "目标板件 target": target}
    for node in string_nodes:
        view_name = view_by_id.get(node["Id"], {}).get("Name", "")
        if view_name in name_map:
            node["InputValue"] = name_map[view_name]
    python_nodes = [n for n in nodes if n.get("NodeType") == "PythonScriptNode"]
    if len(python_nodes) != 1:
        raise ValueError("2022 模板应恰有 1 个 Python 节点")
    python_nodes[0]["Code"] = code
    graph["View"]["Dynamo"]["RunType"] = "Manual"
    graph["View"]["Dynamo"]["HasRunWithoutCrash"] = False
    with io.open(out_path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(graph, ensure_ascii=False, indent=2))
        handle.write("\n")
    # verify
    with io.open(out_path, "r", encoding="utf-8") as handle:
        check = json.loads(handle.read())
    embedded = [n for n in check["Nodes"] if n.get("NodeType") == "PythonScriptNode"][0]["Code"]
    compile(embedded, out_path + "::embedded", "exec")
    if embedded != code:
        raise ValueError("写出的 2022 图内嵌脚本与 writer 不一致")
    return check


def make_2019(plan_path, action, target, code, out_path):
    tree = ET.parse(os.path.join(TEMPLATES, "dynamo_2019.xml"))
    root = tree.getroot()
    root.set("RunType", "Manual")
    root.set("HasRunWithoutCrash", "False")
    root.set("Description", "EI-MC modular box writer (Dynamo 1.3.3 XML). Manual run. Code Block = {action, plan_path, target}.")
    elems = root.find("Elements")
    code_guid, py_guid, watch_guid = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    cb = elems.find("Dynamo.Graph.Nodes.CodeBlockNodeModel")
    cb.set("guid", code_guid)
    cb.set("CodeText", code_block_literal(action, plan_path, target))
    py_node = elems.find("PythonNodeModels.PythonNode")
    py_node.set("guid", py_guid)
    script = py_node.find("Script")
    script.text = code
    watch = elems.find("CoreNodeModels.Watch")
    watch.set("guid", watch_guid)
    conns = root.find("Connectors")
    conn_elems = list(conns)
    conn_elems[0].set("start", code_guid)
    conn_elems[0].set("end", py_guid)
    conn_elems[1].set("start", py_guid)
    conn_elems[1].set("end", watch_guid)
    note = root.find("Notes/Dynamo.Graph.Notes.NoteModel")
    note.set("guid", str(uuid.uuid4()))
    note.set(
        "text",
        "EI-MC 模块化箱体写入器（Manual）。Code Block 格式：{动作, plan.json路径, 目标板件}；"
        "动作=preview/build/replace/hide/isolate/reset。首次必须 preview；写入前先另存 RVT 工作副本。",
    )
    ET.indent(root, space="  ")
    xml_text = ET.tostring(root, encoding="unicode")
    with io.open(out_path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(xml_text)
        handle.write("\n")
    # verify
    check = ET.parse(out_path).getroot()
    embedded = check.find(".//Script").text
    compile(embedded, out_path + "::embedded", "exec")
    if embedded != code:
        raise ValueError("写出的 2019 图内嵌脚本与 writer 不一致")
    return check


def main(argv=None):
    parser = argparse.ArgumentParser(description="Generate EI-MC Dynamo writer graph")
    parser.add_argument("--version", choices=("2019", "2022"), default="2022", help="目标 Dynamo 版本模板")
    parser.add_argument("--plan", default="", help="plan.json 路径（不填则图中留空，运行时再填入）")
    parser.add_argument("--action", choices=ACTIONS, default="preview", help="默认动作")
    parser.add_argument("--target", default="P03", help="hide/isolate 的目标板件或 all")
    parser.add_argument("--out", default="", help="输出 .dyn 路径")
    parser.add_argument("--writer", default=DEFAULT_WRITER, help="eimc_revit_writer.py 路径")
    args = parser.parse_args(argv)
    try:
        plan_path = validate_plan_arg(args.plan, args.action)
        code = load_writer(args.writer)
        out_path = os.path.abspath(args.out) if args.out else os.path.abspath("EIMC_Box_Write_%s.dyn" % args.version)
        out_dir = os.path.dirname(out_path)
        if out_dir and not os.path.isdir(out_dir):
            os.makedirs(out_dir)
        if args.version == "2022":
            graph = make_2022(plan_path, args.action, args.target, code, out_path)
            nodes = len(graph["Nodes"])
            connectors = len(graph["Connectors"])
        else:
            make_2019(plan_path, args.action, args.target, code, out_path)
            nodes, connectors = 3, 2
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        print("生成 Dynamo 图失败：%s" % exc, file=sys.stderr)
        return 1
    print(
        json.dumps(
            {
                "ok": True,
                "version": args.version,
                "out": out_path,
                "plan": plan_path,
                "action": args.action,
                "target": args.target,
                "nodes": nodes,
                "connectors": connectors,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())