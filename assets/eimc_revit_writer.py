# -*- coding: utf-8 -*-
"""EI-MC modular box Revit writer for Dynamo.

Revit versions: tested target API is Revit 2019+ (Dynamo 1.3.3 XML and 2.10 JSON
graphs are supplied). IronPython 2.7 compatible; also importable as text by
Python 3 based Dynamo engines (Revit 2024+ CPython) except for clr imports.

Inputs:
    IN[0]  plan.json path (string or FileObject)
    IN[1]  action: preview | build | replace | hide | isolate | reset
    IN[2]  target panel for hide/isolate: P01..P06 or all
    (A single list/tuple ["plan.json","preview","P03"] is also accepted for
     the Dynamo 1.3.3 Code Block graph.)

Output:
    Watch-friendly list of report lines. No exception is raised to Dynamo.
"""
import io
import json
import math
import os
import sys
import traceback

try:
    text_type = unicode  # noqa: F821  (IronPython 2.7)
except NameError:
    text_type = str

if r"C:\Program Files (x86)\IronPython 2.7\Lib" not in sys.path:
    sys.path.append(r"C:\Program Files (x86)\IronPython 2.7\Lib")

import clr

clr.AddReference("RevitAPI")
clr.AddReference("RevitServices")
import Autodesk.Revit.DB as DB  # noqa: E402
from RevitServices.Persistence import DocumentManager  # noqa: E402
from RevitServices.Transactions import TransactionManager  # noqa: E402
from System.Collections.Generic import List  # noqa: E402

APP_TAG = "EIMC.SKILL"
PLAN_SCHEMA = "eimc-plan/v1"
MM_PER_FOOT = 304.8
EPS = 1e-6

CATEGORY_MAP = {
    "structural_framing": DB.BuiltInCategory.OST_StructuralFraming,
    "specialty_equipment": DB.BuiltInCategory.OST_SpecialityEquipment,
}


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------


def to_text(value):
    if value is None:
        return u""
    try:
        if isinstance(value, bytes):
            return value.decode("utf-8")
    except NameError:
        pass
    if isinstance(value, text_type):
        return value
    try:
        return text_type(value)
    except Exception:
        return str(value)


def unwrap(value):
    while isinstance(value, (list, tuple)):
        if len(value) == 0:
            return None
        value = value[0]
    return value


def mm_ft(value_mm):
    return float(value_mm) / MM_PER_FOOT


def xyz(point_mm):
    return DB.XYZ(mm_ft(point_mm[0]), mm_ft(point_mm[1]), mm_ft(point_mm[2]))


def eid_value(element_id):
    if element_id is None:
        return None
    value = getattr(element_id, "Value", None)
    if value is not None:
        return int(value)
    return int(element_id.IntegerValue)


def cross(a, b):
    return [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ]


def norm(v):
    return math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])


def unit(v):
    length = norm(v)
    if length < EPS:
        raise ValueError("Zero-length vector")
    return [v[0] / length, v[1] / length, v[2] / length]


def to_list(value):
    try:
        return [item for item in value]
    except TypeError:
        return [value]


def parse_inputs(in_values):
    args = to_list(in_values) if in_values is not None else []
    if len(args) == 1 and not isinstance(args[0], (text_type, bytes)):
        try:
            args = [item for item in args[0]]
        except TypeError:
            pass
    plan_raw = args[0] if len(args) > 0 else u""
    action = to_text(args[1]).strip().lower() if len(args) > 1 else u""
    target = to_text(args[2]).strip() if len(args) > 2 else u""
    if not action:
        action = u"preview"
    return plan_raw, action, target


def resolve_path(value):
    raw = unwrap(value)
    if raw is None:
        return u""
    for attr in ("FullName", "Path", "LocalPath"):
        if hasattr(raw, attr):
            try:
                return to_text(getattr(raw, attr)).strip().strip(u'"')
            except Exception:
                pass
    return to_text(raw).strip().strip(u'"')


def load_plan(path):
    handle = io.open(path, "rb")
    try:
        raw = handle.read()
    finally:
        handle.close()
    if not isinstance(raw, text_type):
        raw = raw.decode("utf-8-sig")
    return json.loads(raw)


# ---------------------------------------------------------------------------
# Revit parameter, tagging and collection helpers
# ---------------------------------------------------------------------------


def get_comment(element):
    try:
        param = element.get_parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
        if param is not None and param.HasValue:
            return to_text(param.AsString())
    except Exception:
        pass
    return u""


def get_mark(element):
    try:
        param = element.get_parameter(DB.BuiltInParameter.ALL_MODEL_MARK)
        if param is not None and param.HasValue:
            return to_text(param.AsString())
    except Exception:
        pass
    return u""


def get_tag(element):
    comment = get_comment(element)
    if comment.startswith(APP_TAG):
        return comment
    mark = get_mark(element)
    if mark.startswith(APP_TAG):
        return mark
    return u""


def set_tag(element, project_id, key):
    tag = APP_TAG + u"|" + project_id + u"|" + key
    comment_param = None
    try:
        comment_param = element.get_parameter(DB.BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS)
    except Exception:
        comment_param = None
    if comment_param is not None and not comment_param.IsReadOnly:
        comment_param.Set(tag)
        try:
            mark = element.get_parameter(DB.BuiltInParameter.ALL_MODEL_MARK)
            if mark is not None and not mark.IsReadOnly:
                mark.Set(project_id + u"-" + key.replace(u"|", u"-"))
        except Exception:
            pass
        return tag
    # Some DirectShape categories may not expose "Comments"; use "Mark" as the
    # durable tag so replace / hide / isolate still work for those elements.
    try:
        mark = element.get_parameter(DB.BuiltInParameter.ALL_MODEL_MARK)
    except Exception:
        mark = None
    if mark is not None and not mark.IsReadOnly:
        mark.Set(tag)
        return tag
    raise ValueError(u"元素无法写入“注释”或“标记”：%s" % key)


def collect_tagged(doc, project_id, target=None):
    prefix = APP_TAG + u"|" + project_id + u"|"
    found = []
    for element in DB.FilteredElementCollector(doc).WhereElementIsNotElementType():
        tag = get_tag(element)
        if not tag.startswith(prefix):
            continue
        if target and target.lower() != u"all":
            rest = tag[len(prefix):]
            if not (rest == target or rest.startswith(target + u"|")):
                continue
        found.append(element)
    return found


def find_first(doc, class_type, predicate):
    for item in DB.FilteredElementCollector(doc).OfClass(class_type):
        try:
            if predicate(item):
                return item
        except Exception:
            pass
    return None


def find_basic_wall_type(doc):
    return find_first(
        doc,
        DB.WallType,
        lambda item: item.Kind == DB.WallKind.Basic,
    )


def find_regular_floor_type(doc):
    return find_first(
        doc,
        DB.FloorType,
        lambda item: not item.IsFoundationSlab,
    )


def find_material(doc):
    concrete = None
    concrete_any = None
    any_structural = None
    any_material = None
    for mat in DB.FilteredElementCollector(doc).OfClass(DB.Material):
        if any_material is None:
            any_material = mat
        try:
            cls = to_text(mat.MaterialClass).lower()
        except Exception:
            cls = u""
        try:
            asset_id = mat.StructuralAssetId
            has_asset = asset_id is not None and eid_value(asset_id) != -1
        except Exception:
            has_asset = False
        is_concrete = (u"concret" in cls) or (u"混凝土" in cls)
        if has_asset:
            if any_structural is None:
                any_structural = mat
            if is_concrete and concrete is None:
                concrete = mat
        if is_concrete and concrete_any is None:
            concrete_any = mat
    for candidate in (concrete, concrete_any, any_structural, any_material):
        if candidate is not None:
            return candidate
    return None


def find_or_create_level(doc, z_mm, project_id, role):
    elevation_ft = mm_ft(z_mm)
    for level in DB.FilteredElementCollector(doc).OfClass(DB.Level):
        if abs(level.Elevation - elevation_ft) < 0.5 / MM_PER_FOOT:
            return level
    level = DB.Level.Create(doc, elevation_ft)
    level.Name = u"%s_%s_%s_%d" % (APP_TAG, project_id, role, int(round(z_mm)))
    return level


def ensure_layer_type(doc, base_type, name, thickness_mm, material, layers_mm=None):
    existing = None
    try:
        existing = find_first(doc, base_type.GetType(), lambda item: to_text(item.Name) == name)
    except Exception:
        existing = None
    layer_list = list(layers_mm) if layers_mm else [float(thickness_mm)]
    if abs(sum(float(v) for v in layer_list) - float(thickness_mm)) > 0.5:
        raise ValueError(
            u"类型分层厚度之和 %.1f mm 与总厚 %.1f mm 不一致：%s"
            % (sum(float(v) for v in layer_list), float(thickness_mm), name)
        )
    if existing is not None:
        try:
            compound = existing.GetCompoundStructure()
            if compound is None:
                raise ValueError(
                    u"已存在同名类型但无法读取厚度：%s，请改名或先手工处理" % name
                )
            width_ft = compound.GetWidth()
            if abs(width_ft - mm_ft(thickness_mm)) > 0.5 / MM_PER_FOOT:
                raise ValueError(
                    u"已存在同名类型但厚度不一致：%s（现有 %.1f mm，期望 %.1f mm），请改名或先手工处理"
                    % (name, width_ft * MM_PER_FOOT, thickness_mm)
                )
            return existing
        except ValueError:
            raise
        except Exception:
            return existing
    new_type = base_type.Duplicate(name)
    if new_type is None:
        raise ValueError(u"无法复制类型：%s" % name)
    layers = List[DB.CompoundStructureLayer]()
    # Revit 组合结构只允许一个结构层（Structure）；其余层设为 Substrate，
    # 否则多结构层在真实 Revit 中可能被 API 拒绝。取最厚层作为结构层。
    struct_idx = 0
    for idx, thickness in enumerate(layer_list):
        if float(thickness) > float(layer_list[struct_idx]):
            struct_idx = idx
    substrate_fn = getattr(
        DB.MaterialFunctionAssignment,
        "Substrate",
        DB.MaterialFunctionAssignment.Structure,
    )
    for idx, thickness in enumerate(layer_list):
        function = (
            DB.MaterialFunctionAssignment.Structure
            if idx == struct_idx
            else substrate_fn
        )
        layer = DB.CompoundStructureLayer(
            mm_ft(float(thickness)),
            function,
            material.Id,
        )
        layers.Add(layer)
    compound = DB.CompoundStructure.CreateSimpleCompoundStructure(layers)
    new_type.SetCompoundStructure(compound)
    return new_type


def get_resources(doc):
    return {
        "wall_type": find_basic_wall_type(doc),
        "floor_type": find_regular_floor_type(doc),
        "material": find_material(doc),
    }


def preflight_resources(doc, plan):
    errors = []
    resources = get_resources(doc)
    if resources["wall_type"] is None:
        errors.append(u"项目缺少基本墙类型（Basic Wall / WallType.Kind=Basic）")
    if resources["floor_type"] is None:
        errors.append(u"项目缺少普通楼板类型（非基础板 FloorType）")
    if resources["material"] is None:
        errors.append(u"项目缺少任何材质，无法生成墙/板类型")
    used_categories = set()
    for element in plan.get("elements", []):
        used_categories.add(element.get("revit_category"))
    for cat_name in sorted(x for x in used_categories if x):
        if cat_name not in CATEGORY_MAP:
            errors.append(u"plan 中含未知类别：%s" % cat_name)
            continue
        cat_id = DB.ElementId(CATEGORY_MAP[cat_name])
        try:
            valid = DB.DirectShape.IsValidCategoryId(cat_id, doc)
        except Exception:
            valid = False
        if not valid:
            errors.append(u"当前项目不允许 DirectShape 使用类别：%s" % cat_name)
    return resources, errors


# ---------------------------------------------------------------------------
# Geometry builders (pure API, no document modification)
# ---------------------------------------------------------------------------


def loop_from_curves(curves):
    loop = DB.CurveLoop()
    for curve in curves:
        loop.Append(curve)
    return loop


def line_loop(points_mm):
    loop = DB.CurveLoop()
    count = len(points_mm)
    for index in range(count):
        p = points_mm[index]
        q = points_mm[(index + 1) % count]
        loop.Append(DB.Line.CreateBound(xyz(p), xyz(q)))
    return loop


def circle_curves(center_mm, radius_mm, u_axis, v_axis):
    radius = float(radius_mm)
    center = center_mm

    def point_at(angle):
        return xyz(
            [
                center[i]
                + radius * (u_axis[i] * math.cos(angle) + v_axis[i] * math.sin(angle))
                for i in range(3)
            ]
        )

    p0 = point_at(0.0)
    p1 = point_at(math.pi / 2.0)
    p2 = point_at(math.pi)
    p3 = point_at(3.0 * math.pi / 2.0)
    return [DB.Arc.Create(p0, p2, p1), DB.Arc.Create(p2, p0, p3)]


def rectangle_curve_array(lo, hi, z):
    if abs(hi[0] - lo[0]) < EPS or abs(hi[1] - lo[1]) < EPS:
        raise ValueError("Degenerate slab opening rectangle")
    points = [
        [lo[0], lo[1], z],
        [hi[0], lo[1], z],
        [hi[0], hi[1], z],
        [lo[0], hi[1], z],
    ]
    curves = DB.CurveArray()
    for index in range(4):
        p = points[index]
        q = points[(index + 1) % 4]
        curves.Append(DB.Line.CreateBound(xyz(p), xyz(q)))
    return curves


def solid_from_geometry(geometry):
    shape = geometry.get("shape")
    if shape in ("rod", "tube"):
        p = geometry["p"]
        q = geometry["q"]
        vector = [q[i] - p[i] for i in range(3)]
        length = norm(vector)
        if length < 1e-4:
            raise ValueError("Zero-length rod/tube")
        direction = unit(vector)
        ref = [1.0, 0.0, 0.0] if abs(direction[0]) < 0.9 else [0.0, 1.0, 0.0]
        u_axis = unit(cross(direction, ref))
        v_axis = cross(direction, u_axis)
        loops = List[DB.CurveLoop]()
        if shape == "rod":
            radius = float(geometry["d_mm"]) / 2.0
            loops.Add(loop_from_curves(circle_curves(p, radius, u_axis, v_axis)))
        else:
            outer = float(geometry["od_mm"]) / 2.0
            inner = float(geometry["id_mm"]) / 2.0
            if inner >= outer - EPS:
                raise ValueError("Tube inner diameter must be smaller than outer diameter")
            loops.Add(loop_from_curves(circle_curves(p, outer, u_axis, v_axis)))
            loops.Add(loop_from_curves(circle_curves(p, inner, u_axis, v_axis)))
        return DB.GeometryCreationUtilities.CreateExtrusionGeometry(
            loops, DB.XYZ(direction[0], direction[1], direction[2]), mm_ft(length)
        )

    if shape == "box":
        lo = geometry["lo"]
        hi = geometry["hi"]
        if any(hi[i] <= lo[i] + EPS for i in range(3)):
            raise ValueError("Box must have positive volume")
        points = [
            [lo[0], lo[1], lo[2]],
            [hi[0], lo[1], lo[2]],
            [hi[0], hi[1], lo[2]],
            [lo[0], hi[1], lo[2]],
        ]
        loops = List[DB.CurveLoop]()
        loops.Add(line_loop(points))
        return DB.GeometryCreationUtilities.CreateExtrusionGeometry(
            loops, DB.XYZ(0.0, 0.0, 1.0), mm_ft(hi[2] - lo[2])
        )

    if shape == "perforated_plate":
        axis = to_text(geometry.get("extrude_axis", u"X")).upper()
        lo = geometry["lo"]
        hi = geometry["hi"]
        hole_d = float(geometry.get("hole_d_mm", 0.0))
        holes = geometry.get("holes", [])
        if hole_d <= 0 or len(holes) == 0:
            raise ValueError("Perforated plate needs positive hole_d_mm and holes")
        if axis == u"X":
            points = [
                [lo[0], lo[1], lo[2]],
                [lo[0], hi[1], lo[2]],
                [lo[0], hi[1], hi[2]],
                [lo[0], lo[1], hi[2]],
            ]
            direction = DB.XYZ(1.0, 0.0, 0.0)
            length = hi[0] - lo[0]
            plane_axes = ([0.0, 1.0, 0.0], [0.0, 0.0, 1.0])
        elif axis == u"Y":
            points = [
                [lo[0], lo[1], lo[2]],
                [hi[0], lo[1], lo[2]],
                [hi[0], lo[1], hi[2]],
                [lo[0], lo[1], hi[2]],
            ]
            direction = DB.XYZ(0.0, 1.0, 0.0)
            length = hi[1] - lo[1]
            plane_axes = ([1.0, 0.0, 0.0], [0.0, 0.0, 1.0])
        elif axis == u"Z":
            points = [
                [lo[0], lo[1], lo[2]],
                [hi[0], lo[1], lo[2]],
                [hi[0], hi[1], lo[2]],
                [lo[0], hi[1], lo[2]],
            ]
            direction = DB.XYZ(0.0, 0.0, 1.0)
            length = hi[2] - lo[2]
            plane_axes = ([1.0, 0.0, 0.0], [0.0, 1.0, 0.0])
        else:
            raise ValueError("Unknown plate extrusion axis: %s" % axis)
        if length <= EPS:
            raise ValueError("Perforated plate has zero thickness")
        loops = List[DB.CurveLoop]()
        loops.Add(line_loop(points))
        for hole in holes:
            if axis == u"X":
                center = [lo[0], hole[1], hole[2]]
            elif axis == u"Y":
                center = [hole[0], lo[1], hole[2]]
            else:
                center = [hole[0], hole[1], lo[2]]
            loops.Add(
                loop_from_curves(
                    circle_curves(center, hole_d / 2.0, plane_axes[0], plane_axes[1])
                )
            )
        return DB.GeometryCreationUtilities.CreateExtrusionGeometry(
            loops, direction, mm_ft(length)
        )

    raise ValueError("Unsupported geometry shape: %s" % shape)


def solids_from_geometry(geometry):
    """Return a list of Revit solids; rod_array expands to one solid per bar."""
    if geometry.get("shape") == "rod_array":
        bars = geometry.get("bars", [])
        if not bars:
            raise ValueError("rod_array contains no bars")
        solids = []
        bar_d = geometry.get("bar_d_mm")
        for bar in bars:
            solids.append(
                solid_from_geometry(
                    {
                        "shape": "rod",
                        "p": bar["p"],
                        "q": bar["q"],
                        "d_mm": bar.get("d_mm", bar_d),
                    }
                )
            )
        return solids
    return [solid_from_geometry(geometry)]


# ---------------------------------------------------------------------------
# Actions
# ---------------------------------------------------------------------------


def validate_plan(plan):
    errors = []
    if not isinstance(plan, dict):
        return [u"plan.json 顶层不是 JSON 对象"]
    if plan.get("schema") != PLAN_SCHEMA:
        errors.append(u"plan schema 不匹配：期望 %s，实际 %r" % (PLAN_SCHEMA, plan.get("schema")))
    if plan.get("status") != "OK":
        errors.append(u"plan.json 状态不是 OK（当前 %r）；先修复 settings.json 并重跑 eimc_kernel.py" % plan.get("status"))
    for item in plan.get("checks", {}).get("errors", []):
        errors.append(u"plan 错误 %s：%s" % (item.get("code"), item.get("message")))
    if len(plan.get("panels", [])) != 6:
        errors.append(u"plan 必须包含 6 片板件 P01–P06")
    return errors


def parse_action(plan, action):
    if action in ("hide", "isolate", "reset"):
        return action, None
    if action not in ("preview", "build", "replace"):
        raise ValueError(
            u"action 仅支持 preview / build / replace / hide / isolate / reset，收到 %r" % action
        )
    return action, None


def format_plan_summary(plan):
    s = plan.get("summary", {})
    lines = [
        u"项目 %s｜箱体 %s×%s×%s mm｜装配状态 %s"
        % (
            plan.get("project_id"),
            s.get("box_mm", {}).get("length"),
            s.get("box_mm", {}).get("width"),
            s.get("box_mm", {}).get("height"),
            s.get("assembly_state"),
        ),
        u"plan 数量：板 6，细部元素 %s，洞口切割 %s；VJ %s，HJ %s，MEP %s，预埋 %s；预留管 %s，预留块 %s，附属 %s，配筋组 %s，壳网 %s，吊点 %s"
        % (
            s.get("element_count"),
            s.get("opening_cut_count"),
            s.get("vertical_joint_count"),
            s.get("horizontal_joint_count"),
            s.get("mep_sleeve_count"),
            s.get("embedded_part_count"),
            s.get("reserved_duct_count", 0),
            s.get("reservation_count", 0),
            s.get("extra_part_count", 0),
            s.get("rebar_group_count", 0),
            s.get("shell_mesh_count", 0),
            s.get("lifting_point_count", 0),
        ),
    ]
    lp = plan.get("lifting_points") or {}
    if lp.get("enabled") and lp.get("points"):
        com = lp.get("com_local_mm", [0, 0, 0])
        lines.append(
            u"吊点：顶板 %s 共 %s 个（%s/%s）；总重 %.1f kg，重心 (%.1f, %.1f, %.1f) mm；"
            u"单点所需 WLL %.1f kg，选型 %g kg，利用率 %.1f%%"
            % (
                lp.get("host", "P02"),
                lp.get("count", 0),
                lp.get("layout", ""),
                lp.get("center_mode", ""),
                lp.get("total_mass_kg", 0.0),
                com[0],
                com[1],
                com[2],
                lp.get("wll_required_kg", 0.0),
                lp.get("wll_selected_kg") or 0.0,
                lp.get("utilization", 0.0) * 100.0,
            )
        )
    return lines


def action_preview(doc, plan, resources, existing_count, resource_errors):
    lines = [u"【EIMC.SKILL】预览（不修改模型）"]
    lines.extend(format_plan_summary(plan))
    lines.append(u"Revit 版本：%s；文档：%s" % (to_text(doc.Application.VersionNumber), to_text(doc.Title)))
    lines.append(u"可写：%s；当前同项目标记元素：%d 个" % (u"否" if doc.IsReadOnly else u"是", existing_count))
    lines.append(u"资源检查：墙类型=%s；楼板类型=%s；材质=%s" % (
        to_text(resources["wall_type"].Name) if resources["wall_type"] is not None else u"缺失",
        to_text(resources["floor_type"].Name) if resources["floor_type"] is not None else u"缺失",
        to_text(resources["material"].Name) if resources["material"] is not None else u"缺失",
    ))
    if resource_errors:
        for item in resource_errors:
            lines.append(u"阻断：" + item)
    else:
        lines.append(u"资源检查通过。")
    if existing_count > 0:
        lines.append(u"提示：已有同项目标记元素；正式写入请用 action=replace（仅重建本技能标记元素）或换新项目编号。")
    else:
        lines.append(u"提示：正式写入可用 action=build；建议先在 RVT 工作副本中保存。")
    lines.append(u"离线边界：此预览只检查项目资源与计划数据，不是结构或碰撞审批。")
    return lines


def create_elements(doc, plan, action, resources):
    project_id = to_text(plan["project_id"])
    config_box = plan.get("config", {}).get("box_mm", {})
    # prepare all direct-shape solids before touching the model
    prepared_shapes = []
    for element in plan.get("elements", []):
        geometries = solids_from_geometry(element["geometry"])
        if not geometries:
            raise ValueError(u"元素未生成任何几何：%s" % element.get("id"))
        category_name = element.get("revit_category")
        if category_name not in CATEGORY_MAP:
            raise ValueError(u"未知 Revit 类别：%s" % category_name)
        prepared_shapes.append((element, geometries, CATEGORY_MAP[category_name]))

    tm = TransactionManager.Instance
    tm.EnsureInTransaction(doc)
    tx = DB.SubTransaction(doc)
    created_ids = []
    deleted_count = 0
    try:
        tx.Start()

        existing = collect_tagged(doc, project_id)
        if action == "replace":
            for old in existing:
                try:
                    doc.Delete(old.Id)
                    deleted_count += 1
                except Exception as exc:
                    raise ValueError(u"删除旧标记元素失败：%s" % to_text(exc))
        elif existing:
            raise ValueError(
                u"已存在 %d 个本项目标记元素；先用 preview 检查，确认后用 action=replace" % len(existing)
            )

        wall_total = float(config_box.get("wall", 200))
        wall_layers = plan.get("config", {}).get("wall_layers_mm") or [wall_total]
        wall_suffix = (
            "_".join(str(int(round(float(v)))) for v in wall_layers)
            if len(wall_layers) > 1
            else str(int(round(wall_total)))
        )
        wall_type = ensure_layer_type(
            doc,
            resources["wall_type"],
            u"%s_%s_Wall_%s" % (APP_TAG, project_id, wall_suffix),
            wall_total,
            resources["material"],
            layers_mm=wall_layers,
        )
        floor_types = {}
        for panel in plan.get("panels", []):
            if panel.get("kind") == "Floor":
                key = int(round(float(panel.get("thickness_mm"))))
                floor_types[panel["id"]] = ensure_layer_type(
                    doc,
                    resources["floor_type"],
                    u"%s_%s_%s_%d" % (APP_TAG, project_id, panel["id"], key),
                    float(panel.get("thickness_mm")),
                    resources["material"],
                )

        host_elements = {}
        levels = {}
        floor_top_z = {}
        # floors first (P01/P02). Revit floors extend downward from their level,
        # so place the level/profile at the panel TOP z to occupy [lo_z, hi_z].
        for panel in plan.get("panels", []):
            if panel.get("kind") != "Floor":
                continue
            lo = panel["bbox_mm"]["lo"]
            hi = panel["bbox_mm"]["hi"]
            top_z = float(hi[2])
            floor_top_z[panel["id"]] = top_z
            level_key = round(top_z, 3)
            if level_key not in levels:
                levels[level_key] = find_or_create_level(
                    doc, top_z, project_id, u"Slab_%s" % panel["id"]
                )
            profile = rectangle_curve_array(lo, hi, top_z)
            floor = doc.Create.NewFloor(profile, floor_types[panel["id"]], levels[level_key], True)
            if floor is None:
                raise ValueError(u"创建楼板失败：%s" % panel["id"])
            set_tag(floor, project_id, panel["id"])
            host_elements[panel["id"]] = floor
            created_ids.append((panel["id"], floor.Id))

        # walls P03..P06
        for panel in plan.get("panels", []):
            if panel.get("kind") != "Wall":
                continue
            start = panel["start_mm"]
            end = panel["end_mm"]
            base_z = float(start[2])
            level_key = round(base_z, 3)
            if level_key not in levels:
                levels[level_key] = find_or_create_level(
                    doc, base_z, project_id, u"WallBase_%s" % panel["id"]
                )
            line = DB.Line.CreateBound(xyz(start), xyz(end))
            wall = DB.Wall.Create(
                doc,
                line,
                wall_type.Id,
                levels[level_key].Id,
                mm_ft(float(panel["height_mm"])),
                0.0,
                False,
                True,
            )
            if wall is None:
                raise ValueError(u"创建墙失败：%s" % panel["id"])
            try:
                DB.WallUtils.DisallowWallJoinAtEnd(wall, 0)
                DB.WallUtils.DisallowWallJoinAtEnd(wall, 1)
            except Exception as exc:
                raise ValueError(u"取消墙端自动连接失败（%s）；预制板必须保持独立，已回滚，请检查 Revit 版本" % to_text(exc))
            set_tag(wall, project_id, panel["id"])
            host_elements[panel["id"]] = wall
            created_ids.append((panel["id"], wall.Id))

        doc.Regenerate()

        # real openings
        opening_count = 0
        for cut in plan.get("opening_cuts", []):
            host = host_elements.get(cut.get("host"))
            if host is None:
                raise ValueError(u"洞口宿主未创建：%s" % cut.get("host"))
            shape = cut.get("shape")
            opening = None
            if shape == "rect" and isinstance(host, DB.Wall):
                opening = doc.Create.NewOpening(host, xyz(cut["p0"]), xyz(cut["p1"]))
            elif shape in ("circle", "rect") and isinstance(host, DB.Floor):
                z_plane = floor_top_z.get(cut.get("host"))
                if z_plane is None:
                    z_plane = float(cut.get("center", cut.get("lo", [0.0, 0.0, 0.0]))[2])
                if shape == "circle":
                    center = cut["center"]
                    center = [float(center[0]), float(center[1]), z_plane]
                    arcs = circle_curves(center, float(cut["diameter_mm"]) / 2.0, [1.0, 0.0, 0.0], [0.0, 1.0, 0.0])
                    curves = DB.CurveArray()
                    for arc in arcs:
                        curves.Append(arc)
                else:
                    lo = cut["lo"]
                    hi = cut["hi"]
                    curves = rectangle_curve_array(lo, hi, z_plane)
                opening = doc.Create.NewOpening(host, curves, True)
            else:
                raise ValueError(u"洞口类型与宿主不匹配：%s / %s" % (shape, cut.get("host")))
            if opening is None:
                raise ValueError(u"创建洞口失败：%s" % cut.get("id"))
            opening_count += 1
            created_ids.append((cut.get("id"), opening.Id))

        # direct shapes (VJ / HJ / MEP / embedded / reserved / rebar / shell mesh)
        for element, geometries, category in prepared_shapes:
            shape = DB.DirectShape.CreateElement(doc, DB.ElementId(category))
            if shape is None:
                raise ValueError(u"DirectShape 创建失败：%s" % element["id"])
            shape.ApplicationId = APP_TAG
            shape.ApplicationDataId = project_id + u"|" + to_text(element["id"])
            objects = List[DB.GeometryObject]()
            for geometry in geometries:
                objects.Add(geometry)
            shape.SetShape(objects)
            host = element.get("host")
            tag_key = (to_text(host) + u"|" + to_text(element["id"])) if host else to_text(element["id"])
            set_tag(shape, project_id, tag_key)
            created_ids.append((element["id"], shape.Id))

        doc.Regenerate()
        # post-create verification inside the same subtransaction
        missing = []
        for key, element_id in created_ids:
            if doc.GetElement(element_id) is None:
                missing.append(key)
        if missing:
            raise ValueError(u"创建后校验失败，缺少元素：%s" % u", ".join(missing))
        if tx.Commit() != DB.TransactionStatus.Committed:
            raise ValueError(u"SubTransaction 未成功提交")
    except Exception:
        try:
            if tx.GetStatus() == DB.TransactionStatus.Started:
                tx.RollBack()
        except Exception:
            pass
        raise
    finally:
        tm.TransactionTaskDone()

    return {
        "deleted": deleted_count,
        "panels": len([p for p in plan.get("panels", [])]),
        "openings": opening_count,
        "direct_shapes": len(prepared_shapes),
        "created_total": len(created_ids),
    }


def action_view(doc, plan, action, target):
    project_id = to_text(plan["project_id"])
    view = doc.ActiveView
    if view is None:
        raise ValueError(u"没有活动视图，无法执行临时隐藏/隔离")
    if action == "reset":
        target = u"all"
    if not target:
        target = u"all"
    ids = List[DB.ElementId]()
    for element in collect_tagged(doc, project_id, target):
        try:
            if element.CanBeHidden(view):
                ids.Add(element.Id)
        except Exception:
            pass
    if action != "reset" and ids.Count == 0:
        raise ValueError(u"当前视图没有找到可隐藏/隔离的标记元素，target=%s" % target)
    tm = TransactionManager.Instance
    tm.EnsureInTransaction(doc)
    tx = DB.SubTransaction(doc)
    try:
        tx.Start()
        if action == "hide":
            view.HideElementsTemporary(ids)
        elif action == "isolate":
            view.IsolateElementsTemporary(ids)
        else:
            view.DisableTemporaryViewMode(DB.TemporaryViewMode.TemporaryHideIsolate)
        tx.Commit()
    except Exception:
        try:
            if tx.GetStatus() == DB.TransactionStatus.Started:
                tx.RollBack()
        except Exception:
            pass
        raise
    finally:
        tm.TransactionTaskDone()
    return [action, target, ids.Count]


def main(in_values):
    plan_raw, action, target = parse_inputs(in_values)
    doc = DocumentManager.Instance.CurrentDBDocument
    if doc is None:
        raise ValueError(u"当前没有打开的 Revit 文档；请先在 Revit 中打开项目工作副本")
    if doc.IsFamilyDocument:
        raise ValueError(u"当前是族文档；请在 Revit 项目（.rvt 工作副本）中运行")

    plan_path = resolve_path(plan_raw)
    if action in ("hide", "isolate", "reset"):
        if not plan_path:
            # visibility only needs project_id; allow target-plan lookup failure message
            raise ValueError(u"请填写 plan.json 路径（用于读取 project_id）")
        plan = load_plan(plan_path)
        if not isinstance(plan, dict) or not plan.get("project_id"):
            raise ValueError(u"plan.json 缺少 project_id")
        result = action_view(doc, plan, action, target)
        return [
            u"【EIMC.SKILL】视图模式已更新",
            u"action=%s；target=%s；受影响元素=%d 个" % (result[0], result[1], result[2]),
        ]

    if not plan_path:
        raise ValueError(u"请把 plan.json 的绝对路径填入第一个输入节点")
    if not os.path.exists(plan_path):
        raise ValueError(u"找不到 plan.json：%s" % plan_path)

    plan = load_plan(plan_path)
    plan_errors = validate_plan(plan)
    if plan_errors:
        raise ValueError(u"plan 校验失败：\n- " + u"\n- ".join(plan_errors))

    project_id = to_text(plan["project_id"])
    existing = collect_tagged(doc, project_id)
    resources, resource_errors = preflight_resources(doc, plan)

    lines = []
    if action == "preview":
        lines.extend(action_preview(doc, plan, resources, len(existing), resource_errors))
        return lines

    if doc.IsReadOnly:
        raise ValueError(u"当前项目为只读；请另存工作副本后再写入")
    if resource_errors:
        raise ValueError(u"项目资源预检失败：\n- " + u"\n- ".join(resource_errors))
    if action == "build" and existing:
        raise ValueError(u"已存在 %d 个本项目标记元素；请改用 replace（只删除本技能标记元素后重建）" % len(existing))

    stats = create_elements(doc, plan, action, resources)
    lines.append(u"【EIMC.SKILL】写入完成")
    lines.append(u"项目=%s；action=%s；Revit=%s；文档=%s" % (project_id, action, to_text(doc.Application.VersionNumber), to_text(doc.Title)))
    lines.extend(format_plan_summary(plan))
    lines.append(
        u"已创建：板 %d，真实洞口 %d，细部 DirectShape %d；删除旧标记元素 %d 个；总计校验 %d 个新元素存在"
        % (
            stats["panels"],
            stats["openings"],
            stats["direct_shapes"],
            stats["deleted"],
            stats["created_total"],
        )
    )
    lines.append(u"标记规则：注释以 %s|%s| 开头；可按板件号隐藏/隔离并安全 rebuild。" % (APP_TAG, project_id))
    lines.append(u"请在三维视图核对类别、洞口、节点位置与碰撞；离线/脚本校验不等于结构设计或实机验收。")
    return lines


if u"IN" in globals():
    try:
        OUT = main(IN)  # noqa: F821
    except Exception as exc:  # noqa: BLE001 - Dynamo boundary must return report
        OUT = [
            u"【EIMC.SKILL】未完成",
            to_text(exc),
            to_text(traceback.format_exc()),
        ]