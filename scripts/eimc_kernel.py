#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""EI-MC modular box geometry planner and preflight validator.

Reads a millimetre-based settings.json, validates the six-panel box,
opening positions, vertical starter-bar/duct joints, horizontal U/PBL
joints, MEP sleeves and custom embedded parts, then writes:
  - plan.json   (consumed by assets/eimc_revit_writer.py inside Dynamo)
  - bom.csv     (grouped bill of materials)
  - report.md   (human/agent-readable checks and summary)

The kernel does not import RevitAPI and never modifies a Revit model.
"""
from __future__ import print_function

import argparse
import copy
import csv
import io
import json
import math
import os
import re
import sys

SCHEMA_VERSION = 1
PLAN_SCHEMA = "eimc-plan/v1"
APP_TAG = "EIMC.SKILL"
EPS = 1e-6

PANEL_IDS = ("P01", "P02", "P03", "P04", "P05", "P06")
SLAB_PANELS = ("P01", "P02")
WALL_PANELS = ("P03", "P04", "P05", "P06")

PANEL_NAMES = {
    "P01": "底板",
    "P02": "顶板",
    "P03": "前长墙（-Y，门窗墙）",
    "P04": "后长墙（+Y，窗墙）",
    "P05": "左短墙（-X）",
    "P06": "右短墙（+X）",
}

DEFAULT_BOX = {
    "length": 5700.0,
    "width": 3900.0,
    "height": 3000.0,
    "wall": 200.0,
    "bottom": 160.0,
    "roof": 150.0,
}

DEFAULT_VERTICAL = {
    "duct_outer_d": 100.0,
    "duct_inner_d": 80.0,
    "sleeve_outer_d": 70.0,
    "sleeve_inner_d": 34.0,
    "sleeve_length": 350.0,
    "starter_bar_d": 20.0,
    "starter_bar_bottom": 0.0,
    "starter_bar_top": 320.0,
    "top_plate": [180.0, 130.0, 12.0],
    "bottom_guide": [160.0, 110.0, 12.0],
    "edge_margin": 30.0,
}

DEFAULT_HORIZONTAL = {
    "edge_offset": 150.0,
    "u_width": 80.0,
    "u_depth": 80.0,
    "steel_t": 8.0,
    "pbl_hole_d": 40.0,
    "pbl_bar_d": 16.0,
    "hole_pitch": 150.0,
    "pbl_end_offset": 100.0,
    "end_margin": 20.0,
}

DEFAULT_MEP = {
    "fit_clearance": 10.0,
    "sleeve_wall": 5.0,
    "cut_clearance": 10.0,
    "projection": 20.0,
    "edge_margin": 30.0,
}

DEFAULT_RESERVED_DUCTS = {
    "outer_d": 100.0,
    "inner_d": 80.0,
    "z0_mm": 0.0,
    "z1_mm": 2500.0,
    "cover_mm": 20.0,
    "stirrup_d_mm": 8.0,
    "min_side_clear_mm": 0.0,
}

DEFAULT_LIFTING = {
    "host": "P02",
    "count": 6,
    "layout": "auto",
    "center_mode": "com",
    "edge_margin_mm": 200.0,
    "auto_inset_mm": None,
    "spacing_min_mm": 400.0,
    "density_kg_m3": 2500.0,
    "dynamic_factor": 1.5,
    "uneven_factor": 1.25,
    "sling_angle_deg": 90.0,
    "wll_options_kg": [
        1000.0, 1500.0, 2000.0, 2500.0, 3000.0, 4000.0, 5000.0,
        6000.0, 8000.0, 10000.0, 12000.0, 15000.0, 20000.0, 25000.0, 30000.0,
    ],
    "wll_kg": None,
    "plate_mm": [180.0, 180.0, 20.0],
    "embed_depth_mm": 60.0,
    "check_clash": False,
    "points": [],
    "panel_extra_mass_kg": {},
    "note": "",
}

ALLOWED_TOP_KEYS = {
    "schema_version",
    "project_id",
    "origin_mm",
    "box_mm",
    "assembly",
    "openings",
    "edge_margin_mm",
    "clash_margin_mm",
    "vertical_defaults_mm",
    "vertical_joints",
    "horizontal_defaults_mm",
    "horizontal_joints",
    "mep_defaults_mm",
    "mep_sleeves",
    "embedded_parts",
    "duct_defaults_mm",
    "reserved_ducts",
    "reservations",
    "extra_parts",
    "rebar_groups",
    "shell_meshes",
    "lifting_points",
}

STANDARD_WARNING = (
    "DESIGN_REVIEW_REQUIRED",
    "本工具只生成几何与对位关系与吊点方案计算，不校核节点承载力、锚固长度、焊缝、"
    "吊点锚固与吊装专项设计、防火及规范符合性；所有连接件、插筋、套管、吊点与洞口"
    "尺寸必须由设计人按正式图纸、产品资料和项目规范复核。",
)


class EimcError(Exception):
    def __init__(self, code, message):
        Exception.__init__(self, message)
        self.code = code
        self.message = message


class Issues(object):
    def __init__(self):
        self.errors = []
        self.warnings = []

    def err(self, code, message):
        self.errors.append({"code": code, "message": message})

    def warn(self, code, message):
        self.warnings.append({"code": code, "message": message})


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def r3(value):
    return round(float(value) + 0.0, 3)


def is_number(value):
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and not math.isnan(float(value))
        and not math.isinf(float(value))
    )


def as_num(value, label, minimum=None, exclusive=False, code="BAD_NUMBER"):
    if not is_number(value):
        raise EimcError(code, "%s 必须是有限数字" % label)
    x = float(value)
    if minimum is not None:
        bad = x <= minimum if exclusive else x < minimum
        if bad:
            raise EimcError(
                code,
                "%s 必须%s %s" % (label, "大于" if exclusive else "不小于", minimum),
            )
    return x


def as_vec(value, label, length=None, positive=False, code="BAD_VECTOR"):
    if isinstance(value, dict):
        if set(value.keys()) != {"x", "y", "z"}:
            raise EimcError(code, "%s 必须为 [x, y, z] 或 {x, y, z}" % label)
        value = [value["x"], value["y"], value["z"]]
    if not isinstance(value, (list, tuple)):
        raise EimcError(code, "%s 必须为数组" % label)
    if length is not None and len(value) != length:
        raise EimcError(code, "%s 需要 %d 个数" % (label, length))
    out = []
    for i, item in enumerate(value):
        x = as_num(item, "%s[%d]" % (label, i), code=code)
        if positive and x <= 0:
            raise EimcError(code, "%s[%d] 必须大于 0" % (label, i))
        out.append(x)
    return out


def check_keys(mapping, allowed, label):
    if not isinstance(mapping, dict):
        raise EimcError("BAD_SECTION", "%s 必须是 JSON 对象" % label)
    extra = sorted(set(mapping.keys()) - set(allowed))
    if extra:
        raise EimcError(
            "UNKNOWN_KEY",
            "%s 含未知字段：%s（允许：%s）"
            % (label, ", ".join(extra), ", ".join(sorted(allowed))),
        )


def merge_defaults(defaults, override, label):
    check_keys(override, defaults, label)
    merged = copy.deepcopy(defaults)
    for key, value in override.items():
        if isinstance(defaults[key], list):
            merged[key] = as_vec(value, "%s.%s" % (label, key), length=len(defaults[key]))
        else:
            merged[key] = float(value)
    return merged


def add_pt(a, b):
    return [a[0] + b[0], a[1] + b[1], a[2] + b[2]]


def sub_pt(a, b):
    return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]


def mul_pt(a, k):
    return [a[0] * k, a[1] * k, a[2] * k]


def shift_pt(p, d):
    return [r3(p[0] + d[0]), r3(p[1] + d[1]), r3(p[2] + d[2])]


def pt_key(point):
    return tuple(r3(v) for v in point)


# ---------------------------------------------------------------------------
# Normalisation and legacy R6 conversion
# ---------------------------------------------------------------------------


def convert_legacy_r6(raw):
    """Convert the known EIMC R6 settings.json shape into this skill's schema."""
    box = copy.deepcopy(DEFAULT_BOX)
    if isinstance(raw.get("box_mm"), dict):
        box.update(copy.deepcopy(raw["box_mm"]))
    out = {
        "schema_version": SCHEMA_VERSION,
        "project_id": raw.get("project_id", "M04"),
        "origin_mm": raw.get("origin_mm", [0, 0, 0]),
        "box_mm": box,
        "assembly": {"joint_scheme": "long_wall_full", "panel_offsets_mm": {}},
        "openings": [],
    }
    openings = raw.get("openings_mm") or {}
    if isinstance(openings, dict):
        front_door = openings.get("front_door")
        if isinstance(front_door, list) and len(front_door) == 3:
            out["openings"].append(
                {
                    "id": "D01",
                    "type": "door",
                    "panel": "P03",
                    "u_mm": front_door[0],
                    "width_mm": front_door[1],
                    "sill_mm": 0.0,
                    "height_mm": front_door[2],
                }
            )
        front_window = openings.get("front_window")
        if isinstance(front_window, list) and len(front_window) == 4:
            out["openings"].append(
                {
                    "id": "W01",
                    "type": "window",
                    "panel": "P03",
                    "u_mm": front_window[0],
                    "width_mm": front_window[1],
                    "sill_mm": front_window[2],
                    "height_mm": front_window[3],
                }
            )
        back_window = openings.get("back_window")
        if isinstance(back_window, list) and len(back_window) == 4:
            out["openings"].append(
                {
                    "id": "W02",
                    "type": "window",
                    "panel": "P04",
                    "u_mm": back_window[0],
                    "width_mm": back_window[1],
                    "sill_mm": back_window[2],
                    "height_mm": back_window[3],
                }
            )
    vertical = raw.get("vertical_joint_mm")
    if isinstance(vertical, dict):
        vdefaults = copy.deepcopy(DEFAULT_VERTICAL)
        mapping = {
            "duct_outer_d": "duct_outer_d",
            "duct_inner_d": "duct_inner_d",
            "sleeve_outer_d": "sleeve_outer_d",
            "sleeve_inner_d": "sleeve_inner_d",
            "sleeve_length": "sleeve_length",
            "insert_d": "starter_bar_d",
        }
        for src, dst in mapping.items():
            if src in vertical:
                vdefaults[dst] = float(vertical[src])
        vdefaults["starter_bar_top"] = max(0.0, vdefaults["sleeve_length"] - 30.0)
        out["vertical_defaults_mm"] = vdefaults
        edge_x = float(vertical.get("edge_x", 150.0))
        u = -float(box.get("length", 5700.0)) / 2.0 + edge_x
        out["vertical_joints"] = [
            {"id": "VJ-01", "panel": "P03", "u_mm": round(u, 3)},
            {"id": "VJ-02", "panel": "P04", "u_mm": round(u, 3)},
        ]
    horizontal = raw.get("horizontal_joint_mm")
    if isinstance(horizontal, dict):
        hdefaults = copy.deepcopy(DEFAULT_HORIZONTAL)
        for key in hdefaults.keys():
            if key in horizontal:
                hdefaults[key] = float(horizontal[key])
        out["horizontal_defaults_mm"] = hdefaults
        out["horizontal_joints"] = [{"id": "HJ-01", "panel": "P03", "end": "max"}]
    return out


def normalize_lifting(raw_lifting):
    allowed = set(DEFAULT_LIFTING.keys()) | {"enabled"}
    if raw_lifting is None:
        out = copy.deepcopy(DEFAULT_LIFTING)
        out["enabled"] = False
        return out
    if not isinstance(raw_lifting, dict):
        raise EimcError("BAD_LIFTING_CONFIG", "lifting_points 必须是 JSON 对象")
    check_keys(raw_lifting, allowed, "lifting_points")
    enabled = raw_lifting.get("enabled", True)
    if not isinstance(enabled, bool):
        raise EimcError("BAD_LIFTING_CONFIG", "lifting_points.enabled 必须是 true/false")
    out = copy.deepcopy(DEFAULT_LIFTING)
    out["enabled"] = enabled
    if not enabled:
        return out

    host = str(raw_lifting.get("host", "P02")).strip().upper()
    if host != "P02":
        raise EimcError("BAD_LIFTING_HOST", "lifting_points.host 仅支持顶板 P02（顶面吊点）")
    out["host"] = host

    count = raw_lifting.get("count", 6)
    if isinstance(count, bool) or not is_number(count) or int(count) != count:
        raise EimcError("BAD_LIFTING_COUNT", "lifting_points.count 必须是 4–12 的偶数")
    count = int(count)
    if count < 4 or count > 12 or count % 2 != 0:
        raise EimcError("BAD_LIFTING_COUNT", "lifting_points.count 必须是 4–12 的偶数（默认 6）")
    out["count"] = count

    points_raw = raw_lifting.get("points", [])
    if not isinstance(points_raw, list):
        raise EimcError("BAD_LIFTING_POINTS", "lifting_points.points 必须是数组")
    layout_raw = raw_lifting.get("layout")
    if layout_raw is None:
        layout = "manual" if points_raw else "auto"
    else:
        layout = str(layout_raw).strip().lower()
    if layout not in ("auto", "manual"):
        raise EimcError("BAD_LIFTING_LAYOUT", "lifting_points.layout 仅支持 auto 或 manual")
    if layout == "auto" and points_raw:
        raise EimcError("BAD_LIFTING_LAYOUT", "layout=auto 时不要给 points；手工点位请设 layout=manual")
    if layout == "manual" and len(points_raw) != count:
        raise EimcError(
            "BAD_LIFTING_COUNT",
            "layout=manual 时 points 数量必须等于 count=%d，当前 %d" % (count, len(points_raw)),
        )
    out["layout"] = layout

    if layout == "manual":
        pts = []
        for idx, item in enumerate(points_raw):
            label = "lifting_points.points[%d]" % (idx + 1)
            if not isinstance(item, dict):
                raise EimcError("BAD_LIFTING_POINTS", "%s 必须是 JSON 对象" % label)
            check_keys(item, ("id", "x_mm", "y_mm", "note"), label)
            if "x_mm" not in item or "y_mm" not in item:
                raise EimcError("BAD_LIFTING_POINTS", "%s 需要 x_mm 与 y_mm" % label)
            pts.append(
                {
                    "id": item.get("id"),
                    "x_mm": as_num(item["x_mm"], label + ".x_mm"),
                    "y_mm": as_num(item["y_mm"], label + ".y_mm"),
                    "note": str(item.get("note", "")),
                }
            )
        out["points"] = pts

    center_mode = str(raw_lifting.get("center_mode", "com")).strip().lower()
    if center_mode not in ("com", "box"):
        raise EimcError("BAD_LIFTING_CONFIG", "lifting_points.center_mode 仅支持 com 或 box")
    out["center_mode"] = center_mode
    out["edge_margin_mm"] = as_num(
        raw_lifting.get("edge_margin_mm", DEFAULT_LIFTING["edge_margin_mm"]),
        "lifting_points.edge_margin_mm",
        minimum=0.0,
    )
    if raw_lifting.get("auto_inset_mm") is not None:
        out["auto_inset_mm"] = as_num(
            raw_lifting["auto_inset_mm"], "lifting_points.auto_inset_mm", minimum=0.0
        )
    out["spacing_min_mm"] = as_num(
        raw_lifting.get("spacing_min_mm", DEFAULT_LIFTING["spacing_min_mm"]),
        "lifting_points.spacing_min_mm",
        minimum=0.0,
    )
    out["density_kg_m3"] = as_num(
        raw_lifting.get("density_kg_m3", DEFAULT_LIFTING["density_kg_m3"]),
        "lifting_points.density_kg_m3",
        minimum=0.0,
        exclusive=True,
    )
    out["dynamic_factor"] = as_num(
        raw_lifting.get("dynamic_factor", DEFAULT_LIFTING["dynamic_factor"]),
        "lifting_points.dynamic_factor",
        minimum=0.9,
    )
    out["uneven_factor"] = as_num(
        raw_lifting.get("uneven_factor", DEFAULT_LIFTING["uneven_factor"]),
        "lifting_points.uneven_factor",
        minimum=0.9,
    )
    angle = as_num(
        raw_lifting.get("sling_angle_deg", DEFAULT_LIFTING["sling_angle_deg"]),
        "lifting_points.sling_angle_deg",
        minimum=0.0,
    )
    if angle < 30.0 or angle > 90.0:
        raise EimcError("BAD_LIFTING_CONFIG", "sling_angle_deg 需在 30–90° 之间（90° 为竖直起吊）")
    out["sling_angle_deg"] = angle

    options = raw_lifting.get("wll_options_kg", DEFAULT_LIFTING["wll_options_kg"])
    if not isinstance(options, list) or not options:
        raise EimcError("BAD_LIFTING_WLL", "wll_options_kg 必须是非空正数数组")
    out["wll_options_kg"] = sorted(
        as_num(v, "wll_options_kg[%d]" % i, minimum=0.0, exclusive=True)
        for i, v in enumerate(options)
    )
    if raw_lifting.get("wll_kg") is not None:
        out["wll_kg"] = as_num(
            raw_lifting["wll_kg"], "lifting_points.wll_kg", minimum=0.0, exclusive=True
        )

    plate = raw_lifting.get("plate_mm", DEFAULT_LIFTING["plate_mm"])
    if not isinstance(plate, (list, tuple)) or len(plate) != 3:
        raise EimcError("BAD_LIFTING_CONFIG", "plate_mm 需为 [长, 宽, 顶面外露厚] 三个正数")
    out["plate_mm"] = [
        as_num(v, "plate_mm[%d]" % i, minimum=0.0, exclusive=True) for i, v in enumerate(plate)
    ]
    out["embed_depth_mm"] = as_num(
        raw_lifting.get("embed_depth_mm", DEFAULT_LIFTING["embed_depth_mm"]),
        "lifting_points.embed_depth_mm",
        minimum=0.0,
    )
    check_clash = raw_lifting.get("check_clash", False)
    if not isinstance(check_clash, bool):
        raise EimcError("BAD_LIFTING_CONFIG", "lifting_points.check_clash 必须是 true/false")
    out["check_clash"] = check_clash

    extra = raw_lifting.get("panel_extra_mass_kg", {})
    if not isinstance(extra, dict):
        raise EimcError("BAD_LIFTING_CONFIG", "panel_extra_mass_kg 必须是 {板号: kg} 对象")
    check_keys(extra, PANEL_IDS, "lifting_points.panel_extra_mass_kg")
    out["panel_extra_mass_kg"] = {
        k: as_num(v, "panel_extra_mass_kg.%s" % k, minimum=0.0) for k, v in extra.items()
    }
    out["note"] = str(raw_lifting.get("note", ""))
    return out


def normalize_config(raw):
    warnings = []
    if not isinstance(raw, dict):
        raise EimcError("BAD_CONFIG", "settings.json 顶层必须是 JSON 对象")
    legacy = (
        "schema_version" not in raw
        and ("openings_mm" in raw or "vertical_joint_mm" in raw or "horizontal_joint_mm" in raw)
    )
    if legacy:
        raw = convert_legacy_r6(raw)
        warnings.append(
            (
                "LEGACY_R6_CONVERTED",
                "检测到 EIMC R6 settings.json，已自动转换门窗、V02 竖向接头与 H02 水平接头；"
                "旧包的钢筋网、吊点与荷载字段不在此技能范围内，未导入。",
            )
        )
    check_keys(raw, ALLOWED_TOP_KEYS, "settings")
    version = raw.get("schema_version", SCHEMA_VERSION)
    if version != SCHEMA_VERSION:
        raise EimcError("BAD_SCHEMA_VERSION", "schema_version 仅支持 1，收到 %r" % (version,))
    if "project_id" not in raw or "box_mm" not in raw:
        raise EimcError("MISSING_KEY", "settings 必须包含 project_id 与 box_mm")
    project_id = str(raw.get("project_id", "")).strip()
    if not re.match(r"^[A-Za-z0-9_-]{1,32}$", project_id):
        raise EimcError("BAD_PROJECT_ID", "project_id 仅允许 1–32 位 ASCII 字母、数字、_ 或 -")

    box_raw = raw.get("box_mm")
    check_keys(box_raw, set(DEFAULT_BOX.keys()) | {"wall_layers_mm"}, "box_mm")
    box = copy.deepcopy(DEFAULT_BOX)
    for key in DEFAULT_BOX:
        if key not in box_raw:
            raise EimcError("MISSING_KEY", "box_mm 缺少 %s" % key)
        box[key] = as_num(box_raw[key], "box_mm.%s" % key, minimum=0.0, exclusive=True)
    wall_layers = [box["wall"]]
    if "wall_layers_mm" in box_raw:
        raw_layers = box_raw.get("wall_layers_mm")
        if not isinstance(raw_layers, list) or len(raw_layers) < 2 or len(raw_layers) > 6:
            raise EimcError(
                "BAD_WALL_LAYERS",
                "box_mm.wall_layers_mm 必须是 2–6 个正数组成的数组（如 [30,180,30]）",
            )
        wall_layers = [
            as_num(item, "wall_layers_mm[%d]" % idx, minimum=0.0, exclusive=True, code="BAD_WALL_LAYERS")
            for idx, item in enumerate(raw_layers)
        ]
        if abs(sum(wall_layers) - box["wall"]) > 0.5:
            raise EimcError(
                "BAD_WALL_LAYERS",
                "wall_layers_mm 厚度之和 %.3f 与 box_mm.wall %.3f 不一致" % (sum(wall_layers), box["wall"]),
            )

    origin = as_vec(raw.get("origin_mm", [0.0, 0.0, 0.0]), "origin_mm", length=3)
    assembly_raw = raw.get("assembly", {})
    check_keys(assembly_raw, ("joint_scheme", "panel_offsets_mm"), "assembly")
    joint_scheme = str(assembly_raw.get("joint_scheme", "long_wall_full"))
    if joint_scheme != "long_wall_full":
        raise EimcError(
            "BAD_JOINT_SCHEME",
            "当前仅支持 joint_scheme='long_wall_full'（长墙通长、短墙内嵌）；"
            "其他接缝归属规则须扩展内核后再用。",
        )
    offsets_raw = assembly_raw.get("panel_offsets_mm", {})
    if not isinstance(offsets_raw, dict):
        raise EimcError("BAD_OFFSETS", "assembly.panel_offsets_mm 必须是 {板号: [dx,dy,dz]} 对象")
    check_keys(offsets_raw, PANEL_IDS, "assembly.panel_offsets_mm")
    offsets = {}
    for pid in PANEL_IDS:
        offsets[pid] = as_vec(offsets_raw.get(pid, [0.0, 0.0, 0.0]), "panel_offsets_mm.%s" % pid, length=3)

    edge_margin = as_num(raw.get("edge_margin_mm", 50.0), "edge_margin_mm", minimum=0.0)
    clash_margin = as_num(raw.get("clash_margin_mm", 20.0), "clash_margin_mm", minimum=0.0)

    vdef = merge_defaults(DEFAULT_VERTICAL, raw.get("vertical_defaults_mm", {}), "vertical_defaults_mm")
    hdef = merge_defaults(DEFAULT_HORIZONTAL, raw.get("horizontal_defaults_mm", {}), "horizontal_defaults_mm")
    mdef = merge_defaults(DEFAULT_MEP, raw.get("mep_defaults_mm", {}), "mep_defaults_mm")
    ddef = merge_defaults(DEFAULT_RESERVED_DUCTS, raw.get("duct_defaults_mm", {}), "duct_defaults_mm")

    for list_key in (
        "openings",
        "vertical_joints",
        "horizontal_joints",
        "mep_sleeves",
        "embedded_parts",
        "reserved_ducts",
        "reservations",
        "extra_parts",
        "rebar_groups",
        "shell_meshes",
    ):
        if not isinstance(raw.get(list_key, []), list):
            raise EimcError("BAD_LIST", "%s 必须是数组" % list_key)

    lifting = normalize_lifting(raw.get("lifting_points"))

    return (
        {
            "schema_version": SCHEMA_VERSION,
            "project_id": project_id,
            "origin": origin,
            "box": box,
            "wall_layers": wall_layers,
            "joint_scheme": joint_scheme,
            "panel_offsets": offsets,
            "edge_margin": edge_margin,
            "clash_margin": clash_margin,
            "vertical_defaults": vdef,
            "horizontal_defaults": hdef,
            "mep_defaults": mdef,
            "duct_defaults": ddef,
            "openings": copy.deepcopy(raw.get("openings", [])),
            "vertical_joints": copy.deepcopy(raw.get("vertical_joints", [])),
            "horizontal_joints": copy.deepcopy(raw.get("horizontal_joints", [])),
            "mep_sleeves": copy.deepcopy(raw.get("mep_sleeves", [])),
            "embedded_parts": copy.deepcopy(raw.get("embedded_parts", [])),
            "reserved_ducts": copy.deepcopy(raw.get("reserved_ducts", [])),
            "reservations": copy.deepcopy(raw.get("reservations", [])),
            "extra_parts": copy.deepcopy(raw.get("extra_parts", [])),
            "rebar_groups": copy.deepcopy(raw.get("rebar_groups", [])),
            "shell_meshes": copy.deepcopy(raw.get("shell_meshes", [])),
            "lifting": lifting,
            "legacy_converted": legacy,
        },
        warnings,
    )


# ---------------------------------------------------------------------------
# Box geometry
# ---------------------------------------------------------------------------


def build_geometry(cfg):
    box = cfg["box"]
    L = box["length"]
    W = box["width"]
    H = box["height"]
    t = box["wall"]
    b = box["bottom"]
    r = box["roof"]
    clear_h = H - b - r
    clear_w = W - 2.0 * t
    if clear_w < 300.0:
        raise EimcError("BOX_TOO_NARROW", "箱体净宽 W-2t=%g mm 过小（需 ≥300 mm）" % clear_w)
    if clear_h < 500.0:
        raise EimcError("BOX_TOO_LOW", "墙板净高 H-b-r=%g mm 过小（需 ≥500 mm）" % clear_h)
    if t < 50.0 or b < 50.0 or r < 50.0:
        raise EimcError("BOX_THIN", "墙厚、底板厚、顶板厚均需 ≥50 mm")
    if L <= 2.0 * cfg["edge_margin"] or W <= 2.0 * cfg["edge_margin"]:
        raise EimcError("BOX_TOO_SMALL", "箱体平面尺寸不足以留出 edge_margin_mm")

    wall_top = H - r
    zmid = (b + wall_top) / 2.0
    wall_layers = cfg.get("wall_layers") or [t]
    if len(wall_layers) >= 3 and abs(wall_layers[0] - wall_layers[-1]) <= 0.5:
        shell_t = float(wall_layers[0])
        core_w = float(sum(wall_layers[1:-1]))
    else:
        shell_t = 0.0
        core_w = float(t)
    walls = {
        "P03": {
            "panel": "P03",
            "axis": "X",
            "axis_min": -L / 2.0,
            "axis_max": L / 2.0,
            "across_center": -W / 2.0 + t / 2.0,
            "thickness": t,
            "normal": [0.0, -1.0, 0.0],
            "center": [0.0, -W / 2.0 + t / 2.0, zmid],
        },
        "P04": {
            "panel": "P04",
            "axis": "X",
            "axis_min": -L / 2.0,
            "axis_max": L / 2.0,
            "across_center": W / 2.0 - t / 2.0,
            "thickness": t,
            "normal": [0.0, 1.0, 0.0],
            "center": [0.0, W / 2.0 - t / 2.0, zmid],
        },
        "P05": {
            "panel": "P05",
            "axis": "Y",
            "axis_min": -W / 2.0 + t,
            "axis_max": W / 2.0 - t,
            "across_center": -L / 2.0 + t / 2.0,
            "thickness": t,
            "normal": [-1.0, 0.0, 0.0],
            "center": [-L / 2.0 + t / 2.0, 0.0, zmid],
        },
        "P06": {
            "panel": "P06",
            "axis": "Y",
            "axis_min": -W / 2.0 + t,
            "axis_max": W / 2.0 - t,
            "across_center": L / 2.0 - t / 2.0,
            "thickness": t,
            "normal": [1.0, 0.0, 0.0],
            "center": [L / 2.0 - t / 2.0, 0.0, zmid],
        },
    }
    panel_boxes = {
        "P01": {"lo": [-L / 2.0, -W / 2.0, 0.0], "hi": [L / 2.0, W / 2.0, b]},
        "P02": {"lo": [-L / 2.0, -W / 2.0, wall_top], "hi": [L / 2.0, W / 2.0, H]},
        "P03": {
            "lo": [-L / 2.0, -W / 2.0, b],
            "hi": [L / 2.0, -W / 2.0 + t, wall_top],
        },
        "P04": {
            "lo": [-L / 2.0, W / 2.0 - t, b],
            "hi": [L / 2.0, W / 2.0, wall_top],
        },
        "P05": {
            "lo": [-L / 2.0, -W / 2.0 + t, b],
            "hi": [-L / 2.0 + t, W / 2.0 - t, wall_top],
        },
        "P06": {
            "lo": [L / 2.0 - t, -W / 2.0 + t, b],
            "hi": [L / 2.0, W / 2.0 - t, wall_top],
        },
    }
    return {
        "L": L,
        "W": W,
        "H": H,
        "t": t,
        "b": b,
        "r": r,
        "clear_h": clear_h,
        "clear_w": clear_w,
        "wall_top": wall_top,
        "wall_base": b,
        "wall_layers": list(wall_layers),
        "shell_t": shell_t,
        "core_w": core_w,
        "walls": walls,
        "panel_boxes": panel_boxes,
    }


def wall_point(wall, u, across, z):
    if wall["axis"] == "X":
        return [u, across, z]
    return [across, u, z]


def wall_rect(wall, a0, a1, across0, across1, z0, z1):
    pts = [
        wall_point(wall, u, a, z)
        for u in (a0, a1)
        for a in (across0, across1)
        for z in (z0, z1)
    ]
    lo = [min(p[i] for p in pts) for i in range(3)]
    hi = [max(p[i] for p in pts) for i in range(3)]
    return lo, hi


def geom_bbox(geometry):
    shape = geometry["shape"]
    if shape == "box":
        return geometry["lo"][:], geometry["hi"][:]
    if shape in ("rod", "tube"):
        radius = geometry["d_mm"] / 2.0 if shape == "rod" else geometry["od_mm"] / 2.0
        p, q = geometry["p"], geometry["q"]
        lo = [min(p[i], q[i]) - radius for i in range(3)]
        hi = [max(p[i], q[i]) + radius for i in range(3)]
        return lo, hi
    if shape == "perforated_plate":
        return geometry["lo"][:], geometry["hi"][:]
    if shape == "rod_array":
        bars = geometry.get("bars", [])
        if not bars:
            raise EimcError("BAD_GEOMETRY", "rod_array 没有钢筋")
        los, his = [], []
        for bar in bars:
            r = float(bar["d_mm"]) / 2.0
            p, q = bar["p"], bar["q"]
            los.append([min(p[i], q[i]) - r for i in range(3)])
            his.append([max(p[i], q[i]) + r for i in range(3)])
        return [min(v[i] for v in los) for i in range(3)], [
            max(v[i] for v in his) for i in range(3)
        ]
    raise EimcError("BAD_GEOMETRY", "未知几何形状：%s" % shape)


def bbox_inside(inner_lo, inner_hi, outer_lo, outer_hi, tol=0.5):
    return all(
        inner_lo[i] >= outer_lo[i] - tol and inner_hi[i] <= outer_hi[i] + tol
        for i in range(3)
    )


# ---------------------------------------------------------------------------
# ID handling and element assembly
# ---------------------------------------------------------------------------


def claim_group_id(raw, prefix, index, used):
    gid = str(raw).strip() if raw is not None else ""
    if not gid:
        gid = "%s-%02d" % (prefix, index + 1)
    if len(gid) > 40 or gid in used:
        raise EimcError("DUP_ID", "构件组编号重复或过长：%s" % gid)
    used.add(gid)
    return gid


def add_element(elements, used_ids, element):
    eid = element["id"]
    if eid in used_ids:
        raise EimcError("DUP_ELEMENT_ID", "生成元素编号重复：%s" % eid)
    used_ids.add(eid)
    elements.append(element)
    return element


def wall_fit_point(wall, u, z):
    return wall_point(wall, u, wall["across_center"], z)


# ---------------------------------------------------------------------------
# Feature planners
# ---------------------------------------------------------------------------


def plan_openings(entries, cfg, geom, used, issues):
    records = []
    cuts = []
    features = []
    margin = cfg["edge_margin"]
    for idx, entry in enumerate(entries):
        label = "openings[%d]" % (idx + 1)
        try:
            if not isinstance(entry, dict):
                raise EimcError("BAD_OPENING", "必须为 JSON 对象")
            check_keys(
                entry,
                ("id", "panel", "type", "u_mm", "width_mm", "sill_mm", "height_mm", "note"),
                label,
            )
            oid = claim_group_id(entry.get("id"), "O", idx, used)
            panel = str(entry.get("panel", "")).upper()
            if panel not in WALL_PANELS:
                raise EimcError(
                    "BAD_OPENING_HOST",
                    "门窗洞口只能开在墙板 P03–P06；%s 请用 mep_sleeves 或 embedded_parts" % panel,
                )
            wall = geom["walls"][panel]
            u = as_num(entry.get("u_mm"), "u_mm")
            width = as_num(entry.get("width_mm"), "width_mm", minimum=0.0, exclusive=True)
            height = as_num(entry.get("height_mm"), "height_mm", minimum=0.0, exclusive=True)
            sill = as_num(entry.get("sill_mm", 0.0), "sill_mm", minimum=0.0)
            half = width / 2.0
            z0 = geom["wall_base"] + sill
            z1 = z0 + height
            if u - half < wall["axis_min"] + margin - EPS or u + half > wall["axis_max"] - margin + EPS:
                raise EimcError(
                    "OPENING_OUT_OF_WALL",
                    "%s 沿墙方向超出可用范围（需距板边 ≥%g mm）：u=[%g,%g]，板范围 [%g,%g]"
                    % (oid, margin, u - half, u + half, wall["axis_min"], wall["axis_max"]),
                )
            if z1 > geom["wall_top"] - margin + EPS:
                raise EimcError(
                    "OPENING_TOO_HIGH",
                    "%s 顶部 %g mm 超过墙顶可用线 %g mm（需留 ≥%g mm）"
                    % (oid, z1, geom["wall_top"] - margin, margin),
                )
            if z1 <= geom["wall_base"] + EPS:
                raise EimcError("OPENING_ZERO_HEIGHT", "%s 洞高无效" % oid)
            p0 = wall_fit_point(wall, u - half, z0)
            p1 = wall_fit_point(wall, u + half, z1)
            if abs(p1[2] - p0[2]) < EPS or abs(u + half - (u - half)) < EPS:
                raise EimcError("OPENING_DEGENERATE", "%s 洞口几何退化" % oid)
            records.append(
                {
                    "id": oid,
                    "type": str(entry.get("type", "opening")),
                    "panel": panel,
                    "u_mm": r3(u),
                    "width_mm": r3(width),
                    "sill_mm": r3(sill),
                    "height_mm": r3(height),
                    "u0_mm": r3(u - half),
                    "u1_mm": r3(u + half),
                    "z0_mm": r3(z0),
                    "z1_mm": r3(z1),
                    "note": str(entry.get("note", "")),
                }
            )
            cuts.append(
                {
                    "id": oid + "_cut",
                    "host": panel,
                    "kind": "opening",
                    "shape": "rect",
                    "p0": p0,
                    "p1": p1,
                }
            )
            features.append(
                {
                    "host": panel,
                    "group": oid,
                    "kind": "opening",
                    "label": "%s(%s)" % (oid, entry.get("type", "opening")),
                    "a0": u - half,
                    "a1": u + half,
                    "b0": z0,
                    "b1": z1,
                }
            )
        except EimcError as exc:
            issues.err("OPENING:" + exc.code, "%s: %s" % (label, exc.message))
    return records, cuts, features


def merge_entry_params(defaults, entry, metadata_keys, label):
    check_keys(entry, set(defaults.keys()) | set(metadata_keys), label)
    params = copy.deepcopy(defaults)
    for key in defaults:
        if key in entry:
            if isinstance(defaults[key], list):
                params[key] = as_vec(entry[key], key, length=len(defaults[key]))
            else:
                params[key] = as_num(entry[key], key)
    return params


def plan_vertical_joint(entry, idx, cfg, geom, used_group, used_elements, elements, features):
    label = "vertical_joints[%d]" % (idx + 1)
    meta = ("id", "panel", "u_mm", "include_plates", "allow_projection", "note")
    params = merge_entry_params(cfg["vertical_defaults"], entry, meta, label)
    gid = claim_group_id(entry.get("id"), "VJ", idx, used_group)
    panel = str(entry.get("panel", "")).upper()
    if panel not in WALL_PANELS:
        raise EimcError("BAD_VERTICAL_HOST", "竖向接头 panel 必须是 P03–P06，收到 %r" % panel)
    wall = geom["walls"][panel]
    u = as_num(entry.get("u_mm"), "u_mm")
    include_plates = bool(entry.get("include_plates", True))
    allow_projection = bool(entry.get("allow_projection", False))
    margin = as_num(params["edge_margin"], "edge_margin", minimum=0.0)

    dod = as_num(params["duct_outer_d"], "duct_outer_d", minimum=0.0, exclusive=True)
    did = as_num(params["duct_inner_d"], "duct_inner_d", minimum=0.0, exclusive=True)
    sod = as_num(params["sleeve_outer_d"], "sleeve_outer_d", minimum=0.0, exclusive=True)
    sid = as_num(params["sleeve_inner_d"], "sleeve_inner_d", minimum=0.0, exclusive=True)
    slen = as_num(params["sleeve_length"], "sleeve_length", minimum=0.0, exclusive=True)
    bd = as_num(params["starter_bar_d"], "starter_bar_d", minimum=0.0, exclusive=True)
    bbot = as_num(params["starter_bar_bottom"], "starter_bar_bottom", minimum=0.0)
    btop = as_num(params["starter_bar_top"], "starter_bar_top", minimum=0.0)
    plate = as_vec(params["top_plate"], "top_plate", length=3, positive=True)
    guide = as_vec(params["bottom_guide"], "bottom_guide", length=3, positive=True)

    if not (bd < sid < sod < did < dod):
        raise EimcError(
            "BAD_VERTICAL_NESTING",
            "%s 直径必须满足：插筋 < 套筒内径 < 套筒外径 < 波纹管内径 < 波纹管外径；当前 %g/%g/%g/%g/%g"
            % (gid, bd, sid, sod, did, dod),
        )
    if sod - sid < 1.0 - EPS:
        raise EimcError("BAD_VERTICAL_WALL", "%s 套筒壁厚不足（外径-内径 <2 mm）" % gid)
    if dod > wall["thickness"] - 20.0 + EPS:
        raise EimcError(
            "DUCT_TOO_WIDE",
            "%s 波纹管外径 %g mm 无法放入 %g mm 墙厚（两侧至少各留 10 mm）"
            % (gid, dod, wall["thickness"]),
        )
    along_half = dod / 2.0
    if include_plates:
        if plate[1] > wall["thickness"] + EPS or guide[1] > wall["thickness"] + EPS:
            raise EimcError("PLATE_TOO_WIDE", "%s 端板/导向板横向尺寸超过墙厚 %g mm" % (gid, wall["thickness"]))
        along_half = max(along_half, plate[0] / 2.0, guide[0] / 2.0)
    edge = max(20.0, margin)
    if u - along_half < wall["axis_min"] + edge - EPS or u + along_half > wall["axis_max"] - edge + EPS:
        raise EimcError(
            "VERTICAL_OUT_OF_WALL",
            "%s 位置 u=%g 超出墙板可用范围（沿墙半宽 %g，距端 ≥%g mm）"
            % (gid, u, along_half, edge),
        )
    clear_h = geom["clear_h"]
    if slen > clear_h + EPS:
        raise EimcError("SLEEVE_TOO_LONG", "%s 套筒长度 %g 超过墙板净高 %g" % (gid, slen, clear_h))
    if btop <= bbot + EPS:
        raise EimcError("BAD_BAR_RANGE", "%s starter_bar_top 必须大于 starter_bar_bottom" % gid)
    if btop > clear_h + EPS:
        if not allow_projection:
            raise EimcError(
                "BAR_ABOVE_WALL",
                "%s 插筋顶 %g mm 超过墙顶净高 %g mm；如确需穿出顶板，显式设置 allow_projection=true 并另设顶板预留"
                % (gid, btop, clear_h),
            )
        if btop > clear_h + 500.0 + EPS:
            raise EimcError("BAR_TOO_LONG", "%s 插筋外露长度超过 500 mm 上限" % gid)
        bbot = min(bbot, clear_h)
    if include_plates:
        if plate[2] + guide[2] >= clear_h - EPS:
            raise EimcError("PLATES_EXCEED_HEIGHT", "%s 顶板与导向板总厚超过墙板净高" % gid)

    z_base = geom["wall_base"]
    z_top = geom["wall_top"]
    ca = wall["across_center"]
    pt = lambda z: wall_fit_point(wall, u, z)

    add_element(
        elements,
        used_elements,
        {
            "id": gid + "_duct",
            "group": gid,
            "host": panel,
            "kind": "vertical_joint",
            "role": "duct",
            "revit_category": "specialty_equipment",
            "geometry": {
                "shape": "tube",
                "p": pt(z_base),
                "q": pt(z_top),
                "od_mm": dod,
                "id_mm": did,
            },
        },
    )
    add_element(
        elements,
        used_elements,
        {
            "id": gid + "_sleeve",
            "group": gid,
            "host": panel,
            "kind": "vertical_joint",
            "role": "sleeve",
            "revit_category": "specialty_equipment",
            "geometry": {
                "shape": "tube",
                "p": pt(z_base),
                "q": pt(z_base + slen),
                "od_mm": sod,
                "id_mm": sid,
            },
        },
    )
    add_element(
        elements,
        used_elements,
        {
            "id": gid + "_starter_bar",
            "group": gid,
            "host": panel,
            "kind": "vertical_joint",
            "role": "starter_bar",
            "revit_category": "structural_framing",
            "geometry": {
                "shape": "rod",
                "p": pt(z_base + bbot),
                "q": pt(z_base + btop),
                "d_mm": bd,
            },
        },
    )
    if include_plates:
        lo, hi = wall_rect(
            wall,
            u - plate[0] / 2.0,
            u + plate[0] / 2.0,
            ca - plate[1] / 2.0,
            ca + plate[1] / 2.0,
            z_top - plate[2],
            z_top,
        )
        add_element(
            elements,
            used_elements,
            {
                "id": gid + "_top_plate",
                "group": gid,
                "host": panel,
                "kind": "vertical_joint",
                "role": "top_plate",
                "revit_category": "structural_framing",
                "geometry": {"shape": "box", "lo": lo, "hi": hi},
            },
        )
        lo, hi = wall_rect(
            wall,
            u - guide[0] / 2.0,
            u + guide[0] / 2.0,
            ca - guide[1] / 2.0,
            ca + guide[1] / 2.0,
            z_base,
            z_base + guide[2],
        )
        add_element(
            elements,
            used_elements,
            {
                "id": gid + "_bottom_guide",
                "group": gid,
                "host": panel,
                "kind": "vertical_joint",
                "role": "bottom_guide",
                "revit_category": "structural_framing",
                "geometry": {"shape": "box", "lo": lo, "hi": hi},
            },
        )

    features.append(
        {
            "host": panel,
            "group": gid,
            "kind": "vertical_joint",
            "label": gid + "(竖向接头)",
            "a0": u - dod / 2.0,
            "a1": u + dod / 2.0,
            "b0": z_base,
            "b1": z_top,
        }
    )
    if include_plates:
        features.append(
            {
                "host": panel,
                "group": gid,
                "kind": "vertical_joint_plate",
                "label": gid + "(顶板)",
                "a0": u - plate[0] / 2.0,
                "a1": u + plate[0] / 2.0,
                "b0": z_top - plate[2],
                "b1": z_top,
            }
        )
        features.append(
            {
                "host": panel,
                "group": gid,
                "kind": "vertical_joint_guide",
                "label": gid + "(导向板)",
                "a0": u - guide[0] / 2.0,
                "a1": u + guide[0] / 2.0,
                "b0": z_base,
                "b1": z_base + guide[2],
            }
        )

    if btop > clear_h + EPS:
        issues.warn(
            "BAR_PROJECTS_THROUGH_ROOF",
            "%s 插筋高出墙顶 %g mm，会与整块顶板 P02 碰撞；必须另行设置顶板/节点避让并复核。"
            % (gid, btop - clear_h),
        )
    return {
        "id": gid,
        "panel": panel,
        "u_mm": r3(u),
        "duct_outer_d_mm": r3(dod),
        "duct_inner_d_mm": r3(did),
        "sleeve_outer_d_mm": r3(sod),
        "sleeve_inner_d_mm": r3(sid),
        "sleeve_length_mm": r3(slen),
        "starter_bar_d_mm": r3(bd),
        "starter_bar_bottom_mm": r3(bbot),
        "starter_bar_top_mm": r3(btop),
        "include_plates": include_plates,
        "projection_warning": btop > clear_h + EPS,
        "note": str(entry.get("note", "")),
    }


def plan_horizontal_joint(entry, idx, cfg, geom, used_group, used_elements, elements, features, cuts_by_host):
    label = "horizontal_joints[%d]" % (idx + 1)
    meta = ("id", "panel", "end", "z_range_mm", "note")
    params = merge_entry_params(cfg["horizontal_defaults"], entry, meta, label)
    gid = claim_group_id(entry.get("id"), "HJ", idx, used_group)
    panel = str(entry.get("panel", "")).upper()
    if panel not in WALL_PANELS:
        raise EimcError("BAD_HORIZONTAL_HOST", "水平接头 panel 必须是 P03–P06，收到 %r" % panel)
    wall = geom["walls"][panel]
    end_raw = str(entry.get("end", "max")).strip().lower()
    if end_raw in ("min", "left", "start"):
        end = "min"
        sign = -1.0
    elif end_raw in ("max", "right", "end"):
        end = "max"
        sign = 1.0
    else:
        raise EimcError("BAD_END", "end 仅支持 min/left 或 max/right，收到 %r" % end_raw)

    edge_offset = as_num(params["edge_offset"], "edge_offset", minimum=0.0, exclusive=True)
    uw = as_num(params["u_width"], "u_width", minimum=0.0, exclusive=True)
    ud = as_num(params["u_depth"], "u_depth", minimum=0.0, exclusive=True)
    st = as_num(params["steel_t"], "steel_t", minimum=0.0, exclusive=True)
    hole_d = as_num(params["pbl_hole_d"], "pbl_hole_d", minimum=0.0, exclusive=True)
    bar_d = as_num(params["pbl_bar_d"], "pbl_bar_d", minimum=0.0, exclusive=True)
    pitch = as_num(params["hole_pitch"], "hole_pitch", minimum=0.0, exclusive=True)
    end_off = as_num(params["pbl_end_offset"], "pbl_end_offset", minimum=0.0, exclusive=True)
    end_margin = as_num(params["end_margin"], "end_margin", minimum=0.0)

    if uw <= 2.0 * st + EPS or ud <= 2.0 * st + EPS:
        raise EimcError("BAD_U_SECTION", "%s U 型钢宽/深必须大于 2×壁厚 %g" % (gid, st))
    if ud > wall["thickness"] + EPS:
        raise EimcError("U_TOO_DEEP", "%s U 型钢深度 %g 超过墙厚 %g" % (gid, ud, wall["thickness"]))
    if bar_d >= hole_d - EPS:
        raise EimcError("BAD_PBL_D", "%s PBL 孔径 %g 必须大于拉杆直径 %g" % (gid, hole_d, bar_d))
    if pitch <= hole_d + 10.0 + EPS:
        raise EimcError("BAD_PITCH", "%s PBL 孔间距 %g 需大于孔径 +10 mm" % (gid, pitch))

    zr = entry.get("z_range_mm", [0.0, geom["clear_h"]])
    zr = as_vec(zr, "z_range_mm", length=2)
    z0, z1 = zr[0], zr[1]
    if z0 < -EPS or z1 > geom["clear_h"] + EPS or z1 <= z0 + EPS:
        raise EimcError(
            "BAD_Z_RANGE",
            "%s z_range_mm 必须位于 [0, %g] 且 z1>z0" % (gid, geom["clear_h"]),
        )
    if z1 - z0 < 2.0 * end_off + 10.0 - EPS:
        raise EimcError(
            "HJ_TOO_SHORT",
            "%s 竖向范围 %g mm 不足以布置 PBL 孔（上下各留 %g mm）" % (gid, z1 - z0, end_off),
        )

    if end == "min":
        u_center = wall["axis_min"] + edge_offset
    else:
        u_center = wall["axis_max"] - edge_offset
    inner_face = u_center - sign * uw / 2.0
    outer_face = u_center + sign * uw / 2.0
    a_lo = min(inner_face, outer_face)
    a_hi = max(inner_face, outer_face)
    if a_lo < wall["axis_min"] + end_margin - EPS or a_hi > wall["axis_max"] - end_margin + EPS:
        raise EimcError(
            "HORIZONTAL_OUT_OF_WALL",
            "%s U 型钢沿墙范围 [%g,%g] 超出板端允许范围（距板端 ≥%g mm）"
            % (gid, a_lo, a_hi, end_margin),
        )
    za = geom["wall_base"] + z0
    zb = geom["wall_base"] + z1
    ca = wall["across_center"]
    d_lo = ca - ud / 2.0
    d_hi = ca + ud / 2.0

    web_a = inner_face
    web_b = inner_face + sign * st
    lo, hi = wall_rect(wall, web_a, web_b, d_lo, d_hi, za, zb)
    add_element(
        elements,
        used_elements,
        {
            "id": gid + "_u_web",
            "group": gid,
            "host": panel,
            "kind": "horizontal_joint",
            "role": "u_web",
            "revit_category": "structural_framing",
            "geometry": {"shape": "box", "lo": lo, "hi": hi},
        },
    )
    flange_a0 = inner_face + sign * st
    flange_a1 = outer_face
    for suffix, f_center in (
        ("u_flange_a", d_lo + st / 2.0),
        ("u_flange_b", d_hi - st / 2.0),
    ):
        lo, hi = wall_rect(wall, flange_a0, flange_a1, f_center - st / 2.0, f_center + st / 2.0, za, zb)
        add_element(
            elements,
            used_elements,
            {
                "id": gid + "_" + suffix,
                "group": gid,
                "host": panel,
                "kind": "horizontal_joint",
                "role": "u_flange",
                "revit_category": "structural_framing",
                "geometry": {"shape": "box", "lo": lo, "hi": hi},
            },
        )

    pbl_a0 = outer_face - sign * st
    pbl_a1 = outer_face
    lo, hi = wall_rect(wall, pbl_a0, pbl_a1, d_lo, d_hi, za, zb)
    n_rows = int(math.floor((z1 - z0 - 2.0 * end_off) / pitch + 1e-9)) + 1
    if n_rows < 1:
        raise EimcError("NO_PBL_ROWS", "%s 未生成任何 PBL 孔" % gid)
    hole_centers = []
    rows = []
    for row in range(n_rows):
        z = geom["wall_base"] + z0 + end_off + row * pitch
        if z > zb - end_off + EPS:
            break
        rows.append(z)
        hole_centers.append(wall_fit_point(wall, (pbl_a0 + pbl_a1) / 2.0, z))
    add_element(
        elements,
        used_elements,
        {
            "id": gid + "_pbl",
            "group": gid,
            "host": panel,
            "kind": "horizontal_joint",
            "role": "pbl_plate",
            "revit_category": "structural_framing",
            "geometry": {
                "shape": "perforated_plate",
                "extrude_axis": wall["axis"],
                "lo": lo,
                "hi": hi,
                "hole_d_mm": hole_d,
                "holes": hole_centers,
            },
        },
    )
    for i, z in enumerate(rows):
        p = wall_fit_point(wall, flange_a0, z)
        q = wall_fit_point(wall, outer_face, z)
        add_element(
            elements,
            used_elements,
            {
                "id": "%s_tie_bar_%02d" % (gid, i + 1),
                "group": gid,
                "host": panel,
                "kind": "horizontal_joint",
                "role": "pbl_tie_bar",
                "revit_category": "structural_framing",
                "geometry": {"shape": "rod", "p": p, "q": q, "d_mm": bar_d},
            },
        )
    features.append(
        {
            "host": panel,
            "group": gid,
            "kind": "horizontal_joint",
            "label": gid + "(水平 U/PBL 接头)",
            "a0": a_lo,
            "a1": a_hi,
            "b0": za,
            "b1": zb,
        }
    )
    return {
        "id": gid,
        "panel": panel,
        "end": end,
        "u_center_mm": r3(u_center),
        "z_range_mm": [r3(z0), r3(z1)],
        "u_width_mm": r3(uw),
        "u_depth_mm": r3(ud),
        "steel_t_mm": r3(st),
        "pbl_hole_d_mm": r3(hole_d),
        "pbl_bar_d_mm": r3(bar_d),
        "hole_pitch_mm": r3(pitch),
        "pbl_hole_count": len(rows),
        "note": str(entry.get("note", "")),
    }


def plan_mep_sleeve(entry, idx, cfg, geom, used_group, used_elements, elements, cuts, features, cuts_by_host):
    label = "mep_sleeves[%d]" % (idx + 1)
    meta = (
        "id",
        "host",
        "system",
        "cut_mode",
        "u_mm",
        "sill_mm",
        "x_mm",
        "y_mm",
        "pipe_od",
        "sleeve_inner_d",
        "sleeve_outer_d",
        "cut_size",
        "length",
        "note",
    )
    params = merge_entry_params(cfg["mep_defaults"], entry, meta, label)
    gid = claim_group_id(entry.get("id"), "MS", idx, used_group)
    host = str(entry.get("host", "")).upper()
    if host not in PANEL_IDS:
        raise EimcError("BAD_MEP_HOST", "host 必须是 P01–P06，收到 %r" % host)
    pipe_od = as_num(entry.get("pipe_od"), "pipe_od", minimum=0.0, exclusive=True)
    fit_clearance = as_num(params["fit_clearance"], "fit_clearance", minimum=0.0)
    sleeve_wall = as_num(params["sleeve_wall"], "sleeve_wall", minimum=0.0, exclusive=True)
    cut_clearance = as_num(params["cut_clearance"], "cut_clearance", minimum=0.0)
    projection = as_num(params["projection"], "projection", minimum=0.0)
    edge_margin = as_num(params["edge_margin"], "edge_margin", minimum=0.0)
    si = entry.get("sleeve_inner_d")
    so = entry.get("sleeve_outer_d")
    cs = entry.get("cut_size")
    si = as_num(si, "sleeve_inner_d", minimum=0.0, exclusive=True) if si is not None else pipe_od + 2.0 * fit_clearance
    so = as_num(so, "sleeve_outer_d", minimum=0.0, exclusive=True) if so is not None else si + 2.0 * sleeve_wall
    cs = as_num(cs, "cut_size", minimum=0.0, exclusive=True) if cs is not None else so + 2.0 * cut_clearance
    if not (pipe_od < si < so):
        raise EimcError(
            "BAD_MEP_NESTING",
            "%s 直径必须满足：管外径 < 套筒内径 < 套筒外径；当前 %g/%g/%g" % (gid, pipe_od, si, so),
        )
    if so - si < 1.0 - EPS:
        raise EimcError("BAD_SLEEVE_WALL", "%s 套筒壁厚不足（外径-内径 <2 mm）" % gid)

    cut_mode = str(entry.get("cut_mode", "auto")).strip().lower()
    if cut_mode not in ("auto", "rect", "circle", "none"):
        raise EimcError("BAD_CUT_MODE", "cut_mode 仅支持 auto/rect/circle/none，收到 %r" % cut_mode)
    is_wall = host in WALL_PANELS
    if cut_mode == "auto":
        resolved_cut = "rect" if is_wall else "circle"
    else:
        resolved_cut = cut_mode
    if cut_mode == "circle" and is_wall:
        raise EimcError(
            "WALL_CIRCLE_CUT_UNSUPPORTED",
            "%s：本写入器对墙体只支持矩形原生洞口（cut_mode=rect/none）；"
            "如需真正圆洞，改用 playbook 的墙体圆洞空心剪切族流程，或先用矩形预留洞+圆套管。" % gid,
        )
    if resolved_cut != "none" and cs <= so - EPS:
        raise EimcError("BAD_CUT_SIZE", "%s cut_size %g 必须大于套筒外径 %g" % (gid, cs, so))

    if is_wall:
        wall = geom["walls"][host]
        thickness = wall["thickness"]
    else:
        base = geom["panel_boxes"][host]
        thickness = base["hi"][2] - base["lo"][2]
    length = entry.get("length")
    length = as_num(length, "length", minimum=0.0, exclusive=True) if length is not None else thickness + 2.0 * projection
    if length < thickness - EPS:
        raise EimcError("SLEEVE_TOO_SHORT", "%s 套管长度 %g 小于宿主厚度 %g" % (gid, length, thickness))
    protrusion = (length - thickness) / 2.0

    system = str(entry.get("system", ""))
    note = str(entry.get("note", ""))

    if is_wall:
        wall = geom["walls"][host]
        u = as_num(entry.get("u_mm"), "u_mm")
        sill = as_num(entry.get("sill_mm"), "sill_mm", minimum=0.0)
        zc = geom["wall_base"] + sill
        half = (cs / 2.0) if resolved_cut != "none" else so / 2.0
        if (
            u - half < wall["axis_min"] + edge_margin - EPS
            or u + half > wall["axis_max"] - edge_margin + EPS
            or zc - half < geom["wall_base"] + edge_margin - EPS
            or zc + half > geom["wall_top"] - edge_margin + EPS
        ):
            raise EimcError(
                "MEP_OUT_OF_WALL",
                "%s 超出 %s 可用范围（距板边 ≥%g mm）；u=%g，中心高=%g，half=%g"
                % (gid, host, edge_margin, u, zc, half),
            )
        center = wall_fit_point(wall, u, zc)
        normal = wall["normal"]
        p = sub_pt(center, mul_pt(normal, length / 2.0))
        q = add_pt(center, mul_pt(normal, length / 2.0))
        cut_mode_out = resolved_cut
        if resolved_cut == "rect":
            p0 = wall_point(wall, u - cs / 2.0, wall["across_center"], zc - cs / 2.0)
            p1 = wall_point(wall, u + cs / 2.0, wall["across_center"], zc + cs / 2.0)
            cuts.append(
                {
                    "id": gid + "_cut",
                    "host": host,
                    "kind": "mep_cut",
                    "shape": "rect",
                    "p0": p0,
                    "p1": p1,
                }
            )
            cuts_by_host.setdefault(host, []).append({"shape": "rect", "size": cs, "thickness": thickness})
        features.append(
            {
                "host": host,
                "group": gid,
                "kind": "mep_sleeve",
                "label": "%s(预留管线)" % gid,
                "a0": u - half,
                "a1": u + half,
                "b0": zc - half,
                "b1": zc + half,
            }
        )
        location = {"u_mm": r3(u), "sill_mm": r3(sill), "z_center_mm": r3(zc)}
    else:
        base = geom["panel_boxes"][host]
        x = as_num(entry.get("x_mm"), "x_mm")
        y = as_num(entry.get("y_mm"), "y_mm")
        half = (cs / 2.0) if resolved_cut != "none" else so / 2.0
        if (
            x - half < base["lo"][0] + edge_margin - EPS
            or x + half > base["hi"][0] - edge_margin + EPS
            or y - half < base["lo"][1] + edge_margin - EPS
            or y + half > base["hi"][1] - edge_margin + EPS
        ):
            raise EimcError(
                "MEP_OUT_OF_SLAB",
                "%s 超出 %s 可用范围（距板边 ≥%g mm）；x=%g，y=%g，half=%g"
                % (gid, host, edge_margin, x, y, half),
            )
        z0, z1 = base["lo"][2], base["hi"][2]
        zmid = (z0 + z1) / 2.0
        p = [x, y, zmid - length / 2.0]
        q = [x, y, zmid + length / 2.0]
        cut_mode_out = resolved_cut
        if resolved_cut == "circle":
            cuts.append(
                {
                    "id": gid + "_cut",
                    "host": host,
                    "kind": "mep_cut",
                    "shape": "circle",
                    "center": [x, y, z0],
                    "diameter_mm": cs,
                }
            )
            cuts_by_host.setdefault(host, []).append({"shape": "circle", "size": cs, "thickness": thickness})
        elif resolved_cut == "rect":
            cuts.append(
                {
                    "id": gid + "_cut",
                    "host": host,
                    "kind": "mep_cut",
                    "shape": "rect",
                    "lo": [x - cs / 2.0, y - cs / 2.0, z0],
                    "hi": [x + cs / 2.0, y + cs / 2.0, z0],
                }
            )
            cuts_by_host.setdefault(host, []).append({"shape": "rect", "size": cs, "thickness": thickness})
        features.append(
            {
                "host": host,
                "group": gid,
                "kind": "mep_sleeve",
                "label": "%s(预留管线)" % gid,
                "a0": x - half,
                "a1": x + half,
                "b0": y - half,
                "b1": y + half,
            }
        )
        location = {"x_mm": r3(x), "y_mm": r3(y), "z_center_mm": r3(zmid)}

    add_element(
        elements,
        used_elements,
        {
            "id": gid + "_sleeve",
            "group": gid,
            "host": host,
            "kind": "mep_sleeve",
            "role": "mep_sleeve",
            "revit_category": "specialty_equipment",
            "geometry": {
                "shape": "tube",
                "p": p,
                "q": q,
                "od_mm": so,
                "id_mm": si,
            },
        },
    )
    if protrusion > 100.0 + EPS:
        cuts_by_host["_warnings"].append(
            "%s 套管两端各外露 %g mm（>100 mm），请确认是否与建筑面层/吊顶冲突。" % (gid, protrusion)
        )
    record = {
        "id": gid,
        "host": host,
        "system": system,
        "pipe_od_mm": r3(pipe_od),
        "sleeve_inner_d_mm": r3(si),
        "sleeve_outer_d_mm": r3(so),
        "cut_size_mm": r3(cs) if cut_mode_out != "none" else None,
        "cut_mode": cut_mode_out,
        "length_mm": r3(length),
        "protrusion_each_side_mm": r3(protrusion),
        "location": location,
        "note": note,
    }
    return record


def plan_embedded_part(entry, idx, cfg, geom, used_group, used_elements, elements, features):
    label = "embedded_parts[%d]" % (idx + 1)
    allowed = (
        "id",
        "host",
        "shape",
        "category",
        "validate_fit",
        "check_clash",
        "lo_mm",
        "hi_mm",
        "p_mm",
        "q_mm",
        "d_mm",
        "od_mm",
        "id_mm",
        "note",
    )
    check_keys(entry, allowed, label)
    gid = claim_group_id(entry.get("id"), "EP", idx, used_group)
    shape = str(entry.get("shape", "")).strip().lower()
    host_raw = entry.get("host")
    host = str(host_raw).strip().upper() if host_raw not in (None, "") else None
    if host is not None and host not in PANEL_IDS:
        raise EimcError("BAD_EMBED_HOST", "host 必须为空或 P01–P06，收到 %r" % host_raw)
    cat_raw = entry.get("category", "specialty_equipment")
    cat_map = {
        "connection": "structural_framing",
        "structural": "structural_framing",
        "structural_framing": "structural_framing",
        "mep": "specialty_equipment",
        "specialty": "specialty_equipment",
        "other": "specialty_equipment",
        "specialty_equipment": "specialty_equipment",
    }
    if cat_raw not in cat_map:
        raise EimcError(
            "BAD_CATEGORY",
            "category 仅支持 connection/structural_framing 或 mep/other/specialty_equipment",
        )
    revit_category = cat_map[cat_raw]

    if shape == "box":
        if "lo_mm" not in entry or "hi_mm" not in entry:
            raise EimcError("BAD_EMBED_GEOMETRY", "box 需要 lo_mm 与 hi_mm")
        lo = as_vec(entry["lo_mm"], "lo_mm", length=3)
        hi = as_vec(entry["hi_mm"], "hi_mm", length=3)
        if any(hi[i] <= lo[i] + EPS for i in range(3)):
            raise EimcError("BAD_EMBED_GEOMETRY", "box 的 hi_mm 必须逐轴大于 lo_mm")
        geometry = {"shape": "box", "lo": lo, "hi": hi}
    elif shape == "rod":
        if "p_mm" not in entry or "q_mm" not in entry or "d_mm" not in entry:
            raise EimcError("BAD_EMBED_GEOMETRY", "rod 需要 p_mm、q_mm、d_mm")
        p = as_vec(entry["p_mm"], "p_mm", length=3)
        q = as_vec(entry["q_mm"], "q_mm", length=3)
        if abs(p[0] - q[0]) + abs(p[1] - q[1]) + abs(p[2] - q[2]) < EPS:
            raise EimcError("BAD_EMBED_GEOMETRY", "rod 的 p_mm 与 q_mm 不能重合")
        d = as_num(entry["d_mm"], "d_mm", minimum=0.0, exclusive=True)
        geometry = {"shape": "rod", "p": p, "q": q, "d_mm": d}
    elif shape == "tube":
        if any(k not in entry for k in ("p_mm", "q_mm", "od_mm", "id_mm")):
            raise EimcError("BAD_EMBED_GEOMETRY", "tube 需要 p_mm、q_mm、od_mm、id_mm")
        p = as_vec(entry["p_mm"], "p_mm", length=3)
        q = as_vec(entry["q_mm"], "q_mm", length=3)
        if abs(p[0] - q[0]) + abs(p[1] - q[1]) + abs(p[2] - q[2]) < EPS:
            raise EimcError("BAD_EMBED_GEOMETRY", "tube 的 p_mm 与 q_mm 不能重合")
        od = as_num(entry["od_mm"], "od_mm", minimum=0.0, exclusive=True)
        inner = as_num(entry["id_mm"], "id_mm", minimum=0.0, exclusive=True)
        if inner >= od - EPS:
            raise EimcError("BAD_EMBED_GEOMETRY", "tube 的 id_mm 必须小于 od_mm")
        geometry = {"shape": "tube", "p": p, "q": q, "od_mm": od, "id_mm": inner}
    else:
        raise EimcError("BAD_EMBED_SHAPE", "shape 仅支持 box/rod/tube，收到 %r" % shape)

    lo_g, hi_g = geom_bbox(geometry)
    if host is not None and bool(entry.get("validate_fit", True)):
        hb = geom["panel_boxes"][host]
        if not bbox_inside(lo_g, hi_g, hb["lo"], hb["hi"], tol=0.5):
            raise EimcError(
                "EMBED_OUT_OF_HOST",
                "%s 包围盒超出宿主 %s；如属有意外伸（如插筋、耳板），设置 validate_fit=false"
                % (gid, host),
            )
    if host is not None and bool(entry.get("check_clash", True)):
        if host in WALL_PANELS:
            wall = geom["walls"][host]
            ai = 0 if wall["axis"] == "X" else 1
            features.append(
                {
                    "host": host,
                    "group": gid,
                    "kind": "embedded_part",
                    "label": gid + "(预埋件)",
                    "a0": min(lo_g[ai], hi_g[ai]),
                    "a1": max(lo_g[ai], hi_g[ai]),
                    "b0": lo_g[2],
                    "b1": hi_g[2],
                }
            )
        else:
            features.append(
                {
                    "host": host,
                    "group": gid,
                    "kind": "embedded_part",
                    "label": gid + "(预埋件)",
                    "a0": lo_g[0],
                    "a1": hi_g[0],
                    "b0": lo_g[1],
                    "b1": hi_g[1],
                }
            )

    add_element(
        elements,
        used_elements,
        {
            "id": gid,
            "group": gid,
            "host": host,
            "kind": "embedded_part",
            "role": "embedded_part",
            "revit_category": revit_category,
            "geometry": geometry,
            "note": str(entry.get("note", "")),
        },
    )
    return {
        "id": gid,
        "host": host,
        "shape": shape,
        "category": revit_category,
        "note": str(entry.get("note", "")),
    }


# ---------------------------------------------------------------------------
# MC-R05 additions: reserved ducts, blockouts, extra parts, rebar, shell mesh
# ---------------------------------------------------------------------------


def wall_outer_to_across(wall, dist, geom):
    """Map a distance measured inward from the outer wall face to box across coordinate."""
    if wall["axis"] == "X":
        if wall["normal"][1] < 0:
            return -geom["W"] / 2.0 + dist
        return geom["W"] / 2.0 - dist
    if wall["normal"][0] < 0:
        return -geom["L"] / 2.0 + dist
    return geom["L"] / 2.0 - dist


def subtract_intervals(start, end, blockers):
    blocks = sorted(
        (max(start, float(b0)), min(end, float(b1)))
        for b0, b1 in blockers
        if float(b1) > start + EPS and float(b0) < end - EPS
    )
    out = []
    cur = start
    for b0, b1 in blocks:
        if b0 > cur + EPS:
            out.append((cur, min(b0, end)))
        cur = max(cur, b1)
    if cur < end - EPS:
        out.append((cur, end))
    return [(a, b) for a, b in out if b - a > 0.5]


def axis_index(name):
    key = str(name).strip().upper()
    if key not in ("X", "Y", "Z"):
        raise EimcError("BAD_AXIS", "轴向仅支持 X/Y/Z，收到 %r" % name)
    return ("X", "Y", "Z").index(key)


def clip_axis_bar(run_idx, coords, r0, r1, wall, panel, opening_records):
    wall_axis_idx = 0 if wall["axis"] == "X" else 1
    blockers = []
    if run_idx == wall_axis_idx:
        z = coords[2]
        if z is not None:
            for op in opening_records:
                if op["panel"] == panel and op["z0_mm"] - EPS <= z <= op["z1_mm"] + EPS:
                    blockers.append((op["u0_mm"], op["u1_mm"]))
    elif run_idx == 2:
        u = coords[wall_axis_idx]
        if u is not None:
            for op in opening_records:
                if op["panel"] == panel and op["u0_mm"] - EPS <= u <= op["u1_mm"] + EPS:
                    blockers.append((op["z0_mm"], op["z1_mm"]))
    return subtract_intervals(r0, r1, blockers)


def plan_reserved_duct(
    entry, idx, cfg, geom, used_group, used_elements, elements, features, issues
):
    label = "reserved_ducts[%d]" % (idx + 1)
    meta = (
        "id",
        "panel",
        "x_mm",
        "y_mm",
        "u_mm",
        "across_mm",
        "allow_outside_panel",
        "note",
    )
    params = merge_entry_params(cfg["duct_defaults"], entry, meta, label)
    gid = claim_group_id(entry.get("id"), "RD", idx, used_group)
    panel = str(entry.get("panel", "")).upper()
    if panel not in WALL_PANELS:
        raise EimcError("BAD_DUCT_HOST", "预留波纹管 panel 必须是 P03–P06，收到 %r" % panel)
    wall = geom["walls"][panel]
    od = as_num(params["outer_d"], "outer_d", minimum=0.0, exclusive=True)
    inner = as_num(params["inner_d"], "inner_d", minimum=0.0, exclusive=True)
    if inner >= od - EPS:
        raise EimcError("BAD_DUCT_NESTING", "%s 波纹管内径 %g 必须小于外径 %g" % (gid, inner, od))
    z0 = as_num(params["z0_mm"], "z0_mm", minimum=0.0)
    z1 = as_num(params["z1_mm"], "z1_mm", minimum=0.0)
    if z1 <= z0 + EPS or z1 > geom["H"] + EPS:
        raise EimcError(
            "BAD_DUCT_RANGE",
            "%s 波纹管 z 范围 [%g,%g] 无效（需 0≤z0<z1≤%g）" % (gid, z0, z1, geom["H"]),
        )
    cover = as_num(params["cover_mm"], "cover_mm", minimum=0.0)
    stirrup = as_num(params["stirrup_d_mm"], "stirrup_d_mm", minimum=0.0)
    min_side = as_num(params["min_side_clear_mm"], "min_side_clear_mm", minimum=0.0)
    core_w = geom["core_w"] if geom["shell_t"] > 0 else wall["thickness"]
    side_clear = (core_w - od) / 2.0 - cover - stirrup
    if side_clear < -EPS:
        raise EimcError(
            "DUCT_TOO_WIDE_FOR_CORE",
            "%s 波纹管 Φ%g 放入 %g mm 后浇净腔，扣除保护层 %g 与箍筋 %g 后单侧余量 %.2f mm（需 ≥0）"
            % (gid, od, core_w, cover, stirrup, side_clear),
        )
    if side_clear < min_side - EPS:
        raise EimcError(
            "DUCT_SIDE_CLEARANCE",
            "%s 单侧余量 %.2f mm 小于 min_side_clear_mm=%g" % (gid, side_clear, min_side),
        )
    if side_clear < 12.0 - EPS:
        issues.warn(
            "DUCT_TIGHT_CLEARANCE",
            "%s 波纹管单侧余量仅 %.2f mm（MC-R05 参考值为 12 mm），须复核浇筑与公差。"
            % (gid, side_clear),
        )

    has_xy = entry.get("x_mm") is not None or entry.get("y_mm") is not None
    has_u = entry.get("u_mm") is not None
    if has_xy and has_u:
        raise EimcError("BAD_DUCT_POSITION", "%s 不能同时给 x_mm/y_mm 与 u_mm" % gid)
    if has_xy:
        if entry.get("x_mm") is None or entry.get("y_mm") is None:
            raise EimcError("BAD_DUCT_POSITION", "%s 使用绝对坐标时需同时给 x_mm 与 y_mm" % gid)
        x = as_num(entry.get("x_mm"), "x_mm")
        y = as_num(entry.get("y_mm"), "y_mm")
        across_used = None
    elif has_u:
        u = as_num(entry.get("u_mm"), "u_mm")
        across = entry.get("across_mm")
        if across is None:
            across = geom["shell_t"] + geom["core_w"] / 2.0 if geom["shell_t"] > 0 else wall["thickness"] / 2.0
        across = as_num(across, "across_mm", minimum=0.0)
        across_global = wall_outer_to_across(wall, across, geom)
        if wall["axis"] == "X":
            x, y = u, across_global
        else:
            x, y = across_global, u
        across_used = across
    else:
        raise EimcError("BAD_DUCT_POSITION", "%s 需给 x_mm/y_mm 或 u_mm" % gid)

    allow_out = bool(entry.get("allow_outside_panel", False))
    out_of_box = (
        x < -geom["L"] / 2.0 - EPS
        or x > geom["L"] / 2.0 + EPS
        or y < -geom["W"] / 2.0 - EPS
        or y > geom["W"] / 2.0 + EPS
    )
    if out_of_box:
        if allow_out:
            issues.warn(
                "RESERVED_DUCT_OUTSIDE_BOX",
                "%s 管中心 (%.2f, %.2f) 略出箱体名义外包；已按 allow_outside_panel=true 保留，"
                "须按局部翼墙/节点或原模型复核。" % (gid, x, y),
            )
        else:
            raise EimcError(
                "DUCT_OUT_OF_BOX", "%s 管中心 (%.2f, %.2f) 超出箱体平面范围" % (gid, x, y)
            )
    box = geom["panel_boxes"][panel]
    inside_panel = (
        box["lo"][0] - 0.5 <= x <= box["hi"][0] + 0.5
        and box["lo"][1] - 0.5 <= y <= box["hi"][1] + 0.5
    )
    if not inside_panel:
        if allow_out:
            if not out_of_box:
                issues.warn(
                    "RESERVED_DUCT_OUTSIDE_PANEL",
                    "%s 管中心 (%.2f, %.2f) 位于名义墙板 %s 外；已按 allow_outside_panel=true 保留，"
                    "须按局部翼墙/节点或原模型复核。" % (gid, x, y, panel),
                )
        else:
            raise EimcError(
                "DUCT_OUT_OF_WALL",
                "%s 管中心 (%.2f, %.2f) 不在墙板 %s 投影内；如属翼墙/边缘构造，设 allow_outside_panel=true"
                % (gid, x, y, panel),
            )

    p = [r3(x), r3(y), r3(z0)]
    q = [r3(x), r3(y), r3(z1)]
    add_element(
        elements,
        used_elements,
        {
            "id": gid + "_duct",
            "group": gid,
            "host": panel,
            "kind": "reserved_duct",
            "role": "duct",
            "revit_category": "specialty_equipment",
            "geometry": {"shape": "tube", "p": p, "q": q, "od_mm": od, "id_mm": inner},
        },
    )
    ai = 0 if wall["axis"] == "X" else 1
    coord = x if ai == 0 else y
    features.append(
        {
            "host": panel,
            "group": gid,
            "kind": "reserved_duct",
            "label": gid + "(预留波纹管)",
            "a0": coord - od / 2.0,
            "a1": coord + od / 2.0,
            "b0": z0,
            "b1": z1,
        }
    )
    return {
        "id": gid,
        "panel": panel,
        "x_mm": r3(x),
        "y_mm": r3(y),
        "z0_mm": r3(z0),
        "z1_mm": r3(z1),
        "outer_d_mm": r3(od),
        "inner_d_mm": r3(inner),
        "core_width_mm": r3(core_w),
        "side_clear_mm": r3(side_clear),
        "across_mm": r3(across_used) if across_used is not None else None,
        "allow_outside_panel": allow_out,
        "note": str(entry.get("note", "")),
    }


def plan_reservation(entry, idx, cfg, geom, used_group, used_elements, elements, features):
    label = "reservations[%d]" % (idx + 1)
    allowed = (
        "id",
        "host",
        "shape",
        "purpose",
        "lo_mm",
        "hi_mm",
        "u_mm",
        "z_center_mm",
        "diameter_mm",
        "depth_mm",
        "check_fit",
        "check_clash",
        "note",
    )
    check_keys(entry, allowed, label)
    gid = claim_group_id(entry.get("id"), "RS", idx, used_group)
    host = str(entry.get("host", "")).strip().upper()
    if host not in PANEL_IDS:
        raise EimcError("BAD_RESERVATION_HOST", "host 必须是 P01–P06，收到 %r" % entry.get("host"))
    shape = str(entry.get("shape", "box")).strip().lower()
    check_fit = bool(entry.get("check_fit", False))
    if shape == "box":
        if "lo_mm" not in entry or "hi_mm" not in entry:
            raise EimcError("BAD_RESERVATION_GEOMETRY", "box 预留区需要 lo_mm 与 hi_mm")
        lo = as_vec(entry["lo_mm"], "lo_mm", length=3)
        hi = as_vec(entry["hi_mm"], "hi_mm", length=3)
        if any(hi[i] <= lo[i] + EPS for i in range(3)):
            raise EimcError("BAD_RESERVATION_GEOMETRY", "预留区 hi_mm 必须逐轴大于 lo_mm")
        geometry = {"shape": "box", "lo": lo, "hi": hi}
        lo_g, hi_g = lo, hi
    elif shape == "circle":
        if host not in WALL_PANELS:
            raise EimcError("BAD_RESERVATION_GEOMETRY", "circle 预留仅支持墙板 host P03–P06")
        wall = geom["walls"][host]
        u = as_num(entry.get("u_mm"), "u_mm")
        zc = as_num(entry.get("z_center_mm"), "z_center_mm", minimum=0.0)
        dia = as_num(entry.get("diameter_mm"), "diameter_mm", minimum=0.0, exclusive=True)
        depth = entry.get("depth_mm")
        depth = as_num(depth, "depth_mm", minimum=0.0, exclusive=True) if depth is not None else wall["thickness"]
        center = wall_fit_point(wall, u, zc)
        normal = wall["normal"]
        p = sub_pt(center, mul_pt(normal, depth / 2.0))
        q = add_pt(center, mul_pt(normal, depth / 2.0))
        geometry = {"shape": "rod", "p": p, "q": q, "d_mm": dia}
        lo_g, hi_g = geom_bbox(geometry)
    else:
        raise EimcError("BAD_RESERVATION_SHAPE", "shape 仅支持 box 或 circle，收到 %r" % shape)

    if check_fit:
        hb = geom["panel_boxes"][host]
        if not bbox_inside(lo_g, hi_g, hb["lo"], hb["hi"], tol=0.5):
            raise EimcError(
                "RESERVATION_OUT_OF_HOST",
                "%s 超出宿主 %s；局部翼墙/内壳退让等参考构造可保留默认 check_fit=false"
                % (gid, host),
            )
    purpose = str(entry.get("purpose", entry.get("note", "")))
    add_element(
        elements,
        used_elements,
        {
            "id": gid,
            "group": gid,
            "host": host,
            "kind": "reservation",
            "role": "blockout",
            "revit_category": "specialty_equipment",
            "geometry": geometry,
            "note": purpose,
        },
    )
    if bool(entry.get("check_clash", False)) and host in WALL_PANELS:
        wall = geom["walls"][host]
        ai = 0 if wall["axis"] == "X" else 1
        features.append(
            {
                "host": host,
                "group": gid,
                "kind": "reservation",
                "label": gid + "(预留块)",
                "a0": min(lo_g[ai], hi_g[ai]),
                "a1": max(lo_g[ai], hi_g[ai]),
                "b0": lo_g[2],
                "b1": hi_g[2],
            }
        )
    return {
        "id": gid,
        "host": host,
        "shape": shape,
        "purpose": purpose,
        "note": str(entry.get("note", "")),
    }


def plan_extra_part(entry, idx, cfg, geom, used_group, used_elements, elements, features):
    label = "extra_parts[%d]" % (idx + 1)
    allowed = (
        "id",
        "kind",
        "host",
        "category",
        "lo_mm",
        "hi_mm",
        "validate_fit",
        "check_clash",
        "note",
    )
    check_keys(entry, allowed, label)
    gid = claim_group_id(entry.get("id"), "XP", idx, used_group)
    kind = str(entry.get("kind", "block")).strip().lower()
    if kind not in ("beam", "slab", "block"):
        raise EimcError("BAD_EXTRA_KIND", "kind 仅支持 beam/slab/block，收到 %r" % kind)
    host_raw = entry.get("host")
    host = str(host_raw).strip().upper() if host_raw not in (None, "") else None
    if host is not None and host not in PANEL_IDS:
        raise EimcError("BAD_EXTRA_HOST", "host 必须为空或 P01–P06，收到 %r" % host_raw)
    if "lo_mm" not in entry or "hi_mm" not in entry:
        raise EimcError("BAD_EXTRA_GEOMETRY", "extra part 需要 lo_mm 与 hi_mm")
    lo = as_vec(entry["lo_mm"], "lo_mm", length=3)
    hi = as_vec(entry["hi_mm"], "hi_mm", length=3)
    if any(hi[i] <= lo[i] + EPS for i in range(3)):
        raise EimcError("BAD_EXTRA_GEOMETRY", "extra part hi_mm 必须逐轴大于 lo_mm")
    cat_raw = entry.get("category", "structural_framing" if kind in ("beam", "slab") else "specialty_equipment")
    cat_map = {
        "connection": "structural_framing",
        "structural": "structural_framing",
        "structural_framing": "structural_framing",
        "mep": "specialty_equipment",
        "specialty": "specialty_equipment",
        "other": "specialty_equipment",
        "specialty_equipment": "specialty_equipment",
    }
    if cat_raw not in cat_map:
        raise EimcError("BAD_CATEGORY", "category 仅支持 structural_framing 或 specialty_equipment")
    if bool(entry.get("validate_fit", False)):
        if not bbox_inside(lo, hi, [-geom["L"] / 2.0, -geom["W"] / 2.0, 0.0], [geom["L"] / 2.0, geom["W"] / 2.0, geom["H"]], tol=0.5):
            raise EimcError("EXTRA_OUT_OF_BOX", "%s 超出箱体包络" % gid)
    add_element(
        elements,
        used_elements,
        {
            "id": gid,
            "group": gid,
            "host": host,
            "kind": "extra_part",
            "role": kind,
            "revit_category": cat_map[cat_raw],
            "geometry": {"shape": "box", "lo": lo, "hi": hi},
            "note": str(entry.get("note", "")),
        },
    )
    if bool(entry.get("check_clash", False)) and host in WALL_PANELS:
        wall = geom["walls"][host]
        ai = 0 if wall["axis"] == "X" else 1
        features.append(
            {
                "host": host,
                "group": gid,
                "kind": "extra_part",
                "label": gid + "(" + kind + ")",
                "a0": min(lo[ai], hi[ai]),
                "a1": max(lo[ai], hi[ai]),
                "b0": lo[2],
                "b1": hi[2],
            }
        )
    return {
        "id": gid,
        "host": host,
        "kind": kind,
        "category": cat_map[cat_raw],
        "note": str(entry.get("note", "")),
    }


def plan_rebar_group(entry, idx, cfg, geom, used_group, used_elements, elements, opening_records):
    label = "rebar_groups[%d]" % (idx + 1)
    allowed = (
        "id",
        "host",
        "bar_d_mm",
        "run_axis",
        "run_min_mm",
        "run_max_mm",
        "dist_axis",
        "dist_min_mm",
        "dist_max_mm",
        "fixed_mm",
        "count",
        "spacing_mm",
        "clip_openings",
        "validate_fit",
        "layer",
        "note",
    )
    check_keys(entry, allowed, label)
    gid = claim_group_id(entry.get("id"), "RB", idx, used_group)
    host = str(entry.get("host", "")).upper()
    if host not in PANEL_IDS:
        raise EimcError("BAD_REBAR_HOST", "host 必须是 P01–P06，收到 %r" % entry.get("host"))
    bar_d = as_num(entry.get("bar_d_mm"), "bar_d_mm", minimum=0.0, exclusive=True)
    run_idx = axis_index(entry.get("run_axis"))
    dist_idx = axis_index(entry.get("dist_axis"))
    if run_idx == dist_idx:
        raise EimcError("BAD_REBAR_AXIS", "%s run_axis 与 dist_axis 不能相同" % gid)
    fixed_idx = 3 - run_idx - dist_idx
    r0 = as_num(entry.get("run_min_mm"), "run_min_mm")
    r1 = as_num(entry.get("run_max_mm"), "run_max_mm")
    if r1 <= r0 + EPS:
        raise EimcError("BAD_REBAR_AXIS", "%s run_max_mm 必须大于 run_min_mm" % gid)
    d0 = as_num(entry.get("dist_min_mm"), "dist_min_mm")
    d1 = as_num(entry.get("dist_max_mm"), "dist_max_mm")
    if d1 < d0 - EPS:
        raise EimcError("BAD_REBAR_AXIS", "%s dist_max_mm 不能小于 dist_min_mm" % gid)
    fixed = as_num(entry.get("fixed_mm"), "fixed_mm")
    spacing = entry.get("spacing_mm")
    count = entry.get("count")
    positions = []
    if spacing is not None:
        spacing = as_num(spacing, "spacing_mm", minimum=0.0, exclusive=True)
        n_calc = int(math.floor((d1 - d0) / spacing + 1e-9)) + 1
        if count is not None and int(as_num(count, "count", minimum=0)) != n_calc:
            raise EimcError(
                "BAD_REBAR_DIST",
                "%s 同时给 count=%s 与 spacing_mm=%g 时结果不一致（按间距应为 %d）"
                % (gid, count, spacing, n_calc),
            )
        positions = [d0 + i * spacing for i in range(n_calc)]
    else:
        if count is None:
            raise EimcError("BAD_REBAR_DIST", "%s 需要 count 或 spacing_mm 之一" % gid)
        n = int(as_num(count, "count", minimum=0.0))
        if n < 1 or n > 2000:
            raise EimcError("BAD_REBAR_DIST", "%s count 需为 1–2000，收到 %s" % (gid, count))
        if n == 1:
            positions = [(d0 + d1) / 2.0]
        else:
            step = (d1 - d0) / float(n - 1)
            positions = [d0 + i * step for i in range(n)]
    clip = bool(entry.get("clip_openings", True))
    bars = []
    for pos in positions:
        coords = [None, None, None]
        coords[fixed_idx] = fixed
        coords[dist_idx] = pos
        segments = [(r0, r1)]
        if clip and host in WALL_PANELS:
            segments = clip_axis_bar(
                run_idx, coords, r0, r1, geom["walls"][host], host, opening_records
            )
        for seg0, seg1 in segments:
            if seg1 - seg0 <= 0.5:
                continue
            p = [0.0, 0.0, 0.0]
            q = [0.0, 0.0, 0.0]
            for axis in range(3):
                if axis == run_idx:
                    p[axis], q[axis] = seg0, seg1
                else:
                    p[axis] = q[axis] = coords[axis]
            bars.append({"p": [r3(v) for v in p], "q": [r3(v) for v in q], "d_mm": r3(bar_d)})
    if not bars:
        raise EimcError("NO_REBAR_BARS", "%s 未生成任何钢筋段（可能全部被洞口裁掉）" % gid)
    geometry = {"shape": "rod_array", "bars": bars, "bar_d_mm": r3(bar_d)}
    if bool(entry.get("validate_fit", True)):
        lo_g, hi_g = geom_bbox(geometry)
        hb = geom["panel_boxes"][host]
        if not bbox_inside(lo_g, hi_g, hb["lo"], hb["hi"], tol=0.5):
            raise EimcError(
                "REBAR_OUT_OF_HOST",
                "%s 钢筋外廓超出宿主 %s；如为试伸出段请设 validate_fit=false"
                % (gid, host),
            )
    add_element(
        elements,
        used_elements,
        {
            "id": gid,
            "group": gid,
            "host": host,
            "kind": "rebar_group",
            "role": "rebar",
            "revit_category": "structural_framing",
            "geometry": geometry,
            "note": str(entry.get("note", "")),
        },
    )
    return {
        "id": gid,
        "host": host,
        "bar_d_mm": r3(bar_d),
        "run_axis": ("X", "Y", "Z")[run_idx],
        "dist_axis": ("X", "Y", "Z")[dist_idx],
        "fixed_mm": r3(fixed),
        "bar_count": len(bars),
        "layer": str(entry.get("layer", "")),
        "note": str(entry.get("note", "")),
    }


def plan_shell_mesh(entry, idx, cfg, geom, used_group, used_elements, elements, opening_records, issues):
    label = "shell_meshes[%d]" % (idx + 1)
    allowed = ("id", "panel", "face", "dia_mm", "pitch_mm", "cover_mm", "layers", "note")
    check_keys(entry, allowed, label)
    gid = claim_group_id(entry.get("id"), "SM", idx, used_group)
    panel = str(entry.get("panel", "")).upper()
    if panel not in WALL_PANELS:
        raise EimcError("BAD_MESH_HOST", "panel 必须是 P03–P06，收到 %r" % entry.get("panel"))
    if geom["shell_t"] <= EPS:
        raise EimcError(
            "NO_WALL_LAYERS",
            "%s 需要 box_mm.wall_layers_mm 为三层对称构造（如 [30,180,30]）" % gid,
        )
    wall = geom["walls"][panel]
    face = str(entry.get("face", "both")).strip().lower()
    if face not in ("outer", "inner", "both"):
        raise EimcError("BAD_MESH_FACE", "face 仅支持 outer/inner/both，收到 %r" % entry.get("face"))
    dia = as_num(entry.get("dia_mm", 6.0), "dia_mm", minimum=0.0, exclusive=True)
    pitch = as_num(entry.get("pitch_mm", 100.0), "pitch_mm", minimum=0.0, exclusive=True)
    cover = as_num(entry.get("cover_mm", 9.0), "cover_mm", minimum=0.0)
    layers_u = as_num(entry.get("layers", 2.0), "layers", minimum=0.0, exclusive=True)
    layers = int(round(layers_u))
    if abs(layers_u - layers) > 1e-6 or layers < 1 or layers > 4:
        raise EimcError("BAD_MESH_LAYERS", "layers 需为 1–4 的整数，收到 %r" % entry.get("layers"))
    shell_t = geom["shell_t"]
    if 2.0 * cover + layers * dia > shell_t + EPS:
        raise EimcError(
            "SHELL_MESH_THICKNESS",
            "%s 壳厚 %g mm 放不下 cover=%g + %d 层 Φ%g（需 2×%g+%d×%g=%g mm）"
            % (gid, shell_t, cover, layers, dia, cover, layers, dia, 2 * cover + layers * dia),
        )
    if layers == 1:
        local_centers = [cover + dia / 2.0]
    else:
        gap = (shell_t - 2.0 * cover - layers * dia) / float(layers - 1)
        local_centers = [cover + dia / 2.0 + i * (dia + gap) for i in range(layers)]
    faces = ["outer", "inner"] if face == "both" else [face]
    inset = cover + dia / 2.0
    axis_lo = wall["axis_min"] + inset
    axis_hi = wall["axis_max"] - inset
    z_lo = geom["wall_base"] + inset
    z_hi = geom["wall_top"] - inset
    if axis_hi <= axis_lo + EPS or z_hi <= z_lo + EPS:
        raise EimcError("SHELL_MESH_RANGE", "%s 墙板净尺寸不足以布置壳网" % gid)
    total_bars = 0
    for face_name in faces:
        for li, local_c in enumerate(local_centers):
            across = local_c if face_name == "outer" else wall["thickness"] - local_c

            def wall_pt(axis_pos, z):
                if wall["axis"] == "X":
                    return [axis_pos, across, z]
                return [across, axis_pos, z]

            # Horizontal bars: run along wall axis, distributed in Z.
            h_bars = []
            n_z = int(math.floor((z_hi - z_lo) / pitch + 1e-9)) + 1
            for zi in range(n_z):
                z = z_lo + zi * pitch
                blockers = [
                    (op["u0_mm"], op["u1_mm"])
                    for op in opening_records
                    if op["panel"] == panel and op["z0_mm"] - EPS <= z <= op["z1_mm"] + EPS
                ]
                for seg0, seg1 in subtract_intervals(axis_lo, axis_hi, blockers):
                    if seg1 - seg0 <= 0.5:
                        continue
                    h_bars.append(
                        {"p": wall_pt(seg0, z), "q": wall_pt(seg1, z), "d_mm": r3(dia)}
                    )
            if h_bars:
                hid = "%s_%s_L%d_H" % (gid, face_name, li + 1)
                add_element(
                    elements,
                    used_elements,
                    {
                        "id": hid,
                        "group": gid,
                        "host": panel,
                        "kind": "shell_mesh",
                        "role": "shell_mesh_bar",
                        "revit_category": "structural_framing",
                        "geometry": {"shape": "rod_array", "bars": h_bars, "bar_d_mm": r3(dia)},
                    },
                )
                total_bars += len(h_bars)
            # Vertical bars: distributed along wall axis, run in Z.
            v_bars = []
            n_u = int(math.floor((axis_hi - axis_lo) / pitch + 1e-9)) + 1
            for ui in range(n_u):
                u = axis_lo + ui * pitch
                blockers = [
                    (op["z0_mm"], op["z1_mm"])
                    for op in opening_records
                    if op["panel"] == panel and op["u0_mm"] - EPS <= u <= op["u1_mm"] + EPS
                ]
                for seg0, seg1 in subtract_intervals(z_lo, z_hi, blockers):
                    if seg1 - seg0 <= 0.5:
                        continue
                    v_bars.append(
                        {"p": wall_pt(u, seg0), "q": wall_pt(u, seg1), "d_mm": r3(dia)}
                    )
            if v_bars:
                vid = "%s_%s_L%d_V" % (gid, face_name, li + 1)
                add_element(
                    elements,
                    used_elements,
                    {
                        "id": vid,
                        "group": gid,
                        "host": panel,
                        "kind": "shell_mesh",
                        "role": "shell_mesh_bar",
                        "revit_category": "structural_framing",
                        "geometry": {"shape": "rod_array", "bars": v_bars, "bar_d_mm": r3(dia)},
                    },
                )
                total_bars += len(v_bars)
    if total_bars == 0:
        issues.warn("SHELL_MESH_EMPTY", "%s 未生成任何壳网钢筋" % gid)
    return {
        "id": gid,
        "panel": panel,
        "face": face,
        "dia_mm": r3(dia),
        "pitch_mm": r3(pitch),
        "cover_mm": r3(cover),
        "layers": layers,
        "bar_count": total_bars,
        "note": str(entry.get("note", "")),
    }


# ---------------------------------------------------------------------------
# Lifting points (top-mounted hoisting point calculation)
# ---------------------------------------------------------------------------


def solve_3x3(a, b):
    """Solve a 3x3 linear system with partial pivoting; raise on singularity."""
    m = [[float(a[r][c]) for c in range(3)] + [float(b[r])] for r in range(3)]
    for col in range(3):
        pivot = max(range(col, 3), key=lambda row: abs(m[row][col]))
        if abs(m[pivot][col]) < 1e-9:
            raise EimcError(
                "LIFTING_LAYOUT_DEGENERATE",
                "吊点平面布置共线或重合，无法建立静力平衡方程",
            )
        if pivot != col:
            m[col], m[pivot] = m[pivot], m[col]
        pv = m[col][col]
        for j in range(col, 4):
            m[col][j] /= pv
        for r in range(3):
            if r == col:
                continue
            factor = m[r][col]
            if abs(factor) > 1e-15:
                for j in range(col, 4):
                    m[r][j] -= factor * m[col][j]
    return [m[0][3], m[1][3], m[2][3]]


def lifting_reactions(points_xy, total_mass, com_x, com_y):
    """Equal-stiffness (least-norm) vertical reactions for n lifting points."""
    n = len(points_xy)
    rows = [[1.0, float(x), float(y)] for x, y in points_xy]
    a = [[sum(rows[i][r] * rows[i][c] for i in range(n)) for c in range(3)] for r in range(3)]
    rhs = [float(total_mass), float(total_mass) * float(com_x), float(total_mass) * float(com_y)]
    lam = solve_3x3(a, rhs)
    return [lam[0] + lam[1] * x + lam[2] * y for x, y in points_xy]


def plan_lifting_points(cfg, geom, net_volumes, used_group, used_elements, elements, features, issues):
    lc = cfg["lifting"]
    if not lc.get("enabled"):
        return {"enabled": False, "host": "P02", "layout": lc.get("layout", "auto"), "count": 0, "points": []}

    L, W, H = geom["L"], geom["W"], geom["H"]
    origin = cfg["origin"]
    count = int(lc["count"])
    layout = lc["layout"]
    margin = float(lc["edge_margin_mm"])
    plate_l, plate_w, plate_t = [float(v) for v in lc["plate_mm"]]
    half_plate = max(plate_l, plate_w) / 2.0
    if margin + EPS < half_plate:
        raise EimcError(
            "LIFTING_MARGIN_TOO_SMALL",
            "edge_margin_mm=%g 小于吊点板半宽 %g；吊点板会悬出顶板边" % (margin, half_plate),
        )

    # 1) Panel weights from current net volumes; every wall panel can differ.
    density = float(lc["density_kg_m3"])
    extra_mass = lc["panel_extra_mass_kg"]
    panel_weights = []
    total_mass = 0.0
    moments = [0.0, 0.0, 0.0]
    concrete_mass = 0.0
    total_extra_mass = 0.0
    for pid in PANEL_IDS:
        vol = float(net_volumes.get(pid, 0.0))
        c_mass = vol * density
        e_mass = float(extra_mass.get(pid, 0.0))
        mass = c_mass + e_mass
        bbox = geom["panel_boxes"][pid]
        center = [(bbox["lo"][i] + bbox["hi"][i]) / 2.0 for i in range(3)]
        total_mass += mass
        concrete_mass += c_mass
        total_extra_mass += e_mass
        for i in range(3):
            moments[i] += mass * center[i]
        panel_weights.append(
            {
                "panel": pid,
                "net_volume_m3": round(vol + 0.0, 3),
                "concrete_mass_kg": round(c_mass + 0.0, 1),
                "extra_mass_kg": round(e_mass + 0.0, 1),
                "total_mass_kg": round(mass + 0.0, 1),
                "centroid_local_mm": [r3(v) for v in center],
            }
        )
    if total_mass <= EPS:
        raise EimcError("LIFTING_ZERO_MASS", "箱体总重为 0，无法计算吊点")
    com_local = [moments[i] / total_mass for i in range(3)]
    com_world = [com_local[i] + origin[i] for i in range(3)]
    for row in panel_weights:
        row["share"] = round(row["total_mass_kg"] / total_mass, 4)
        row["centroid_world_mm"] = [
            r3(row["centroid_local_mm"][i] + origin[i]) for i in range(3)
        ]

    # 2) Layout: automatic 2×3 perimeter pattern (or manual points).
    inset_used = None
    point_entries = []
    if layout == "auto":
        auto_inset = lc.get("auto_inset_mm")
        if auto_inset is None:
            auto_inset = min(500.0, max(margin + 50.0, 0.15 * min(L, W)))
        auto_inset = float(auto_inset)
        if auto_inset + EPS < margin + half_plate:
            raise EimcError(
                "LIFTING_MARGIN_TOO_SMALL",
                "auto_inset_mm=%g 小于 edge_margin_mm+吊点板半宽=%g"
                % (auto_inset, margin + half_plate),
            )
        if 2.0 * auto_inset >= min(L, W) - 1.0:
            raise EimcError(
                "LIFTING_GEOMETRY_TOO_SMALL",
                "顶板尺寸 %g×%g 放不下 %d 个自动布置吊点（auto_inset_mm=%g）"
                % (L, W, count, auto_inset),
            )
        pairs = count // 2
        xlim = L / 2.0 - auto_inset
        ylim = W / 2.0 - auto_inset
        if L >= W:
            xs = [-xlim + 2.0 * xlim * i / (pairs - 1) for i in range(pairs)]
            ys = [-ylim, ylim]
            rel = [(x, y) for y in ys for x in xs]
        else:
            ys = [-ylim + 2.0 * ylim * i / (pairs - 1) for i in range(pairs)]
            xs = [-xlim, xlim]
            rel = [(x, y) for y in ys for x in xs]
        desired = (
            (com_local[0], com_local[1]) if lc["center_mode"] == "com" else (0.0, 0.0)
        )
        minx = min(p[0] for p in rel)
        maxx = max(p[0] for p in rel)
        miny = min(p[1] for p in rel)
        maxy = max(p[1] for p in rel)
        bx = L / 2.0 - margin
        by = W / 2.0 - margin
        cminx, cmaxx = -bx - minx, bx - maxx
        cminy, cmaxy = -by - miny, by - maxy
        if cmaxx < cminx - EPS or cmaxy < cminy - EPS:
            raise EimcError(
                "LIFTING_GEOMETRY_TOO_SMALL",
                "顶板边缘净距不足，无法在顶板内布置 %d 个吊点" % count,
            )
        cx = min(max(desired[0], cminx), cmaxx)
        cy = min(max(desired[1], cminy), cmaxy)
        if lc["center_mode"] == "com" and (
            abs(cx - desired[0]) > 1.0 or abs(cy - desired[1]) > 1.0
        ):
            issues.warn(
                "LIFTING_LAYOUT_CLAMPED",
                "吊点自动重心对中受边缘净距限制被夹持：重心 (%.1f, %.1f)，"
                "布置中心 (%.1f, %.1f)；各点反力已按实际坐标重新分配。"
                % (desired[0], desired[1], cx, cy),
            )
        points_xy = [(x + cx, y + cy) for x, y in rel]
        point_entries = [{"id": None, "note": ""} for _ in points_xy]
        inset_used = auto_inset
    else:
        points_xy = []
        for item in lc["points"]:
            x, y = float(item["x_mm"]), float(item["y_mm"])
            if abs(x) > L / 2.0 - margin + EPS or abs(y) > W / 2.0 - margin + EPS:
                raise EimcError(
                    "LIFTING_POINT_OUTSIDE_ROOF",
                    "手工吊点 (%.1f, %.1f) 距顶板边缘小于 edge_margin_mm=%g"
                    % (x, y, margin),
                )
            points_xy.append((x, y))
            point_entries.append({"id": item.get("id"), "note": item.get("note", "")})

    # 3) Spacing and static reactions.
    for i in range(count):
        for j in range(i + 1, count):
            d = math.hypot(points_xy[i][0] - points_xy[j][0], points_xy[i][1] - points_xy[j][1])
            if d < float(lc["spacing_min_mm"]) - EPS:
                raise EimcError(
                    "LIFTING_POINTS_TOO_CLOSE",
                    "吊点 %d 与 %d 间距 %.1f mm 小于 spacing_min_mm=%g"
                    % (i + 1, j + 1, d, lc["spacing_min_mm"]),
                )
    reactions = lifting_reactions(points_xy, total_mass, com_local[0], com_local[1])
    avg = total_mass / count
    min_reaction = min(reactions)
    max_reaction = max(reactions)
    if min_reaction < -max(1.0, 0.01 * avg):
        raise EimcError(
            "LIFTING_UNSTABLE",
            "静力反力出现负值 %.1f kg（最小 %.1f kg），重心可能落在吊点包络外或布置偏心过大"
            % (min_reaction, min_reaction),
        )
    if max_reaction > avg * 1.25 + 1.0:
        issues.warn(
            "LIFTING_UNEVEN_LOAD",
            "吊点反力不均匀：最大 %.1f kg / 平均 %.1f kg（>1.25 倍）；"
            "建议调整布置或改用 center_mode=com 自动对中。"
            % (max_reaction, avg),
        )

    # 4) Load factors, sling tension, WLL selection.
    dynamic = float(lc["dynamic_factor"])
    uneven = float(lc["uneven_factor"])
    sin_angle = math.sin(math.radians(float(lc["sling_angle_deg"])))
    design_loads = [max(0.0, r) * dynamic * uneven for r in reactions]
    tensions = [d / sin_angle for d in design_loads]
    required_wll = max(tensions)
    selected_wll = None
    if lc.get("wll_kg") is not None:
        selected_wll = float(lc["wll_kg"])
        if selected_wll + EPS < required_wll:
            raise EimcError(
                "LIFTING_WLL_INSUFFICIENT",
                "显式 wll_kg=%g kg 小于所需单点 WLL %.1f kg（单点最大吊索拉力）"
                % (selected_wll, required_wll),
            )
    else:
        for option in lc["wll_options_kg"]:
            if option + EPS >= required_wll:
                selected_wll = float(option)
                break
        if selected_wll is None:
            raise EimcError(
                "LIFTING_WLL_INSUFFICIENT",
                "所需单点 WLL %.1f kg 超过 wll_options_kg 最大值 %g kg；"
                "请增加规格或显式设置 wll_kg"
                % (required_wll, max(lc["wll_options_kg"])),
            )
    utilization = required_wll / selected_wll if selected_wll else 0.0
    if utilization > 0.95 + EPS:
        issues.warn(
            "LIFTING_HIGH_UTILIZATION",
            "吊点选型利用率 %.1f%%（>95%%），建议放大一档 WLL 或降低单点荷载。"
            % (utilization * 100.0),
        )

    # 5) Emit DirectShape elements (top plates / anchor blocks) and records.
    gids = [claim_group_id(entry.get("id"), "LP", idx, used_group) for idx, entry in enumerate(point_entries)]
    records = []
    for idx, ((x, y), entry, gid) in enumerate(zip(points_xy, point_entries, gids)):
        lo = [x - plate_l / 2.0, y - plate_w / 2.0, H - float(lc["embed_depth_mm"])]
        hi = [x + plate_l / 2.0, y + plate_w / 2.0, H + plate_t]
        add_element(
            elements,
            used_elements,
            {
                "id": gid,
                "group": gid,
                "host": "P02",
                "kind": "lifting_point",
                "role": "lifting_point",
                "revit_category": "structural_framing",
                "geometry": {"shape": "box", "lo": lo, "hi": hi},
                "note": "吊点预埋板/吊环座示意：设计拉力 %.1f kg，选 WLL %g kg"
                % (tensions[idx], selected_wll),
            },
        )
        if lc["check_clash"]:
            features.append(
                {
                    "host": "P02",
                    "group": gid,
                    "kind": "lifting_point",
                    "label": gid + "(吊点)",
                    "a0": lo[0],
                    "a1": hi[0],
                    "b0": lo[1],
                    "b1": hi[1],
                }
            )
        records.append(
            {
                "id": gid,
                "x_mm": r3(x),
                "y_mm": r3(y),
                "z_mm": r3(H),
                "world_xyz_mm": [r3(x + origin[0]), r3(y + origin[1]), r3(H + origin[2])],
                "reaction_kg": round(reactions[idx] + 0.0, 1),
                "design_vertical_load_kg": round(design_loads[idx] + 0.0, 1),
                "sling_tension_kg": round(tensions[idx] + 0.0, 1),
                "wll_kg": selected_wll,
                "utilization": round(tensions[idx] / selected_wll, 4) if selected_wll else 0.0,
                "note": entry.get("note", ""),
            }
        )
    governing = records[max(range(count), key=lambda i: tensions[i])]
    return {
        "enabled": True,
        "host": "P02",
        "layout": layout,
        "center_mode": lc["center_mode"],
        "count": count,
        "total_mass_kg": round(total_mass + 0.0, 1),
        "concrete_mass_kg": round(concrete_mass + 0.0, 1),
        "extra_mass_kg": round(total_extra_mass + 0.0, 1),
        "density_kg_m3": density,
        "dynamic_factor": dynamic,
        "uneven_factor": uneven,
        "sling_angle_deg": float(lc["sling_angle_deg"]),
        "edge_margin_mm": r3(margin),
        "auto_inset_mm": r3(inset_used) if inset_used is not None else None,
        "spacing_min_mm": r3(lc["spacing_min_mm"]),
        "plate_mm": [r3(v) for v in lc["plate_mm"]],
        "embed_depth_mm": r3(lc["embed_depth_mm"]),
        "com_local_mm": [r3(v) for v in com_local],
        "com_world_mm": [r3(v) for v in com_world],
        "panel_weights": panel_weights,
        "wll_required_kg": round(required_wll + 0.0, 1),
        "wll_selected_kg": selected_wll,
        "total_capacity_kg": round(selected_wll * count, 1) if selected_wll else 0.0,
        "utilization": round(utilization, 4),
        "governing_point": governing["id"],
        "points": records,
        "note": lc.get("note", ""),
    }


# ---------------------------------------------------------------------------
# Checks and summaries
# ---------------------------------------------------------------------------


def screen_clashes(features, geom, margin, issues):
    by_host = {}
    for feat in features:
        by_host.setdefault(feat["host"], []).append(feat)
    before = len(issues.errors)
    for host in sorted(by_host):
        feats = by_host[host]
        for i in range(len(feats)):
            a = feats[i]
            for j in range(i + 1, len(feats)):
                b = feats[j]
                if a["group"] == b["group"]:
                    continue
                axis_overlap = a["a0"] < b["a1"] + margin - 1e-7 and b["a0"] < a["a1"] + margin - 1e-7
                depth_overlap = a["b0"] < b["b1"] + margin - 1e-7 and b["b0"] < a["b1"] + margin - 1e-7
                if axis_overlap and depth_overlap:
                    plane = "沿墙/高度" if host in WALL_PANELS else "平面 X/Y"
                    issues.err(
                        "CLASH_" + host,
                        "板件 %s 上 %s 与 %s 在%s方向净距不足 %g mm（外廓相碰或过近）；"
                        "调整位置，或在确属设计嵌套/贴合时用自定义预埋件并设 check_clash=false"
                        % (host, a["label"], b["label"], plane, margin),
                    )
    return len(issues.errors) - before


def compute_net_volumes(geom, openings, cuts_by_host):
    volumes = {}
    L, W, H, t, b, r = (
        geom["L"],
        geom["W"],
        geom["H"],
        geom["t"],
        geom["b"],
        geom["r"],
    )
    clear_h = geom["clear_h"]
    # slabs
    for pid, thick in (("P01", b), ("P02", r)):
        gross = L * W * thick / 1e9
        removed = 0.0
        for cut in cuts_by_host.get(pid, []):
            size = cut["size"]
            area = math.pi * size * size / 4.0 if cut["shape"] == "circle" else size * size
            removed += area * thick / 1e9
        volumes[pid] = max(0.0, gross - removed)
    # walls
    axis_len = {"P03": L, "P04": L, "P05": W - 2.0 * t, "P06": W - 2.0 * t}
    for pid in WALL_PANELS:
        gross = axis_len[pid] * t * clear_h / 1e9
        removed = 0.0
        for op in openings:
            if op["panel"] == pid:
                removed += op["width_mm"] * op["height_mm"] * t / 1e9
        for cut in cuts_by_host.get(pid, []):
            removed += cut["size"] * cut["size"] * t / 1e9
        volumes[pid] = max(0.0, gross - removed)
    return volumes


def build_seams(geom):
    L, W, t, clear_h = geom["L"], geom["W"], geom["t"], geom["clear_h"]
    seams = []
    for slab in ("P01", "P02"):
        for wall in WALL_PANELS:
            length = L if wall in ("P03", "P04") else (W - 2.0 * t)
            seams.append(
                {
                    "a": slab,
                    "b": wall,
                    "interface": "水平拼缝（板-墙）",
                    "contact_area_m2": r3(length * t / 1e6),
                    "nominal_gap_mm": 0.0,
                }
            )
    for long_wall in ("P03", "P04"):
        for short_wall in ("P05", "P06"):
            seams.append(
                {
                    "a": long_wall,
                    "b": short_wall,
                    "interface": "竖向拼缝（长墙-短墙）",
                    "contact_area_m2": r3(t * clear_h / 1e6),
                    "nominal_gap_mm": 0.0,
                }
            )
    return seams


def shift_geometry(geometry, delta):
    g = copy.deepcopy(geometry)
    for key in ("p", "q", "lo", "hi"):
        if key in g:
            g[key] = shift_pt(g[key], delta)
    if g.get("shape") == "perforated_plate":
        g["holes"] = [shift_pt(h, delta) for h in g["holes"]]
    if g.get("shape") == "rod_array":
        bars = []
        for bar in g.get("bars", []):
            shifted = copy.deepcopy(bar)
            shifted["p"] = shift_pt(bar["p"], delta)
            shifted["q"] = shift_pt(bar["q"], delta)
            bars.append(shifted)
        g["bars"] = bars
    if "center" in g:
        g["center"] = shift_pt(g["center"], delta)
    return g


def shift_cut(cut, delta):
    c = copy.deepcopy(cut)
    for key in ("p0", "p1", "lo", "hi", "center"):
        if key in c:
            c[key] = shift_pt(c[key], delta)
    return c


def shift_panel(panel_base, delta, openings, net_volume):
    p = copy.deepcopy(panel_base)
    p["bbox_mm"] = {
        "lo": shift_pt(p["bbox_mm"]["lo"], delta),
        "hi": shift_pt(p["bbox_mm"]["hi"], delta),
    }
    if "start_mm" in p:
        p["start_mm"] = shift_pt(p["start_mm"], delta)
        p["end_mm"] = shift_pt(p["end_mm"], delta)
    p["openings"] = copy.deepcopy(openings)
    p["net_volume_m3"] = r3(net_volume)
    return p


def base_panels(geom):
    L, W, H, t, b, r = geom["L"], geom["W"], geom["H"], geom["t"], geom["b"], geom["r"]
    clear_h = geom["clear_h"]
    wall_top = geom["wall_top"]
    out = []
    for pid in SLAB_PANELS:
        box = geom["panel_boxes"][pid]
        thick = b if pid == "P01" else r
        out.append(
            {
                "id": pid,
                "name": PANEL_NAMES[pid],
                "kind": "Floor",
                "origin": "box",
                "thickness_mm": r3(thick),
                "bbox_mm": {"lo": box["lo"][:], "hi": box["hi"][:]},
                "level_mm": r3(0.0 if pid == "P01" else wall_top),
                "thickness_axis": "Z",
            }
        )
    for pid in WALL_PANELS:
        wall = geom["walls"][pid]
        box = geom["panel_boxes"][pid]
        out.append(
            {
                "id": pid,
                "name": PANEL_NAMES[pid],
                "kind": "Wall",
                "origin": "box",
                "axis": wall["axis"],
                "axis_min_mm": r3(wall["axis_min"]),
                "axis_max_mm": r3(wall["axis_max"]),
                "across_center_mm": r3(wall["across_center"]),
                "thickness_mm": r3(t),
                "height_mm": r3(clear_h),
                "base_level_mm": r3(b),
                "top_level_mm": r3(wall_top),
                "wall_layers_mm": [r3(v) for v in geom.get("wall_layers", [t])],
                "shell_thickness_mm": r3(geom.get("shell_t", 0.0)),
                "core_thickness_mm": r3(geom.get("core_w", t)),
                "start_mm": wall_point(wall, wall["axis_min"], wall["across_center"], b),
                "end_mm": wall_point(wall, wall["axis_max"], wall["across_center"], b),
                "bbox_mm": {"lo": box["lo"][:], "hi": box["hi"][:]},
            }
        )
    # keep canonical order P01..P06
    out.sort(key=lambda item: PANEL_IDS.index(item["id"]))
    return out


def error_plan(raw, issues):
    return {
        "schema": PLAN_SCHEMA,
        "status": "ERRORS",
        "project_id": raw.get("project_id", "UNKNOWN") if isinstance(raw, dict) else "UNKNOWN",
        "units": "mm",
        "config": raw if isinstance(raw, dict) else {},
        "summary": {},
        "counts": {},
        "panels": [],
        "opening_cuts": [],
        "elements": [],
        "vertical_joints": [],
        "horizontal_joints": [],
        "mep_sleeves": [],
        "embedded_parts": [],
        "reserved_ducts": [],
        "reservations": [],
        "extra_parts": [],
        "rebar_groups": [],
        "shell_meshes": [],
        "assembly": {},
        "checks": {"errors": issues.errors, "warnings": issues.warnings, "clash_screen": {}},
    }


def generate_plan(raw):
    issues = Issues()
    try:
        cfg, norm_warnings = normalize_config(raw)
    except EimcError as exc:
        issues.err(exc.code, exc.message)
        plan = error_plan(raw, issues)
        return finalize_checks(plan, issues, cfg=None)
    for code, msg in norm_warnings:
        issues.warn(code, msg)
    try:
        geom = build_geometry(cfg)
    except EimcError as exc:
        issues.err(exc.code, exc.message)
        plan = error_plan(raw, issues)
        return finalize_checks(plan, issues, cfg=None)

    used_group = set()
    used_elements = set()
    elements = []
    features = []
    opening_cuts = []
    cuts_by_host = {"_warnings": []}

    openings, new_cuts, new_features = plan_openings(
        cfg["openings"], cfg, geom, used_group, issues
    )
    opening_cuts.extend(new_cuts)
    features.extend(new_features)

    vertical_groups = []
    for idx, entry in enumerate(cfg["vertical_joints"]):
        label = "vertical_joints[%d]" % (idx + 1)
        try:
            vertical_groups.append(
                plan_vertical_joint(
                    entry, idx, cfg, geom, used_group, used_elements, elements, features
                )
            )
        except EimcError as exc:
            issues.err("VJ:" + exc.code, "%s: %s" % (label, exc.message))

    horizontal_groups = []
    for idx, entry in enumerate(cfg["horizontal_joints"]):
        label = "horizontal_joints[%d]" % (idx + 1)
        try:
            horizontal_groups.append(
                plan_horizontal_joint(
                    entry, idx, cfg, geom, used_group, used_elements, elements, features, cuts_by_host
                )
            )
        except EimcError as exc:
            issues.err("HJ:" + exc.code, "%s: %s" % (label, exc.message))

    mep_groups = []
    for idx, entry in enumerate(cfg["mep_sleeves"]):
        label = "mep_sleeves[%d]" % (idx + 1)
        try:
            mep_groups.append(
                plan_mep_sleeve(
                    entry,
                    idx,
                    cfg,
                    geom,
                    used_group,
                    used_elements,
                    elements,
                    opening_cuts,
                    features,
                    cuts_by_host,
                )
            )
        except EimcError as exc:
            issues.err("MEP:" + exc.code, "%s: %s" % (label, exc.message))

    embedded_groups = []
    for idx, entry in enumerate(cfg["embedded_parts"]):
        label = "embedded_parts[%d]" % (idx + 1)
        try:
            embedded_groups.append(
                plan_embedded_part(
                    entry, idx, cfg, geom, used_group, used_elements, elements, features
                )
            )
        except EimcError as exc:
            issues.err("EP:" + exc.code, "%s: %s" % (label, exc.message))

    for msg in cuts_by_host.get("_warnings", []):
        issues.warn("MEP_PROTRUSION", msg)

    reserved_ducts = []
    for idx, entry in enumerate(cfg["reserved_ducts"]):
        label = "reserved_ducts[%d]" % (idx + 1)
        try:
            if not isinstance(entry, dict):
                raise EimcError("BAD_DUCT", "必须为 JSON 对象")
            reserved_ducts.append(
                plan_reserved_duct(
                    entry, idx, cfg, geom, used_group, used_elements, elements, features, issues
                )
            )
        except EimcError as exc:
            issues.err("RD:" + exc.code, "%s: %s" % (label, exc.message))

    reservations = []
    for idx, entry in enumerate(cfg["reservations"]):
        label = "reservations[%d]" % (idx + 1)
        try:
            if not isinstance(entry, dict):
                raise EimcError("BAD_RESERVATION", "必须为 JSON 对象")
            reservations.append(
                plan_reservation(
                    entry, idx, cfg, geom, used_group, used_elements, elements, features
                )
            )
        except EimcError as exc:
            issues.err("RS:" + exc.code, "%s: %s" % (label, exc.message))

    extra_parts = []
    for idx, entry in enumerate(cfg["extra_parts"]):
        label = "extra_parts[%d]" % (idx + 1)
        try:
            if not isinstance(entry, dict):
                raise EimcError("BAD_EXTRA_PART", "必须为 JSON 对象")
            extra_parts.append(
                plan_extra_part(
                    entry, idx, cfg, geom, used_group, used_elements, elements, features
                )
            )
        except EimcError as exc:
            issues.err("XP:" + exc.code, "%s: %s" % (label, exc.message))

    rebar_groups = []
    for idx, entry in enumerate(cfg["rebar_groups"]):
        label = "rebar_groups[%d]" % (idx + 1)
        try:
            if not isinstance(entry, dict):
                raise EimcError("BAD_REBAR", "必须为 JSON 对象")
            rebar_groups.append(
                plan_rebar_group(
                    entry, idx, cfg, geom, used_group, used_elements, elements, openings
                )
            )
        except EimcError as exc:
            issues.err("RB:" + exc.code, "%s: %s" % (label, exc.message))

    shell_meshes = []
    for idx, entry in enumerate(cfg["shell_meshes"]):
        label = "shell_meshes[%d]" % (idx + 1)
        try:
            if not isinstance(entry, dict):
                raise EimcError("BAD_SHELL_MESH", "必须为 JSON 对象")
            shell_meshes.append(
                plan_shell_mesh(
                    entry, idx, cfg, geom, used_group, used_elements, elements, openings, issues
                )
            )
        except EimcError as exc:
            issues.err("SM:" + exc.code, "%s: %s" % (label, exc.message))

    net_volumes = compute_net_volumes(geom, openings, cuts_by_host)

    try:
        lifting = plan_lifting_points(
            cfg, geom, net_volumes, used_group, used_elements, elements, features, issues
        )
    except EimcError as exc:
        issues.err("LP:" + exc.code, "%s: %s" % ("lifting_points", exc.message))
        lifting = {
            "enabled": True,
            "host": "P02",
            "layout": cfg["lifting"].get("layout", "auto"),
            "count": 0,
            "points": [],
        }

    clash_errors = screen_clashes(features, geom, cfg["clash_margin"], issues)

    offsets = cfg["panel_offsets"]
    exploded = any(abs(v) > EPS for pid in PANEL_IDS for v in offsets[pid])
    if exploded:
        issues.warn(
            "EXPLODED_LAYOUT",
            "assembly.panel_offsets_mm 存在非零偏移：当前为拆分/爆炸展示，不是拼装状态；"
            "把全部偏移清零后重跑 replace 即可拼回完整箱体。",
        )

    pbase = base_panels(geom)

    origin = cfg["origin"]
    panels_final = []
    for p in pbase:
        pid = p["id"]
        delta = add_pt(origin, offsets[pid])
        panels_final.append(
            shift_panel(p, delta, [op for op in openings if op["panel"] == pid], net_volumes[pid])
        )

    cuts_final = []
    for cut in opening_cuts:
        host = cut["host"]
        cuts_final.append(shift_cut(cut, add_pt(origin, offsets[host])))

    elements_final = []
    for el in elements:
        host = el.get("host")
        delta = add_pt(origin, offsets[host]) if host in PANEL_IDS else origin
        el2 = copy.deepcopy(el)
        el2["geometry"] = shift_geometry(el["geometry"], delta)
        elements_final.append(el2)

    seams = build_seams(geom)
    total_volume = sum(net_volumes.values())
    if geom.get("shell_t", 0.0) > 0:
        wall_net = sum(net_volumes[pid] for pid in WALL_PANELS)
        shell_volume = wall_net * (2.0 * geom["shell_t"] / geom["t"])
        core_volume = total_volume - shell_volume
    else:
        shell_volume = 0.0
        core_volume = total_volume

    plan = {
        "schema": PLAN_SCHEMA,
        "app_tag": APP_TAG,
        "status": "OK",
        "project_id": cfg["project_id"],
        "units": "mm",
        "config": {
            "schema_version": SCHEMA_VERSION,
            "project_id": cfg["project_id"],
            "origin_mm": [r3(v) for v in origin],
            "box_mm": {k: r3(v) for k, v in cfg["box"].items()},
            "wall_layers_mm": [r3(v) for v in cfg.get("wall_layers", [cfg["box"]["wall"]])],
            "assembly": {
                "joint_scheme": cfg["joint_scheme"],
                "panel_offsets_mm": {k: [r3(x) for x in v] for k, v in offsets.items()},
            },
            "edge_margin_mm": r3(cfg["edge_margin"]),
            "clash_margin_mm": r3(cfg["clash_margin"]),
            "legacy_converted": bool(cfg["legacy_converted"]),
        },
        "summary": {
            "box_mm": {k: r3(v) for k, v in cfg["box"].items()},
            "wall_layers_mm": [r3(v) for v in cfg.get("wall_layers", [cfg["box"]["wall"]])],
            "shell_thickness_mm": r3(geom.get("shell_t", 0.0)),
            "core_thickness_mm": r3(geom.get("core_w", cfg["box"]["wall"])),
            "clear_width_mm": r3(geom["clear_w"]),
            "clear_height_mm": r3(geom["clear_h"]),
            "panel_count": len(panels_final),
            "element_count": len(elements_final),
            "opening_count": len(openings),
            "opening_cut_count": len(cuts_final),
            "vertical_joint_count": len(vertical_groups),
            "horizontal_joint_count": len(horizontal_groups),
            "mep_sleeve_count": len(mep_groups),
            "embedded_part_count": len(embedded_groups),
            "reserved_duct_count": len(reserved_ducts),
            "reservation_count": len(reservations),
            "extra_part_count": len(extra_parts),
            "rebar_group_count": len(rebar_groups),
            "shell_mesh_count": len(shell_meshes),
            "lifting_point_count": lifting.get("count", 0),
            "lifting_total_mass_kg": lifting.get("total_mass_kg", 0.0),
            "lifting_required_wll_kg": lifting.get("wll_required_kg", 0.0),
            "lifting_selected_wll_kg": lifting.get("wll_selected_kg", 0.0),
            "lifting_utilization": lifting.get("utilization", 0.0),
            "total_net_concrete_m3": r3(total_volume),
            "total_shell_volume_m3": r3(shell_volume),
            "total_core_concrete_m3": r3(core_volume),
            "assembly_state": "exploded" if exploded else "assembled",
        },
        "counts": {
            "panels": len(panels_final),
            "elements": len(elements_final),
            "opening_cuts": len(cuts_final),
            "vertical_joints": len(vertical_groups),
            "horizontal_joints": len(horizontal_groups),
            "mep_sleeves": len(mep_groups),
            "embedded_parts": len(embedded_groups),
            "reserved_ducts": len(reserved_ducts),
            "reservations": len(reservations),
            "extra_parts": len(extra_parts),
            "rebar_groups": len(rebar_groups),
            "shell_meshes": len(shell_meshes),
            "lifting_points": lifting.get("count", 0),
        },
        "panels": panels_final,
        "opening_cuts": cuts_final,
        "elements": elements_final,
        "vertical_joints": vertical_groups,
        "horizontal_joints": horizontal_groups,
        "mep_sleeves": mep_groups,
        "embedded_parts": embedded_groups,
        "reserved_ducts": reserved_ducts,
        "reservations": reservations,
        "extra_parts": extra_parts,
        "rebar_groups": rebar_groups,
        "shell_meshes": shell_meshes,
        "lifting_points": lifting,
        "assembly": {
            "state": "exploded" if exploded else "assembled",
            "joint_scheme": cfg["joint_scheme"],
            "panel_offsets_mm": {k: [r3(x) for x in v] for k, v in offsets.items()},
            "seams": seams,
        },
        "checks": {
            "errors": issues.errors,
            "warnings": issues.warnings,
            "clash_screen": {
                "features": len(features),
                "clash_margin_mm": r3(cfg["clash_margin"]),
                "errors": clash_errors,
            },
        },
    }
    return finalize_checks(plan, issues, cfg)


def finalize_checks(plan, issues, cfg):
    # standard warning first, de-duplicated
    existing = {(w["code"], w["message"]) for w in issues.warnings}
    if STANDARD_WARNING not in existing:
        issues.warnings.insert(0, {"code": STANDARD_WARNING[0], "message": STANDARD_WARNING[1]})
    plan["status"] = "OK" if not issues.errors else "ERRORS"
    plan["checks"]["errors"] = list(issues.errors)
    plan["checks"]["warnings"] = list(issues.warnings)
    plan["checks"]["error_count"] = len(issues.errors)
    plan["checks"]["warning_count"] = len(issues.warnings)
    return plan


# ---------------------------------------------------------------------------
# Output: BOM, report, CLI
# ---------------------------------------------------------------------------


def build_bom_rows(plan):
    rows = []
    for p in plan.get("panels", []):
        lo, hi = p["bbox_mm"]["lo"], p["bbox_mm"]["hi"]
        size = "%g×%g×%g" % (hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2])
        if p["kind"] == "Wall":
            layers = p.get("wall_layers_mm") or [p["thickness_mm"]]
            if len(layers) > 1:
                spec = "%s 墙 厚%g（%s）净高%g" % (
                    "沿X" if p.get("axis") == "X" else "沿Y",
                    p["thickness_mm"],
                    "+".join("%g" % v for v in layers),
                    p["height_mm"],
                )
            else:
                spec = "%s 墙 厚%g 净高%g" % (
                    "沿X" if p.get("axis") == "X" else "沿Y",
                    p["thickness_mm"],
                    p["height_mm"],
                )
        else:
            spec = "%s 板 厚%g" % ("底板" if p["id"] == "P01" else "顶板", p["thickness_mm"])
        op_ids = ",".join(op["id"] for op in p.get("openings", [])) or "无"
        rows.append(
            {
                "类别": "预制板",
                "编号": p["id"],
                "所属板件": p["id"],
                "规格说明": "%s；外廓 %s mm；洞口: %s" % (spec, size, op_ids),
                "构件数": 1,
                "净体积_m3": "%.4f" % p["net_volume_m3"],
                "备注": p["name"],
            }
        )
    el_by_group = {}
    for el in plan.get("elements", []):
        el_by_group.setdefault(el["group"], []).append(el)
    for g in plan.get("vertical_joints", []):
        spec = "波纹管 Φ%g/Φ%g；套筒 Φ%g/Φ%g L=%g；插筋 Φ%g [%g,%g]；u=%g%s" % (
            g["duct_outer_d_mm"],
            g["duct_inner_d_mm"],
            g["sleeve_outer_d_mm"],
            g["sleeve_inner_d_mm"],
            g["sleeve_length_mm"],
            g["starter_bar_d_mm"],
            g["starter_bar_bottom_mm"],
            g["starter_bar_top_mm"],
            g["u_mm"],
            "；含端板/导向板" if g["include_plates"] else "",
        )
        rows.append(
            {
                "类别": "竖向连接",
                "编号": g["id"],
                "所属板件": g["panel"],
                "规格说明": spec,
                "构件数": len(el_by_group.get(g["id"], [])),
                "净体积_m3": "",
                "备注": g.get("note", ""),
            }
        )
    for g in plan.get("horizontal_joints", []):
        spec = "U%g×%g×%g；PBL 孔Φ%g@%g ×%d；拉杆Φ%g；端=%s；u=%g；z=%s" % (
            g["u_width_mm"],
            g["u_depth_mm"],
            g["steel_t_mm"],
            g["pbl_hole_d_mm"],
            g["hole_pitch_mm"],
            g["pbl_hole_count"],
            g["pbl_bar_d_mm"],
            g["end"],
            g["u_center_mm"],
            g["z_range_mm"],
        )
        rows.append(
            {
                "类别": "水平连接",
                "编号": g["id"],
                "所属板件": g["panel"],
                "规格说明": spec,
                "构件数": len(el_by_group.get(g["id"], [])),
                "净体积_m3": "",
                "备注": g.get("note", ""),
            }
        )
    for g in plan.get("mep_sleeves", []):
        loc = ", ".join("%s=%s" % (k, v) for k, v in g["location"].items())
        spec = "管Φ%g；套筒Φ%g/Φ%g L=%g；%s；%s" % (
            g["pipe_od_mm"],
            g["sleeve_outer_d_mm"],
            g["sleeve_inner_d_mm"],
            g["length_mm"],
            "开洞 %s×Φ%g" % (g["cut_mode"], g["cut_size_mm"])
            if g["cut_size_mm"] is not None
            else "不切洞（仅埋套管）",
            loc,
        )
        rows.append(
            {
                "类别": "预留管线",
                "编号": g["id"],
                "所属板件": g["host"],
                "规格说明": spec,
                "构件数": len(el_by_group.get(g["id"], [])),
                "净体积_m3": "",
                "备注": ("%s %s" % (g["system"], g.get("note", ""))).strip(),
            }
        )
    for g in plan.get("embedded_parts", []):
        rows.append(
            {
                "类别": "自定义预埋件",
                "编号": g["id"],
                "所属板件": g["host"] or "未指定",
                "规格说明": "形状=%s；类别=%s" % (g["shape"], g["category"]),
                "构件数": len(el_by_group.get(g["id"], [])),
                "净体积_m3": "",
                "备注": g.get("note", ""),
            }
        )
    for g in plan.get("reserved_ducts", []):
        rows.append(
            {
                "类别": "预留波纹管",
                "编号": g["id"],
                "所属板件": g["panel"],
                "规格说明": "Φ%g/Φ%g；z=%g~%g；平面(%g,%g)；单侧余量%g"
                % (
                    g["outer_d_mm"],
                    g["inner_d_mm"],
                    g["z0_mm"],
                    g["z1_mm"],
                    g["x_mm"],
                    g["y_mm"],
                    g["side_clear_mm"],
                ),
                "构件数": len(el_by_group.get(g["id"], [])),
                "净体积_m3": "",
                "备注": g.get("note", ""),
            }
        )
    for g in plan.get("reservations", []):
        rows.append(
            {
                "类别": "预留块/孔",
                "编号": g["id"],
                "所属板件": g["host"],
                "规格说明": "形状=%s；用途=%s" % (g["shape"], g["purpose"] or "预留"),
                "构件数": len(el_by_group.get(g["id"], [])),
                "净体积_m3": "",
                "备注": g.get("note", ""),
            }
        )
    for g in plan.get("extra_parts", []):
        rows.append(
            {
                "类别": "附属构件",
                "编号": g["id"],
                "所属板件": g["host"] or "未指定",
                "规格说明": "类型=%s；Revit 类别=%s" % (g["kind"], g["category"]),
                "构件数": len(el_by_group.get(g["id"], [])),
                "净体积_m3": "",
                "备注": g.get("note", ""),
            }
        )
    for g in plan.get("rebar_groups", []):
        rows.append(
            {
                "类别": "配筋组(直筋示意)",
                "编号": g["id"],
                "所属板件": g["host"],
                "规格说明": "Φ%g ×%d 根；主向 %s，分布向 %s；固定=%g"
                % (
                    g["bar_d_mm"],
                    g["bar_count"],
                    g["run_axis"],
                    g["dist_axis"],
                    g["fixed_mm"],
                ),
                "构件数": len(el_by_group.get(g["id"], [])),
                "净体积_m3": "",
                "备注": ("层位=%s；%s" % (g.get("layer", ""), g.get("note", ""))).strip("；"),
            }
        )
    for g in plan.get("shell_meshes", []):
        rows.append(
            {
                "类别": "模壳网",
                "编号": g["id"],
                "所属板件": g["panel"],
                "规格说明": "Φ%g@%g；面=%s；%d 层；保护层=%g；钢筋段=%d"
                % (
                    g["dia_mm"],
                    g["pitch_mm"],
                    g["face"],
                    g["layers"],
                    g["cover_mm"],
                    g["bar_count"],
                ),
                "构件数": len(el_by_group.get(g["id"], [])),
                "净体积_m3": "",
                "备注": g.get("note", ""),
            }
        )
    lifting = plan.get("lifting_points") or {}
    if lifting.get("enabled"):
        plate = lifting.get("plate_mm", [0, 0, 0])
        for p in lifting.get("points", []):
            rows.append(
                {
                    "类别": "吊点",
                    "编号": p["id"],
                    "所属板件": lifting.get("host", "P02"),
                    "规格说明": "顶面吊点；平面(%g,%g)；预埋板 %g×%g×%g；"
                    "单点反力 %.1f kg；设计拉力 %.1f kg；WLL %g kg；利用率 %.1f%%"
                    % (
                        p["x_mm"],
                        p["y_mm"],
                        plate[0],
                        plate[1],
                        plate[2],
                        p["reaction_kg"],
                        p["sling_tension_kg"],
                        p["wll_kg"],
                        p["utilization"] * 100.0,
                    ),
                    "构件数": 1,
                    "净体积_m3": "",
                    "备注": p.get("note", ""),
                }
            )
    return rows


def write_bom(plan, path):
    rows = build_bom_rows(plan)
    fields = ["类别", "编号", "所属板件", "规格说明", "构件数", "净体积_m3", "备注"]
    with io.open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return rows


def build_report(plan):
    lines = []
    lines.append("# EI-MC 箱体几何规划报告")
    lines.append("")
    project_id = plan.get("project_id", "UNKNOWN")
    status = plan.get("status", "UNKNOWN")
    lines.append("- 项目编号：`%s`" % project_id)
    lines.append("- 规划状态：**%s**（%s）" % (status, "离线校验通过" if status == "OK" else "存在阻断错误"))
    s = plan.get("summary", {})
    if s:
        lines.append(
            "- 箱体：%g×%g×%g mm，墙厚 %g，底板 %g，顶板 %g，净空宽×高 %g×%g mm"
            % (
                s["box_mm"]["length"],
                s["box_mm"]["width"],
                s["box_mm"]["height"],
                s["box_mm"]["wall"],
                s["box_mm"]["bottom"],
                s["box_mm"]["roof"],
                s["clear_width_mm"],
                s["clear_height_mm"],
            )
        )
        layers = s.get("wall_layers_mm") or [s["box_mm"]["wall"]]
        if len(layers) > 1:
            lines.append(
                "- 墙板分层（由外到内）：%s mm；后浇净腔 %g mm；模壳体积约 %.3f m³，后浇芯体积约 %.3f m³（按墙板净体积比例拆分）"
                % (
                    "+".join("%g" % v for v in layers),
                    s.get("core_thickness_mm", s["box_mm"]["wall"]),
                    s.get("total_shell_volume_m3", 0.0),
                    s.get("total_core_concrete_m3", s.get("total_net_concrete_m3", 0.0)),
                )
            )
        lines.append(
            "- 数量：板件 %d，细部几何元素 %d，原生洞口切割 %d；竖向接头 %d，水平接头 %d，预留管线 %d，自定义预埋件 %d；"
            "预留波纹管 %d，预留块/孔 %d，附属构件 %d，配筋组 %d，模壳网 %d，吊点 %d"
            % (
                s["panel_count"],
                s["element_count"],
                s["opening_cut_count"],
                s["vertical_joint_count"],
                s["horizontal_joint_count"],
                s["mep_sleeve_count"],
                s["embedded_part_count"],
                s.get("reserved_duct_count", 0),
                s.get("reservation_count", 0),
                s.get("extra_part_count", 0),
                s.get("rebar_group_count", 0),
                s.get("shell_mesh_count", 0),
                s.get("lifting_point_count", 0),
            )
        )
        lines.append(
            "- 装配状态：**%s**；板件净混凝土体积合计 %.3f m³（已扣门窗、板洞与管线方洞，仅供备料参考）"
            % (
                "已拼装（零偏移）" if s["assembly_state"] == "assembled" else "拆分/爆炸展示",
                s["total_net_concrete_m3"],
            )
        )
    lines.append("")
    checks = plan.get("checks", {})
    errors = checks.get("errors", [])
    warnings = checks.get("warnings", [])
    lines.append("## 阻断错误（%d）" % len(errors))
    lines.append("")
    if errors:
        for item in errors:
            lines.append("- `%s` %s" % (item["code"], item["message"]))
    else:
        lines.append("- 无。")
    lines.append("")
    lines.append("## 提醒与工程边界（%d）" % len(warnings))
    lines.append("")
    if warnings:
        for item in warnings:
            lines.append("- `%s` %s" % (item["code"], item["message"]))
    else:
        lines.append("- 无。")
    lines.append("")
    panels = plan.get("panels", [])
    if panels:
        lines.append("## 板件清单")
        lines.append("")
        lines.append("| 编号 | 名称 | Revit 类别 | 厚度/净高 mm | 净体积 m³ | 洞口 |")
        lines.append("|---|---|---|---|---|---|")
        for p in panels:
            if p["kind"] == "Wall":
                layers = p.get("wall_layers_mm") or [p["thickness_mm"]]
                if len(layers) > 1:
                    dim = "厚 %g（%s）/ 净高 %g" % (
                        p["thickness_mm"],
                        "+".join("%g" % v for v in layers),
                        p["height_mm"],
                    )
                else:
                    dim = "厚 %g / 净高 %g" % (p["thickness_mm"], p["height_mm"])
            else:
                dim = "厚 %g" % p["thickness_mm"]
            ops = ", ".join("%s(%s)" % (o["id"], o["type"]) for o in p.get("openings", [])) or "—"
            lines.append(
                "| %s | %s | %s | %s | %.4f | %s |"
                % (p["id"], p["name"], p["kind"], dim, p["net_volume_m3"], ops)
            )
        lines.append("")
    lifting = plan.get("lifting_points") or {}
    if lifting.get("enabled") and lifting.get("points"):
        lines.append("## 吊点方案与重量分配")
        lines.append("")
        plate = lifting.get("plate_mm", [0, 0, 0])
        lines.append(
            "- 吊点位置：顶板 `%s` 顶面，共 **%d** 个，布置方式 `%s`，对中方式 `%s`；"
            "预埋板示意 %g×%g×%g mm，埋深 %g mm，边缘净距 %g mm"
            % (
                lifting.get("host", "P02"),
                lifting.get("count", 0),
                lifting.get("layout", ""),
                lifting.get("center_mode", ""),
                plate[0],
                plate[1],
                plate[2],
                lifting.get("embed_depth_mm", 0.0),
                lifting.get("edge_margin_mm", 0.0),
            )
        )
        if lifting.get("auto_inset_mm") is not None:
            lines.append(
                "- 自动布置内缩距：距顶板边 %g mm（X/Y 两向）；最小点距要求 %g mm"
                % (lifting.get("auto_inset_mm"), lifting.get("spacing_min_mm", 0.0))
            )
        com = lifting.get("com_local_mm", [0, 0, 0])
        com_w = lifting.get("com_world_mm", [0, 0, 0])
        lines.append(
            "- 箱体总重：**%.1f kg**（混凝土 %.1f kg + 附加 %.1f kg）；密度 %g kg/m³；"
            "重心（局部）(%.1f, %.1f, %.1f) mm，世界坐标 (%.1f, %.1f, %.1f) mm"
            % (
                lifting.get("total_mass_kg", 0.0),
                lifting.get("concrete_mass_kg", 0.0),
                lifting.get("extra_mass_kg", 0.0),
                lifting.get("density_kg_m3", 0.0),
                com[0],
                com[1],
                com[2],
                com_w[0],
                com_w[1],
                com_w[2],
            )
        )
        lines.append(
            "- 荷载系数：动力 %g × 不均匀 %g，吊索角 %g°；单点最大所需 WLL **%.1f kg**，"
            "选型 WLL **%g kg**，利用率 **%.1f%%**，控制点 `%s`，总吊装能力 %g kg"
            % (
                lifting.get("dynamic_factor", 1.0),
                lifting.get("uneven_factor", 1.0),
                lifting.get("sling_angle_deg", 90.0),
                lifting.get("wll_required_kg", 0.0),
                lifting.get("wll_selected_kg") or 0.0,
                lifting.get("utilization", 0.0) * 100.0,
                lifting.get("governing_point", ""),
                lifting.get("total_capacity_kg", 0.0),
            )
        )
        lines.append(
            "- 模型边界：吊点为顶板预埋板/吊环座示意体（单 box），只做方案级重量、重心、"
            "反力与 WLL 估算；锚固、吊耳、焊缝、吊索具及吊装专项验算须由设计人复核。"
        )
        if lifting.get("note"):
            lines.append("- 备注：%s" % lifting["note"])
        lines.append("")
        lines.append("### 各板重量与重心")
        lines.append("")
        lines.append("| 板件 | 净体积 m³ | 混凝土重 kg | 附加重 kg | 合计重 kg | 占比 | 局部重心 (x, y, z) mm |")
        lines.append("|---|---|---|---|---|---|---|")
        for row in lifting.get("panel_weights", []):
            c = row.get("centroid_local_mm", [0, 0, 0])
            lines.append(
                "| %s | %.4f | %.1f | %.1f | %.1f | %.1f%% | (%.1f, %.1f, %.1f) |"
                % (
                    row["panel"],
                    row.get("net_volume_m3", 0.0),
                    row.get("concrete_mass_kg", 0.0),
                    row.get("extra_mass_kg", 0.0),
                    row.get("total_mass_kg", 0.0),
                    row.get("share", 0.0) * 100.0,
                    c[0],
                    c[1],
                    c[2],
                )
            )
        lines.append("")
        lines.append("### 吊点反力与选型")
        lines.append("")
        lines.append(
            "| 编号 | 局部坐标 (x, y) mm | 世界坐标 (x, y, z) mm | 反力 kg | 设计竖向荷载 kg | 吊索拉力 kg | 选型 WLL kg | 利用率 | 备注 |"
        )
        lines.append("|---|---|---|---|---|---|---|---|---|")
        for p in lifting.get("points", []):
            w = p.get("world_xyz_mm", [0, 0, 0])
            lines.append(
                "| %s | (%.1f, %.1f) | (%.1f, %.1f, %.1f) | %.1f | %.1f | %.1f | %g | %.1f%% | %s |"
                % (
                    p["id"],
                    p["x_mm"],
                    p["y_mm"],
                    w[0],
                    w[1],
                    w[2],
                    p["reaction_kg"],
                    p["design_vertical_load_kg"],
                    p["sling_tension_kg"],
                    p["wll_kg"],
                    p["utilization"] * 100.0,
                    p.get("note", "") or "—",
                )
            )
        lines.append("")
    if (
        plan.get("vertical_joints")
        or plan.get("horizontal_joints")
        or plan.get("mep_sleeves")
        or plan.get("embedded_parts")
        or plan.get("reserved_ducts")
        or plan.get("reservations")
        or plan.get("extra_parts")
        or plan.get("rebar_groups")
        or plan.get("shell_meshes")
    ):
        lines.append("## 连接与预留部件")
        lines.append("")
        for g in plan.get("vertical_joints", []):
            lines.append(
                "- 竖向接头 `%s`（%s，u=%g）：波纹管 Φ%g/Φ%g，套筒 Φ%g/Φ%g L=%g，插筋 Φ%g [%g,%g]%s"
                % (
                    g["id"],
                    g["panel"],
                    g["u_mm"],
                    g["duct_outer_d_mm"],
                    g["duct_inner_d_mm"],
                    g["sleeve_outer_d_mm"],
                    g["sleeve_inner_d_mm"],
                    g["sleeve_length_mm"],
                    g["starter_bar_d_mm"],
                    g["starter_bar_bottom_mm"],
                    g["starter_bar_top_mm"],
                    "，含端板/导向板" if g["include_plates"] else "",
                )
            )
        for g in plan.get("horizontal_joints", []):
            lines.append(
                "- 水平接头 `%s`（%s，%s 端，u=%g，z=%s）：U%g×%g×%g，PBL 孔Φ%g@%g ×%d，拉杆 Φ%g"
                % (
                    g["id"],
                    g["panel"],
                    g["end"],
                    g["u_center_mm"],
                    g["z_range_mm"],
                    g["u_width_mm"],
                    g["u_depth_mm"],
                    g["steel_t_mm"],
                    g["pbl_hole_d_mm"],
                    g["hole_pitch_mm"],
                    g["pbl_hole_count"],
                    g["pbl_bar_d_mm"],
                )
            )
        for g in plan.get("mep_sleeves", []):
            loc = ", ".join("%s=%s" % (k, v) for k, v in g["location"].items())
            cut = (
                "%s %g mm" % (g["cut_mode"], g["cut_size_mm"])
                if g["cut_size_mm"] is not None
                else "不切洞"
            )
            lines.append(
                "- 预留管线 `%s`（%s，%s）：管Φ%g，套筒Φ%g/Φ%g L=%g，开洞=%s，位置 %s"
                % (
                    g["id"],
                    g["host"],
                    g["system"] or "未注明系统",
                    g["pipe_od_mm"],
                    g["sleeve_outer_d_mm"],
                    g["sleeve_inner_d_mm"],
                    g["length_mm"],
                    cut,
                    loc,
                )
            )
        for g in plan.get("embedded_parts", []):
            lines.append(
                "- 自定义预埋件 `%s`（%s，%s）：形状=%s，类别=%s"
                % (g["id"], g["host"] or "未指定宿主", g["note"] or "无备注", g["shape"], g["category"])
            )
        for g in plan.get("reserved_ducts", []):
            lines.append(
                "- 预留波纹管 `%s`（%s）：Φ%g/Φ%g，z=%g~%g，平面(%g,%g)，单侧余量 %g mm%s"
                % (
                    g["id"],
                    g["panel"],
                    g["outer_d_mm"],
                    g["inner_d_mm"],
                    g["z0_mm"],
                    g["z1_mm"],
                    g["x_mm"],
                    g["y_mm"],
                    g["side_clear_mm"],
                    "，墙外/翼墙复核" if g.get("allow_outside_panel") else "",
                )
            )
        for g in plan.get("reservations", []):
            lines.append(
                "- 预留块/孔 `%s`（%s，%s）：形状=%s"
                % (g["id"], g["host"], g["purpose"] or g.get("note") or "预留", g["shape"])
            )
        for g in plan.get("extra_parts", []):
            lines.append(
                "- 附属构件 `%s`（%s，%s）：类型=%s，类别=%s"
                % (g["id"], g["host"] or "未指定宿主", g.get("note") or "无备注", g["kind"], g["category"])
            )
        for g in plan.get("rebar_groups", []):
            lines.append(
                "- 配筋组 `%s`（%s，直筋示意）：Φ%g ×%d 根，主向 %s，分布向 %s，固定 %g%s"
                % (
                    g["id"],
                    g["host"],
                    g["bar_d_mm"],
                    g["bar_count"],
                    g["run_axis"],
                    g["dist_axis"],
                    g["fixed_mm"],
                    "；" + g["layer"] if g.get("layer") else "",
                )
            )
        for g in plan.get("shell_meshes", []):
            lines.append(
                "- 模壳网 `%s`（%s，%s 面）：Φ%g@%g，%d 层，保护层 %g mm，钢筋段 %d"
                % (
                    g["id"],
                    g["panel"],
                    g["face"],
                    g["dia_mm"],
                    g["pitch_mm"],
                    g["layers"],
                    g["cover_mm"],
                    g["bar_count"],
                )
            )
        lines.append("")
    lines.append("## 下一步")
    lines.append("")
    lines.append("1. 若状态为 `ERRORS`：按上面错误逐条改 `settings.json`，重跑 `eimc_kernel.py`，不要写入 Revit。")
    lines.append(
        "2. 若状态为 `OK`：运行 `python scripts/make_dyn.py --plan <plan.json 绝对路径> --out <输出.dyn> --version 2022`"
        "（Revit 2019 用 `--version 2019`），生成已填好路径的 Dynamo 主图。"
    )
    lines.append("3. 在 Revit **工作副本** 中打开 `.dyn`，先用 `preview`，再改 `build`（项目无同项目标记）或 `replace`（仅重建本技能标记元素）。")
    lines.append("4. 实机验收通过前，只能称为“离线校验通过”，不得称为“Revit 实机验证”。")
    lines.append("")
    return "\n".join(lines)


def write_outputs(plan, out_dir):
    if not os.path.isdir(out_dir):
        os.makedirs(out_dir)
    plan_path = os.path.join(out_dir, "plan.json")
    bom_path = os.path.join(out_dir, "bom.csv")
    report_path = os.path.join(out_dir, "report.md")
    with io.open(plan_path, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(plan, ensure_ascii=False, indent=2, sort_keys=False))
        handle.write("\n")
    write_bom(plan, bom_path)
    with io.open(report_path, "w", encoding="utf-8") as handle:
        handle.write(build_report(plan))
        handle.write("\n")
    return plan_path, bom_path, report_path


def load_config_file(path):
    with io.open(path, "r", encoding="utf-8-sig") as handle:
        text = handle.read()
    return json.loads(text)


def main(argv=None):
    parser = argparse.ArgumentParser(description="EI-MC modular box planner / preflight validator")
    parser.add_argument("--config", required=True, help="settings.json 路径")
    parser.add_argument("--out-dir", default="eimc_out", help="输出目录（plan.json / bom.csv / report.md）")
    args = parser.parse_args(argv)
    try:
        raw = load_config_file(args.config)
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        print("读取配置失败：%s" % exc, file=sys.stderr)
        return 2
    plan = generate_plan(raw)
    plan_path, bom_path, report_path = write_outputs(plan, args.out_dir)
    summary = {
        "status": plan["status"],
        "errors": plan["checks"]["error_count"],
        "warnings": plan["checks"]["warning_count"],
        "counts": plan.get("counts", {}),
        "plan": os.path.abspath(plan_path),
        "bom": os.path.abspath(bom_path),
        "report": os.path.abspath(report_path),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if plan["status"] == "OK" else 1


if __name__ == "__main__":
    sys.exit(main())