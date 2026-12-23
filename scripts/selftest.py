#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Offline self-tests for the eimc-revit-dynamo skill.

Runs the pure-Python kernel, validates generated Dynamo graphs, and executes the
Revit writer against a small in-memory fake RevitAPI. The fake API test catches
Python/structure errors inside the writer; it is NOT a substitute for a real
Revit run.
"""
from __future__ import print_function

import copy
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import types
import unittest
import xml.etree.ElementTree as ET

SKILL_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(SKILL_ROOT, "scripts")
ASSETS = os.path.join(SKILL_ROOT, "assets")
sys.path.insert(0, SCRIPTS)

import eimc_kernel as K  # noqa: E402
import make_dyn as M  # noqa: E402


def load_example():
    with open(os.path.join(ASSETS, "example_settings.json"), "r", encoding="utf-8") as handle:
        return json.load(handle)


def load_mc_r05():
    with open(os.path.join(ASSETS, "mc_r05_settings.json"), "r", encoding="utf-8") as handle:
        return json.load(handle)


class KernelTests(unittest.TestCase):
    def test_example_plan_ok(self):
        plan = K.generate_plan(load_example())
        self.assertEqual(plan["status"], "OK")
        self.assertEqual(plan["checks"]["error_count"], 0)
        self.assertEqual(plan["counts"]["panels"], 6)
        self.assertEqual(plan["counts"]["vertical_joints"], 2)
        self.assertEqual(plan["counts"]["horizontal_joints"], 1)
        self.assertEqual(plan["counts"]["mep_sleeves"], 2)
        self.assertEqual(plan["counts"]["embedded_parts"], 1)
        self.assertEqual(plan["summary"]["assembly_state"], "assembled")
        self.assertEqual(plan["checks"]["clash_screen"]["errors"], 0)
        vj_duct = next(e for e in plan["elements"] if e["id"] == "VJ-01_duct")
        self.assertEqual(vj_duct["geometry"]["od_mm"], 100.0)
        self.assertEqual(vj_duct["geometry"]["p"][2], 160.0)
        self.assertEqual(vj_duct["geometry"]["q"][2], 2850.0)
        pbl = next(e for e in plan["elements"] if e["id"] == "HJ-01_pbl")
        self.assertEqual(pbl["geometry"]["shape"], "perforated_plate")
        self.assertEqual(len(pbl["geometry"]["holes"]), 17)
        self.assertEqual(len([e for e in plan["elements"] if e["group"] == "HJ-01" and e["role"] == "pbl_tie_bar"]), 17)

    def test_all_six_panel_positions(self):
        plan = K.generate_plan(load_example())
        panels = {p["id"]: p for p in plan["panels"]}
        self.assertEqual(panels["P01"]["bbox_mm"]["lo"], [-2850.0, -1950.0, 0.0])
        self.assertEqual(panels["P02"]["bbox_mm"]["lo"], [-2850.0, -1950.0, 2850.0])
        self.assertEqual(panels["P03"]["start_mm"], [-2850.0, -1850.0, 160.0])
        self.assertEqual(panels["P03"]["end_mm"], [2850.0, -1850.0, 160.0])
        self.assertEqual(panels["P05"]["bbox_mm"]["lo"], [-2850.0, -1750.0, 160.0])
        self.assertEqual(panels["P06"]["bbox_mm"]["hi"], [2850.0, 1750.0, 2850.0])
        self.assertEqual(panels["P05"]["start_mm"][1], -1750.0)
        self.assertEqual(panels["P05"]["end_mm"][1], 1750.0)

    def test_legacy_r6_conversion(self):
        legacy = {
            "project_id": "M04",
            "origin_mm": [0, 0, 0],
            "box_mm": {"length": 5700, "width": 3900, "height": 3000, "wall": 200, "bottom": 160, "roof": 150},
            "openings_mm": {
                "front_door": [-1600, 900, 2100],
                "front_window": [1500, 1200, 1100, 900],
                "back_window": [0, 1200, 1100, 900],
            },
            "vertical_joint_mm": {
                "duct_outer_d": 100,
                "duct_inner_d": 80,
                "sleeve_outer_d": 70,
                "sleeve_inner_d": 34,
                "sleeve_length": 350,
                "insert_d": 20,
                "edge_x": 150,
            },
            "horizontal_joint_mm": {
                "edge_x": 150,
                "u_width": 80,
                "u_depth": 80,
                "steel_t": 8,
                "pbl_hole_d": 40,
                "pbl_bar_d": 16,
                "hole_pitch": 150,
            },
            "lift_detail_mm": {"roof_hole_d": 80},
            "load": {"density_kg_m3": 2500},
        }
        plan = K.generate_plan(legacy)
        self.assertEqual(plan["status"], "OK")
        self.assertEqual(plan["counts"]["vertical_joints"], 2)
        self.assertEqual(plan["counts"]["horizontal_joints"], 1)
        codes = [w["code"] for w in plan["checks"]["warnings"]]
        self.assertIn("LEGACY_R6_CONVERTED", codes)

    def test_clash_rejected(self):
        cfg = load_example()
        cfg["mep_sleeves"][0]["u_mm"] = 1500
        cfg["mep_sleeves"][0]["sill_mm"] = 1500
        plan = K.generate_plan(cfg)
        self.assertEqual(plan["status"], "ERRORS")
        self.assertTrue(any(e["code"] == "CLASH_P03" for e in plan["checks"]["errors"]))

    def test_opening_out_of_wall_rejected(self):
        cfg = load_example()
        cfg["openings"][0]["u_mm"] = -2800
        plan = K.generate_plan(cfg)
        self.assertEqual(plan["status"], "ERRORS")
        self.assertTrue(any("OPENING_OUT_OF_WALL" in e["code"] for e in plan["checks"]["errors"]))

    def test_bad_vertical_nesting_rejected(self):
        cfg = load_example()
        cfg["vertical_defaults_mm"]["duct_outer_d"] = 60
        plan = K.generate_plan(cfg)
        self.assertEqual(plan["status"], "ERRORS")
        self.assertTrue(any("BAD_VERTICAL_NESTING" in e["code"] for e in plan["checks"]["errors"]))

    def test_unknown_key_and_duplicate_id_rejected(self):
        cfg = load_example()
        cfg["typo_field"] = 1
        plan = K.generate_plan(cfg)
        self.assertEqual(plan["status"], "ERRORS")
        cfg = load_example()
        cfg["mep_sleeves"][0]["id"] = "VJ-01"
        plan = K.generate_plan(cfg)
        self.assertEqual(plan["status"], "ERRORS")
        self.assertTrue(any("DUP_ID" in e["code"] for e in plan["checks"]["errors"]))

    def test_wall_circle_cut_rejected(self):
        cfg = load_example()
        cfg["mep_sleeves"][0]["cut_mode"] = "circle"
        plan = K.generate_plan(cfg)
        self.assertEqual(plan["status"], "ERRORS")
        self.assertTrue(any("WALL_CIRCLE_CUT_UNSUPPORTED" in e["code"] for e in plan["checks"]["errors"]))

    def test_exploded_offsets_shift_hosted_elements(self):
        cfg = load_example()
        cfg["assembly"]["panel_offsets_mm"] = {"P03": [0, -1200, 0], "P05": [-800, 0, 0]}
        plan = K.generate_plan(cfg)
        self.assertEqual(plan["status"], "OK")
        self.assertEqual(plan["summary"]["assembly_state"], "exploded")
        duct = next(e for e in plan["elements"] if e["id"] == "VJ-01_duct")
        self.assertEqual(duct["geometry"]["p"], [-2700.0, -3050.0, 160.0])
        p03 = next(p for p in plan["panels"] if p["id"] == "P03")
        self.assertEqual(p03["bbox_mm"]["lo"][1], -3150.0)
        cut = next(c for c in plan["opening_cuts"] if c["id"] == "MS-01_cut")
        self.assertEqual(cut["p0"][1], -3050.0)

    def test_origin_shift_and_zero_offsets_stays_assembled(self):
        cfg = load_example()
        cfg["origin_mm"] = [1000, 2000, 50]
        plan = K.generate_plan(cfg)
        self.assertEqual(plan["summary"]["assembly_state"], "assembled")
        self.assertEqual(plan["panels"][0]["bbox_mm"]["lo"], [-1850.0, 50.0, 50.0])
        pbl = next(e for e in plan["elements"] if e["id"] == "HJ-01_pbl")
        self.assertEqual(pbl["geometry"]["lo"][0], 3732.0)

    def test_outputs_written_and_bom(self):
        out = tempfile.mkdtemp(prefix="eimc_kernel_")
        try:
            plan = K.generate_plan(load_example())
            paths = K.write_outputs(plan, out)
            self.assertTrue(all(os.path.exists(p) for p in paths))
            with open(paths[0], "r", encoding="utf-8") as handle:
                loaded = json.load(handle)
            self.assertEqual(loaded["schema"], "eimc-plan/v1")
            with open(paths[1], "r", encoding="utf-8-sig") as handle:
                bom = handle.read()
            self.assertIn("竖向连接", bom)
            self.assertIn("预留管线", bom)
            with open(paths[2], "r", encoding="utf-8") as handle:
                report = handle.read()
            self.assertIn("离线校验通过", report)
        finally:
            shutil.rmtree(out, ignore_errors=True)

    def test_mc_r05_plan_ok(self):
        plan = K.generate_plan(load_mc_r05())
        self.assertEqual(plan["status"], "OK")
        self.assertEqual(plan["summary"]["wall_layers_mm"], [30.0, 180.0, 30.0])
        self.assertEqual(plan["summary"]["shell_thickness_mm"], 30.0)
        self.assertEqual(plan["summary"]["core_thickness_mm"], 180.0)
        self.assertGreater(plan["summary"]["total_shell_volume_m3"], 0.0)
        self.assertGreater(plan["summary"]["total_core_concrete_m3"], 0.0)
        self.assertEqual(plan["counts"]["reserved_ducts"], 24)
        self.assertEqual(plan["counts"]["reservations"], 6)
        self.assertEqual(plan["counts"]["extra_parts"], 2)
        self.assertEqual(plan["counts"]["rebar_groups"], 5)
        self.assertEqual(plan["counts"]["shell_meshes"], 4)
        self.assertEqual(plan["counts"]["opening_cuts"], 3)
        panels = {p["id"]: p for p in plan["panels"]}
        self.assertEqual(panels["P03"]["wall_layers_mm"], [30.0, 180.0, 30.0])
        self.assertEqual(panels["P03"]["bbox_mm"]["lo"][1], -2940.0)
        self.assertEqual(panels["P05"]["bbox_mm"]["hi"][0], -1610.0)
        self.assertEqual(panels["P01"]["bbox_mm"]["lo"][2], 0.0)
        self.assertEqual(panels["P01"]["bbox_mm"]["hi"][2], 120.0)
        self.assertEqual(panels["P02"]["bbox_mm"]["lo"][2], 2890.0)
        m1 = next(g for g in plan["shell_meshes"] if g["id"] == "M1")
        self.assertGreater(m1["bar_count"], 300)
        m1_elements = [e for e in plan["elements"] if e["group"] == "M1"]
        self.assertTrue(all(e["geometry"]["shape"] == "rod_array" for e in m1_elements))
        duct = next(r for r in plan["reserved_ducts"] if r["id"] == "D01")
        self.assertAlmostEqual(duct["side_clear_mm"], 12.0, places=3)
        self.assertEqual(duct["panel"], "P03")

    def test_mc_r05_openings_clip_shell_mesh_bars(self):
        plan = K.generate_plan(load_mc_r05())
        # P03 window occupies u=[-750,450], z=[1020,2520]. Horizontal bars in
        # that z band inside group M1 must not have segments crossing the opening.
        for el in plan["elements"]:
            if el["group"] != "M1":
                continue
            for bar in el["geometry"].get("bars", []):
                p, q = bar["p"], bar["q"]
                if abs(p[1] - q[1]) < 1e-6 and abs(p[2] - q[2]) < 1e-6:
                    z = p[2]
                    if 1020.0 < z < 2520.0:
                        x0, x1 = sorted((p[0], q[0]))
                        self.assertFalse(x0 < 450.0 and x1 > -750.0)

    def test_mc_r05_requires_wall_layers_for_shell_mesh(self):
        cfg = load_mc_r05()
        del cfg["box_mm"]["wall_layers_mm"]
        plan = K.generate_plan(cfg)
        self.assertEqual(plan["status"], "ERRORS")
        self.assertTrue(any("SM:NO_WALL_LAYERS" in e["code"] for e in plan["checks"]["errors"]))

    def test_mc_r05_duct_too_wide_for_core(self):
        cfg = load_mc_r05()
        cfg["duct_defaults_mm"]["outer_d"] = 140
        plan = K.generate_plan(cfg)
        self.assertEqual(plan["status"], "ERRORS")
        self.assertTrue(any("DUCT_TOO_WIDE_FOR_CORE" in e["code"] for e in plan["checks"]["errors"]))

    def test_mc_r05_exploded_shifts_rebar_and_mesh(self):
        cfg = load_mc_r05()
        cfg["assembly"]["panel_offsets_mm"] = {"P02": [0, 0, 500], "P03": [0, -1000, 0]}
        plan = K.generate_plan(cfg)
        self.assertEqual(plan["status"], "OK")
        rebar = next(e for e in plan["elements"] if e["id"] == "S2-LOW-X")
        self.assertEqual(rebar["geometry"]["bars"][0]["p"][2], 3416.0)
        mesh = next(e for e in plan["elements"] if e["group"] == "M1")
        self.assertTrue(any(abs(bar["p"][1] + 1000.0) > 1.0 for bar in mesh["geometry"]["bars"]))

    def test_mc_r05_lifting_points_default_six(self):
        plan = K.generate_plan(load_mc_r05())
        self.assertEqual(plan["status"], "OK")
        lp = plan["lifting_points"]
        self.assertTrue(lp["enabled"])
        self.assertEqual(lp["host"], "P02")
        self.assertEqual(lp["count"], 6)
        self.assertEqual(len(lp["points"]), 6)
        self.assertEqual(plan["counts"]["lifting_points"], 6)
        self.assertEqual(plan["summary"]["lifting_point_count"], 6)
        self.assertEqual(plan["counts"]["elements"], 71)
        self.assertAlmostEqual(lp["total_mass_kg"], 38930.1, delta=0.2)
        self.assertEqual(len(lp["panel_weights"]), 6)
        avg = lp["total_mass_kg"] / 6.0
        for p in lp["points"]:
            self.assertAlmostEqual(p["reaction_kg"], avg, delta=0.2)
            self.assertEqual(p["wll_kg"], 15000.0)
        self.assertAlmostEqual(lp["wll_required_kg"], lp["wll_required_kg"], places=1)
        self.assertAlmostEqual(
            lp["wll_required_kg"], avg * 1.5 * 1.25, delta=0.5
        )
        self.assertAlmostEqual(lp["utilization"], lp["wll_required_kg"] / 15000.0, places=4)
        self.assertFalse(
            any(w["code"] == "LIFTING_HIGH_UTILIZATION" for w in plan["checks"]["warnings"])
        )
        # points follow the calculated center of mass
        cx = sum(p["x_mm"] for p in lp["points"]) / 6.0
        cy = sum(p["y_mm"] for p in lp["points"]) / 6.0
        self.assertAlmostEqual(cx, lp["com_local_mm"][0], delta=1.0)
        self.assertAlmostEqual(cy, lp["com_local_mm"][1], delta=1.0)
        # direct-shape lifting point elements sit on the roof top
        lp_elements = [e for e in plan["elements"] if e["kind"] == "lifting_point"]
        self.assertEqual(len(lp_elements), 6)
        self.assertTrue(all(e["host"] == "P02" for e in lp_elements))
        first = next(e for e in lp_elements if e["id"] == "LP-01")
        lo, hi = first["geometry"]["lo"], first["geometry"]["hi"]
        self.assertEqual(lo[2], 2940.0)
        self.assertEqual(hi[2], 3020.0)
        self.assertAlmostEqual((lo[0] + hi[0]) / 2.0, lp["points"][0]["x_mm"], delta=0.01)
        self.assertAlmostEqual((lo[1] + hi[1]) / 2.0, lp["points"][0]["y_mm"], delta=0.01)

    def test_lifting_rebalances_when_panel_extra_mass_changes(self):
        base = K.generate_plan(load_mc_r05())["lifting_points"]
        cfg = load_mc_r05()
        cfg["lifting_points"]["panel_extra_mass_kg"] = {"P06": 5000}
        plan = K.generate_plan(cfg)
        self.assertEqual(plan["status"], "OK")
        lp = plan["lifting_points"]
        self.assertAlmostEqual(lp["total_mass_kg"], base["total_mass_kg"] + 5000.0, delta=0.2)
        self.assertGreater(lp["com_local_mm"][0], base["com_local_mm"][0] + 100.0)
        self.assertAlmostEqual(lp["com_world_mm"][0], lp["com_local_mm"][0], delta=0.01)
        cx = sum(p["x_mm"] for p in lp["points"]) / 6.0
        self.assertAlmostEqual(cx, lp["com_local_mm"][0], delta=1.0)
        self.assertGreater(lp["wll_required_kg"], base["wll_required_kg"])
        # reactions are re-solved for the new COM, not copied from the base layout
        self.assertNotAlmostEqual(
            sum(p["x_mm"] * p["reaction_kg"] for p in lp["points"]) / lp["total_mass_kg"],
            base["com_local_mm"][0],
            delta=1.0,
        )
        self.assertAlmostEqual(
            sum(p["x_mm"] * p["reaction_kg"] for p in lp["points"]) / lp["total_mass_kg"],
            lp["com_local_mm"][0],
            delta=0.5,
        )
        p06 = next(row for row in lp["panel_weights"] if row["panel"] == "P06")
        self.assertEqual(p06["extra_mass_kg"], 5000.0)

    def test_lifting_manual_layout_uses_custom_ids_and_notes(self):
        cfg = load_mc_r05()
        cfg["lifting_points"].update(
            {
                "layout": "manual",
                "center_mode": "box",
                "points": [
                    {"id": "LP-A", "x_mm": -1300, "y_mm": -2300, "note": "西北"},
                    {"id": "LP-B", "x_mm": 0, "y_mm": -2300, "note": "北中"},
                    {"id": "LP-C", "x_mm": 1300, "y_mm": -2300, "note": "东北"},
                    {"id": "LP-D", "x_mm": -1300, "y_mm": 2300, "note": "西南"},
                    {"id": "LP-E", "x_mm": 0, "y_mm": 2300, "note": "南中"},
                    {"id": "LP-F", "x_mm": 1300, "y_mm": 2300, "note": "东南"},
                ],
            }
        )
        plan = K.generate_plan(cfg)
        self.assertEqual(plan["status"], "OK")
        lp = plan["lifting_points"]
        self.assertEqual([p["id"] for p in lp["points"]], ["LP-A", "LP-B", "LP-C", "LP-D", "LP-E", "LP-F"])
        self.assertEqual(lp["points"][0]["note"], "西北")
        self.assertEqual(lp["layout"], "manual")
        self.assertEqual(len(lp["points"]), 6)

    def test_lifting_manual_off_center_is_unstable(self):
        cfg = load_mc_r05()
        cfg["lifting_points"].update(
            {
                "layout": "manual",
                "points": [
                    {"x_mm": 900, "y_mm": -2300},
                    {"x_mm": 1400, "y_mm": -2300},
                    {"x_mm": 900, "y_mm": 0},
                    {"x_mm": 1400, "y_mm": 0},
                    {"x_mm": 900, "y_mm": 2300},
                    {"x_mm": 1400, "y_mm": 2300},
                ],
            }
        )
        plan = K.generate_plan(cfg)
        self.assertEqual(plan["status"], "ERRORS")
        self.assertTrue(any("LP:LIFTING_UNSTABLE" in e["code"] for e in plan["checks"]["errors"]))

    def test_lifting_wll_insufficient_is_error(self):
        cfg = load_mc_r05()
        cfg["lifting_points"]["wll_kg"] = 5000
        plan = K.generate_plan(cfg)
        self.assertEqual(plan["status"], "ERRORS")
        self.assertTrue(
            any("LP:LIFTING_WLL_INSUFFICIENT" in e["code"] for e in plan["checks"]["errors"])
        )

    def test_lifting_spacing_and_outside_roof_errors(self):
        cfg = load_mc_r05()
        cfg["lifting_points"].update(
            {
                "layout": "manual",
                "points": [
                    {"x_mm": -1000, "y_mm": -2000},
                    {"x_mm": -900, "y_mm": -2000},
                    {"x_mm": 1000, "y_mm": -2000},
                    {"x_mm": -1000, "y_mm": 2000},
                    {"x_mm": 0, "y_mm": 2000},
                    {"x_mm": 1000, "y_mm": 2000},
                ],
            }
        )
        plan = K.generate_plan(cfg)
        self.assertEqual(plan["status"], "ERRORS")
        self.assertTrue(
            any("LP:LIFTING_POINTS_TOO_CLOSE" in e["code"] for e in plan["checks"]["errors"])
        )
        cfg2 = load_mc_r05()
        cfg2["lifting_points"].update(
            {
                "layout": "manual",
                "points": [
                    {"x_mm": 1700, "y_mm": -2000},
                    {"x_mm": 0, "y_mm": -2000},
                    {"x_mm": 1000, "y_mm": -2000},
                    {"x_mm": -1000, "y_mm": 2000},
                    {"x_mm": 0, "y_mm": 2000},
                    {"x_mm": 1000, "y_mm": 2000},
                ],
            }
        )
        plan2 = K.generate_plan(cfg2)
        self.assertEqual(plan2["status"], "ERRORS")
        self.assertTrue(
            any("LP:LIFTING_POINT_OUTSIDE_ROOF" in e["code"] for e in plan2["checks"]["errors"])
        )

    def test_lifting_rejects_odd_count_and_non_roof_host(self):
        cfg = load_mc_r05()
        cfg["lifting_points"]["count"] = 5
        plan = K.generate_plan(cfg)
        self.assertEqual(plan["status"], "ERRORS")
        self.assertTrue(any("BAD_LIFTING_COUNT" in e["code"] for e in plan["checks"]["errors"]))
        cfg2 = load_mc_r05()
        cfg2["lifting_points"]["host"] = "P01"
        plan2 = K.generate_plan(cfg2)
        self.assertEqual(plan2["status"], "ERRORS")
        self.assertTrue(any("BAD_LIFTING_HOST" in e["code"] for e in plan2["checks"]["errors"]))


class GraphTests(unittest.TestCase):
    def test_shipped_graphs_valid(self):
        jpath = os.path.join(ASSETS, "EIMC_Box_Write_2022.dyn")
        with open(jpath, "r", encoding="utf-8") as handle:
            graph = json.load(handle)
        self.assertEqual(len(graph["Nodes"]), 5)
        self.assertEqual(len(graph["Connectors"]), 4)
        py = [n for n in graph["Nodes"] if n["NodeType"] == "PythonScriptNode"][0]
        self.assertEqual(len(py["Inputs"]), 3)
        compile(py["Code"], "embedded_2022", "exec")
        self.assertNotIn("__EIMC_WRITER_CODE__", py["Code"])
        ports = {}
        for node in graph["Nodes"]:
            for port in node.get("Inputs", []):
                ports[port["Id"]] = True
            for port in node.get("Outputs", []):
                ports[port["Id"]] = True
        for conn in graph["Connectors"]:
            self.assertIn(conn["Start"], ports)
            self.assertIn(conn["End"], ports)

        xpath = os.path.join(ASSETS, "EIMC_Box_Write_2019.dyn")
        root = ET.parse(xpath).getroot()
        self.assertEqual(root.get("RunType"), "Manual")
        code = root.find(".//Script").text
        compile(code, "embedded_2019", "exec")
        self.assertEqual(code, py["Code"])
        self.assertEqual(root.find(".//Dynamo.Graph.Nodes.CodeBlockNodeModel").get("CodeText"), '{"preview","","P03"};')

    def test_make_dyn_with_plan_path(self):
        out = tempfile.mkdtemp(prefix="eimc_graph_")
        try:
            cfg_path = os.path.join(out, "settings.json")
            with open(cfg_path, "w", encoding="utf-8") as handle:
                json.dump(load_example(), handle)
            plan = K.generate_plan(load_example())
            K.write_outputs(plan, out)
            plan_path = os.path.join(out, "plan.json")
            dyn_path = os.path.join(out, "EIMC_M04.dyn")
            self.assertEqual(M.main(["--plan", plan_path, "--out", dyn_path, "--action", "preview"]), 0)
            with open(dyn_path, "r", encoding="utf-8") as handle:
                graph = json.load(handle)
            strings = [n["InputValue"] for n in graph["Nodes"] if n["NodeType"] == "StringInputNode"]
            self.assertIn(plan_path, strings)
            self.assertIn("preview", strings)
            dyn2019 = os.path.join(out, "EIMC_M04_2019.dyn")
            self.assertEqual(M.main(["--version", "2019", "--plan", plan_path, "--out", dyn2019]), 0)
            root = ET.parse(dyn2019).getroot()
            code_text = root.find(".//Dynamo.Graph.Nodes.CodeBlockNodeModel").get("CodeText")
            self.assertIn("plan.json", code_text)
            self.assertTrue(code_text.startswith('{"preview","'))
        finally:
            shutil.rmtree(out, ignore_errors=True)


# ---------------------------------------------------------------------------
# Fake Revit API for writer execution tests (not a Revit kernel substitute)
# ---------------------------------------------------------------------------


def _install_fake_revit():
    clr = types.ModuleType("clr")
    clr.AddReference = lambda *args, **kwargs: None
    sys.modules["clr"] = clr

    class Enum(object):
        pass

    class BuiltInCategory(Enum):
        OST_StructuralFraming = 1126
        OST_SpecialityEquipment = 1610

    class BuiltInParameter(Enum):
        ALL_MODEL_INSTANCE_COMMENTS = 1
        ALL_MODEL_MARK = 2

    class WallKind(Enum):
        Basic = 1

    class MaterialFunctionAssignment(Enum):
        Structure = 1

    class TransactionStatus(Enum):
        Started = 1
        Committed = 3
        RolledBack = 4

    class TemporaryViewMode(Enum):
        TemporaryHideIsolate = 1

    class ElementId(object):
        InvalidElementId = None

        def __init__(self, value):
            self.Value = value
            self.IntegerValue = value

        def __eq__(self, other):
            return isinstance(other, ElementId) and other.Value == self.Value

        def __hash__(self):
            return hash(self.Value)

    ElementId.InvalidElementId = ElementId(-1)

    class XYZ(object):
        def __init__(self, x, y, z):
            self.X, self.Y, self.Z = x, y, z

        def __repr__(self):
            return "XYZ(%s,%s,%s)" % (self.X, self.Y, self.Z)

        def __eq__(self, other):
            return isinstance(other, XYZ) and (self.X, self.Y, self.Z) == (other.X, other.Y, other.Z)

    class FakeCurve(object):
        def __init__(self, kind, *points):
            self.kind = kind
            self.points = points

    class Line(object):
        @staticmethod
        def CreateBound(p, q):
            if p == q:
                raise ValueError("zero line")
            return FakeCurve("line", p, q)

    class Arc(object):
        @staticmethod
        def Create(p0, p2, p1):
            return FakeCurve("arc", p0, p1, p2)

    class CurveLoop(object):
        def __init__(self):
            self.curves = []

        def Append(self, curve):
            self.curves.append(curve)

    class CurveArray(list):
        def Append(self, curve):
            self.append(curve)

    class Geometry(object):
        def __init__(self, loops, direction, length):
            self.loops = loops
            self.direction = direction
            self.length = length

    class GeometryCreationUtilities(object):
        @staticmethod
        def CreateExtrusionGeometry(loops, direction, length):
            loops = list(loops)
            if not loops:
                raise ValueError("no profile loops")
            for loop in loops:
                if len(loop.curves) < 2:
                    raise ValueError("profile loop has too few curves")
            if length <= 0:
                raise ValueError("extrusion length must be positive")
            return Geometry(loops, direction, length)

    class GenericList(list):
        def Add(self, item):
            self.append(item)

        @property
        def Count(self):
            return len(self)

    class ListNamespace(object):
        def __getitem__(self, item):
            return GenericList

    class Param(object):
        def __init__(self, value=None, read_only=False):
            self.value = value
            self.IsReadOnly = read_only
            self.HasValue = value is not None

        def Set(self, value):
            if self.IsReadOnly:
                raise ValueError("read-only parameter")
            self.value = value
            self.HasValue = True

        def AsString(self):
            return self.value

    class FakeDoc(object):
        def __init__(self):
            self.IsFamilyDocument = False
            self.IsReadOnly = False
            self.Title = "fake.rvt"
            self.Application = types.SimpleNamespace(VersionNumber="2022")
            self.ActiveView = FakeView()
            self.Create = FakeCreate(self)
            self.by_class = {}
            self.all_elements = []
            self._next = 1000
            self.regenerate_count = 0
            self.levels = []
            self.wall_types = []
            self.floor_types = []
            self.materials = []

        def next_id(self):
            self._next += 1
            return ElementId(self._next)

        def register(self, kind, obj):
            self.by_class.setdefault(kind, []).append(obj)

        def add_element(self, element):
            self.all_elements.append(element)

        def snapshot(self):
            return (
                self._next,
                {k: list(v) for k, v in self.by_class.items()},
                list(self.all_elements),
                list(self.levels),
                list(self.wall_types),
                list(self.floor_types),
            )

        def restore(self, snap):
            (
                self._next,
                self.by_class,
                self.all_elements,
                self.levels,
                self.wall_types,
                self.floor_types,
            ) = snap

        def Delete(self, element_id):
            target = self.GetElement(element_id)
            if target is None:
                raise ValueError("missing element")
            target.deleted = True
            for kind in list(self.by_class.keys()):
                self.by_class[kind] = [x for x in self.by_class[kind] if x is not target and getattr(x, "host", None) is not target]
            self.all_elements = [x for x in self.all_elements if x is not target and getattr(x, "host", None) is not target]
            return [element_id]

        def GetElement(self, element_id):
            value = getattr(element_id, "Value", getattr(element_id, "IntegerValue", None))
            for element in self.all_elements:
                if element.Id.Value == value and not getattr(element, "deleted", False):
                    return element
            return None

        def Regenerate(self):
            self.regenerate_count += 1

    class FakeView(object):
        def __init__(self):
            self.hidden = []
            self.isolated = []
            self.mode_resets = 0

        def HideElementsTemporary(self, ids):
            self.hidden = [i.Value for i in ids]

        def IsolateElementsTemporary(self, ids):
            self.isolated = [i.Value for i in ids]

        def DisableTemporaryViewMode(self, mode):
            self.mode_resets += 1

    class FakeCreate(object):
        def __init__(self, doc):
            self.doc = doc

        def NewFloor(self, profile, floor_type, level, structural):
            if len(list(profile)) != 4:
                raise ValueError("floor profile needs 4 edges")
            floor = Floor(self.doc)
            floor.floor_type = floor_type
            floor.level = level
            floor.profile = profile
            return floor

        def NewOpening(self, *args):
            if len(args) != 3:
                raise ValueError("bad opening overload")
            host = args[0]
            if isinstance(host, Wall):
                if not (isinstance(args[1], XYZ) and isinstance(args[2], XYZ)):
                    raise ValueError("wall opening needs corner points")
                opening = Opening(self.doc, host, "wall_rect")
                opening.p0, opening.p1 = args[1], args[2]
                return opening
            if isinstance(host, Floor):
                if not isinstance(args[1], CurveArray) or not isinstance(args[2], bool):
                    raise ValueError("slab opening needs curves + bool")
                opening = Opening(self.doc, host, "slab")
                opening.curves = args[1]
                return opening
            raise ValueError("unsupported opening host")

    class Element(object):
        def __init__(self, doc):
            self.doc = doc
            self.Id = doc.next_id()
            self.deleted = False
            self.params = {
                BuiltInParameter.ALL_MODEL_INSTANCE_COMMENTS: Param(""),
                BuiltInParameter.ALL_MODEL_MARK: Param(""),
            }
            doc.add_element(self)

        def get_parameter(self, bip):
            return self.params.get(bip)

        def CanBeHidden(self, view):
            return True

    class Wall(Element):
        def __init__(self, doc):
            Element.__init__(self, doc)
            self.disallowed_ends = []
            self.join_error = False

        @staticmethod
        def Create(doc, line, wall_type_id, level_id, height, offset, flip, structural):
            wall = Wall(doc)
            wall.line = line
            wall.wall_type_id = wall_type_id
            wall.level_id = level_id
            wall.height = height
            doc.register(Wall, wall)
            return wall

    class Floor(Element):
        pass

    class Opening(Element):
        def __init__(self, doc, host, kind):
            self.host = host
            self.kind = kind
            Element.__init__(self, doc)
            doc.register(Opening, self)

    class WallUtils(object):
        @staticmethod
        def DisallowWallJoinAtEnd(wall, end):
            if getattr(wall, "join_error", False):
                raise ValueError("join error")
            wall.disallowed_ends.append(end)

    class DirectShape(Element):
        def __init__(self, doc, category_id):
            Element.__init__(self, doc)
            self.category_id = category_id.Value
            self.ApplicationId = ""
            self.ApplicationDataId = ""
            self.geometries = []

        @staticmethod
        def CreateElement(doc, category_id):
            if not DirectShape.IsValidCategoryId(category_id, doc):
                raise ValueError("invalid category")
            shape = DirectShape(doc, category_id)
            doc.register(DirectShape, shape)
            return shape

        @staticmethod
        def IsValidCategoryId(category_id, doc):
            return category_id.Value in (
                BuiltInCategory.OST_StructuralFraming,
                BuiltInCategory.OST_SpecialityEquipment,
            )

        def SetShape(self, objects):
            self.geometries = list(objects)

    class Material(object):
        def __init__(self, name, material_class, structural=True):
            self.Name = name
            self.MaterialClass = material_class
            self.Id = ElementId(9001)
            self.StructuralAssetId = ElementId(77) if structural else ElementId.InvalidElementId

    class CompStruct(object):
        def __init__(self, width):
            self.width = width

        def GetWidth(self):
            return self.width

    class CompoundStructure(object):
        @staticmethod
        def CreateSimpleCompoundStructure(layers):
            return CompStruct(sum(layer.thickness for layer in layers))

    class CompoundStructureLayer(object):
        def __init__(self, thickness, function, material_id):
            self.thickness = thickness
            self.function = function
            self.material_id = material_id

    class WallType(object):
        def __init__(self, doc, name):
            self.doc = doc
            self.Id = doc.next_id()
            self.Name = name
            self.Kind = WallKind.Basic
            self._compound = CompStruct(0.5)
            doc.wall_types.append(self)
            doc.register(WallType, self)

        def Duplicate(self, name):
            return WallType(self.doc, name)

        def SetCompoundStructure(self, compound):
            self._compound = compound

        def GetCompoundStructure(self):
            return self._compound

    class FloorType(object):
        def __init__(self, doc, name):
            self.doc = doc
            self.Id = doc.next_id()
            self.Name = name
            self.IsFoundationSlab = False
            self._compound = CompStruct(0.5)
            doc.floor_types.append(self)
            doc.register(FloorType, self)

        def Duplicate(self, name):
            return FloorType(self.doc, name)

        def SetCompoundStructure(self, compound):
            self._compound = compound

        def GetCompoundStructure(self):
            return self._compound

    class Level(object):
        def __init__(self, doc, elevation):
            self.Id = doc.next_id()
            self.Elevation = elevation
            self.Name = "Level"
            doc.levels.append(self)
            doc.register(Level, self)

        @staticmethod
        def Create(doc, elevation):
            return Level(doc, elevation)

    class FilteredElementCollector(object):
        def __init__(self, doc):
            self.doc = doc
            self.result = []

        def OfClass(self, class_type):
            self.result = list(self.doc.by_class.get(class_type, []))
            return self.result

        def WhereElementIsNotElementType(self):
            return [x for x in self.doc.all_elements if not getattr(x, "deleted", False)]

    db = types.ModuleType("Autodesk.Revit.DB")
    for name, value in {
        "BuiltInCategory": BuiltInCategory,
        "BuiltInParameter": BuiltInParameter,
        "WallKind": WallKind,
        "MaterialFunctionAssignment": MaterialFunctionAssignment,
        "TransactionStatus": TransactionStatus,
        "TemporaryViewMode": TemporaryViewMode,
        "ElementId": ElementId,
        "XYZ": XYZ,
        "Line": Line,
        "Arc": Arc,
        "CurveLoop": CurveLoop,
        "CurveArray": CurveArray,
        "GeometryObject": object,
        "GeometryCreationUtilities": GeometryCreationUtilities,
        "FilteredElementCollector": FilteredElementCollector,
        "Wall": Wall,
        "Floor": Floor,
        "Opening": Opening,
        "WallUtils": WallUtils,
        "DirectShape": DirectShape,
        "Material": Material,
        "CompoundStructure": CompoundStructure,
        "CompoundStructureLayer": CompoundStructureLayer,
        "WallType": WallType,
        "FloorType": FloorType,
        "Level": Level,
        "SubTransaction": None,
    }.items():
        setattr(db, name, value)

    class SubTransaction(object):
        def __init__(self, doc):
            self.doc = doc
            self.status = None
            self.snapshot = None

        def Start(self):
            self.snapshot = self.doc.snapshot()
            self.status = TransactionStatus.Started

        def Commit(self):
            self.status = TransactionStatus.Committed
            return self.status

        def RollBack(self):
            if self.snapshot is not None:
                self.doc.restore(self.snapshot)
            self.status = TransactionStatus.RolledBack

        def GetStatus(self):
            return self.status

    db.SubTransaction = SubTransaction
    autodesk = types.ModuleType("Autodesk")
    revit = types.ModuleType("Autodesk.Revit")
    autodesk.Revit = revit
    revit.DB = db

    class DocManager(object):
        def __init__(self):
            self.Instance = types.SimpleNamespace(CurrentDBDocument=None)

    class TxManager(object):
        def __init__(self):
            self.Instance = self

        def EnsureInTransaction(self, doc):
            self.doc = doc

        def TransactionTaskDone(self):
            pass

    persistence = types.ModuleType("RevitServices.Persistence")
    persistence.DocumentManager = DocManager()
    transactions = types.ModuleType("RevitServices.Transactions")
    transactions.TransactionManager = TxManager()
    services = types.ModuleType("RevitServices")
    services.Persistence = persistence
    services.Transactions = transactions

    system = types.ModuleType("System")
    collections = types.ModuleType("System.Collections")
    generic = types.ModuleType("System.Collections.Generic")
    generic.List = ListNamespace()
    system.Collections = collections
    collections.Generic = generic

    for name, module in {
        "Autodesk": autodesk,
        "Autodesk.Revit": revit,
        "Autodesk.Revit.DB": db,
        "RevitServices": services,
        "RevitServices.Persistence": persistence,
        "RevitServices.Transactions": transactions,
        "System": system,
        "System.Collections": collections,
        "System.Collections.Generic": generic,
    }.items():
        sys.modules[name] = module

    doc = FakeDoc()
    WallType(doc, "Basic Wall")
    FloorType(doc, "Regular Floor")
    mat = Material("Concrete", "Concrete")
    doc.materials.append(mat)
    doc.register(Material, mat)
    return db, services, doc, Material, Opening


FAKE_DB, FAKE_SERVICES, FAKE_DOC, FAKE_MATERIAL, FAKE_OPENING = _install_fake_revit()
spec = importlib.util.spec_from_file_location("eimc_writer_under_test", os.path.join(ASSETS, "eimc_revit_writer.py"))
WRITER = importlib.util.module_from_spec(spec)
spec.loader.exec_module(WRITER)
FAKE_SERVICES.Persistence.DocumentManager.Instance.CurrentDBDocument = FAKE_DOC


class WriterMockTests(unittest.TestCase):
    def setUp(self):
        global FAKE_DOC
        # rebuild a fresh fake document and register it as the current document
        new_doc = FAKE_DOC.__class__()
        FAKE_DOC.wall_types[0].__class__(new_doc, "Basic Wall")
        FAKE_DOC.floor_types[0].__class__(new_doc, "Regular Floor")
        mat = FAKE_MATERIAL("Concrete", "Concrete")
        new_doc.materials.append(mat)
        new_doc.register(FAKE_MATERIAL, mat)
        FAKE_DOC = new_doc
        FAKE_SERVICES.Persistence.DocumentManager.Instance.CurrentDBDocument = new_doc
        self.doc = new_doc
        self.tmp = tempfile.mkdtemp(prefix="eimc_writer_")
        self.plan_path = os.path.join(self.tmp, "plan.json")
        with open(self.plan_path, "w", encoding="utf-8") as handle:
            json.dump(K.generate_plan(load_example()), handle, ensure_ascii=False)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def all_of(self, cls):
        return [x for x in self.doc.all_elements if isinstance(x, cls) and not x.deleted]

    def test_preview_does_not_modify(self):
        out = WRITER.main([self.plan_path, "preview", "P03"])
        self.assertTrue(any("预览" in line for line in out))
        self.assertTrue(any("资源检查通过" in line for line in out))
        self.assertEqual(self.all_of(FAKE_DB.Wall), [])
        self.assertEqual(self.all_of(FAKE_DB.Floor), [])
        self.assertEqual(self.all_of(FAKE_DB.DirectShape), [])
        self.assertEqual(self.all_of(FAKE_OPENING), [])

    def test_build_and_replace(self):
        out = WRITER.main([self.plan_path, "build", "P03"])
        self.assertTrue(any("写入完成" in line for line in out))
        self.assertEqual(len(self.all_of(FAKE_DB.Floor)), 2)
        self.assertEqual(len(self.all_of(FAKE_DB.Wall)), 4)
        self.assertEqual(len(self.all_of(FAKE_DB.DirectShape)), 34)
        self.assertEqual(len(self.all_of(FAKE_OPENING)), 5)
        walls = self.all_of(FAKE_DB.Wall)
        self.assertTrue(all(w.disallowed_ends == [0, 1] for w in walls))
        # floors are placed at their TOP z because Revit floors grow downward
        floors = self.all_of(FAKE_DB.Floor)
        tops_mm = sorted(round(f.level.Elevation * 304.8, 3) for f in floors)
        self.assertEqual(tops_mm, [160.0, 3000.0])
        for floor in floors:
            for curve in floor.profile:
                for point in curve.points:
                    self.assertAlmostEqual(round(point.Z * 304.8, 3), round(floor.level.Elevation * 304.8, 3))
        slab_openings = [o for o in self.all_of(FAKE_OPENING) if o.kind == "slab"]
        self.assertEqual(len(slab_openings), 1)
        for curve in slab_openings[0].curves:
            for point in curve.points:
                self.assertAlmostEqual(round(point.Z * 304.8, 3), 3000.0)
        # tags and host grouping
        comments = [WRITER.get_comment(e) for e in self.all_of(FAKE_DB.Wall)]
        self.assertTrue(all(c.startswith("EIMC.SKILL|M04|P0") for c in comments))
        p03_shapes = [e for e in self.all_of(FAKE_DB.DirectShape) if "|P03|" in WRITER.get_comment(e)]
        self.assertEqual(len(p03_shapes), 27)  # VJ-01(5) + HJ-01(21) + MS-01(1)
        # DirectShape loop structures
        pbl = next(e for e in self.all_of(FAKE_DB.DirectShape) if e.ApplicationDataId.endswith("HJ-01_pbl"))
        self.assertEqual(len(pbl.geometries), 1)
        self.assertEqual(len(pbl.geometries[0].loops), 18)  # outer + 17 holes
        duct = next(e for e in self.all_of(FAKE_DB.DirectShape) if e.ApplicationDataId.endswith("VJ-01_duct"))
        self.assertEqual(len(duct.geometries[0].loops), 2)  # hollow tube
        # second build must refuse
        with self.assertRaises(ValueError):
            WRITER.main([self.plan_path, "build", "P03"])
        # replace deletes only tagged elements and rebuilds
        out2 = WRITER.main([self.plan_path, "replace", "P03"])
        self.assertTrue(any("写入完成" in line for line in out2))
        self.assertTrue(any("删除旧标记元素" in line for line in out2))
        self.assertEqual(len(self.all_of(FAKE_DB.Floor)), 2)
        self.assertEqual(len(self.all_of(FAKE_DB.Wall)), 4)
        self.assertEqual(len(self.all_of(FAKE_DB.DirectShape)), 34)
        self.assertEqual(len(self.all_of(FAKE_OPENING)), 5)

    def test_hide_isolate_reset(self):
        WRITER.main([self.plan_path, "build", "P03"])
        out = WRITER.main([self.plan_path, "hide", "P03"])
        self.assertTrue(any("视图模式已更新" in line for line in out))
        self.assertEqual(len(self.doc.ActiveView.hidden), 28)  # P03 panel + 27 hosted direct shapes
        WRITER.main([self.plan_path, "isolate", "P04"])
        self.assertEqual(len(self.doc.ActiveView.isolated), 7)  # P04 panel + VJ-02(5) + EP-01(1)
        WRITER.main([self.plan_path, "reset", "P03"])
        self.assertEqual(self.doc.ActiveView.mode_resets, 1)

    def test_rollback_on_join_error(self):
        # make the first wall fail at DisallowWallJoinAtEnd
        original_create = FAKE_DB.Wall.Create

        def broken_create(doc, *args, **kwargs):
            wall = original_create(doc, *args, **kwargs)
            wall.join_error = True
            return wall

        FAKE_DB.Wall.Create = staticmethod(broken_create)
        try:
            with self.assertRaises(ValueError):
                WRITER.main([self.plan_path, "build", "P03"])
            self.assertEqual(self.all_of(FAKE_DB.Floor), [])
            self.assertEqual(self.all_of(FAKE_DB.Wall), [])
            self.assertEqual(self.all_of(FAKE_DB.DirectShape), [])
        finally:
            FAKE_DB.Wall.Create = staticmethod(original_create)

    def test_parse_inputs_accepts_dynamo_1_list(self):
        path, action, target = WRITER.parse_inputs([["C:/x/plan.json", "build", "P04"]])
        self.assertEqual((path, action, target), ("C:/x/plan.json", "build", "P04"))

    def test_mc_r05_build_multilayer_and_rod_array(self):
        plan = K.generate_plan(load_mc_r05())
        mc_path = os.path.join(self.tmp, "plan_mc_r05.json")
        with open(mc_path, "w", encoding="utf-8") as handle:
            json.dump(plan, handle, ensure_ascii=False)
        out = WRITER.main([mc_path, "build", "P03"])
        self.assertTrue(any("写入完成" in line for line in out))
        self.assertEqual(len(self.all_of(FAKE_DB.Floor)), 2)
        self.assertEqual(len(self.all_of(FAKE_DB.Wall)), 4)
        self.assertEqual(len(self.all_of(FAKE_DB.DirectShape)), len(plan["elements"]))
        self.assertEqual(len(self.all_of(FAKE_OPENING)), 3)
        wall_types = [wt for wt in self.doc.wall_types if "MCR05" in wt.Name]
        self.assertEqual(len(wall_types), 1)
        self.assertIn("30_180_30", wall_types[0].Name)
        self.assertAlmostEqual(wall_types[0].GetCompoundStructure().GetWidth() * 304.8, 240.0, places=3)
        duct = next(
            e for e in self.all_of(FAKE_DB.DirectShape)
            if e.ApplicationDataId.endswith("D01_duct")
        )
        self.assertEqual(len(duct.geometries), 1)
        self.assertEqual(len(duct.geometries[0].loops), 2)
        mesh = next(
            e for e in self.all_of(FAKE_DB.DirectShape)
            if e.ApplicationDataId.endswith("M1_outer_L1_H")
        )
        self.assertGreater(len(mesh.geometries), 10)
        self.assertTrue(all(len(g.loops) == 1 for g in mesh.geometries))
        rebar = next(
            e for e in self.all_of(FAKE_DB.DirectShape)
            if e.ApplicationDataId.endswith("S2-LOW-X")
        )
        self.assertEqual(len(rebar.geometries), 60)
        lp_shape = next(
            e for e in self.all_of(FAKE_DB.DirectShape)
            if e.ApplicationDataId.endswith("LP-01")
        )
        self.assertIn("|P02|", WRITER.get_comment(lp_shape))
        self.assertEqual(len(lp_shape.geometries), 1)
        preview = WRITER.main([mc_path, "preview", "P03"])
        self.assertTrue(any("吊点：顶板 P02 共 6 个" in line for line in preview))


if __name__ == "__main__":
    unittest.main(verbosity=2)