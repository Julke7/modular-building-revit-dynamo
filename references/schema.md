# EI-MC 配置与输出 Schema

本文档说明 `settings.json` 的全部字段、默认值、坐标约定，以及 `eimc_kernel.py` 输出的 `plan.json` 结构。所有长度单位为 **mm**，角度单位为度。

## 目录

1. [坐标与六片板](#1-坐标与六片板)
2. [顶层字段](#2-顶层字段)
3. [assembly 与爆炸偏移](#3-assembly-与爆炸偏移)
4. [竖向接头 vertical_joints](#4-竖向接头-vertical_joints)
5. [水平接头 horizontal_joints](#5-水平接头-horizontal_joints)
6. [预留管线 mep_sleeves](#6-预留管线-mep_sleeves)
7. [门窗洞口 openings](#7-门窗洞口-openings)
8. [自定义预埋件 embedded_parts](#8-自定义预埋件-embedded_parts)
9. [预留波纹管 reserved_ducts](#9-预留波纹管-reserved_ducts)
10. [预留块/孔 reservations](#10-预留块孔-reservations)
11. [附属构件 extra_parts](#11-附属构件-extra_parts)
12. [配筋组 rebar_groups](#12-配筋组-rebar_groups)
13. [模壳网 shell_meshes](#13-模壳网-shell_meshes)
14. [吊点 lifting_points](#14-吊点-lifting_points)
15. [校验、冲突与错误码](#15-校验冲突与错误码)
16. [plan.json 输出结构](#16-planjson-输出结构)
17. [旧版 R6 settings.json 兼容](#17-旧版-r6-settingsjson-兼容)
18. [CLI 与文件输出](#18-cli-与文件输出)

## 1. 坐标与六片板

- 原点 `origin_mm=[ox,oy,oz]` 位于箱体中心 XY、底板底面 Z=0 的全局坐标（默认 `[0,0,0]`）。
- 局部坐标：`+X` 沿长边 L，`+Y` 沿宽边 W，`+Z` 向上。
- 箱体包络：`x∈[-L/2,L/2]`，`y∈[-W/2,W/2]`，`z∈[0,H]`；墙顶 `z=H-roof`，墙底 `z=bottom`，净高 `clear_h=H-bottom-roof`，净宽 `clear_w=W-2*wall`。

| 板号 | 名称 | 类型 | 局部坐标范围 | 暴露面法向 |
|---|---|---|---|---|
| P01 | 底板 | Floor | `x[-L/2,L/2] y[-W/2,W/2] z[0,bottom]` | — |
| P02 | 顶板 | Floor | `x[-L/2,L/2] y[-W/2,W/2] z[H-roof,H]` | — |
| P03 | 前长墙（-Y） | Wall | `x[-L/2,L/2] y[-W/2,-W/2+wall] z[bottom,H-roof]` | `(0,-1,0)` |
| P04 | 后长墙（+Y） | Wall | `x[-L/2,L/2] y[W/2-wall,W/2] z[bottom,H-roof]` | `(0,1,0)` |
| P05 | 左短墙（-X） | Wall | `x[-L/2,-L/2+wall] y[-W/2+wall,W/2-wall] z[bottom,H-roof]` | `(-1,0,0)` |
| P06 | 右短墙（+X） | Wall | `x[L/2-wall,L/2] y[-W/2+wall,W/2-wall] z[bottom,H-roof]` | `(1,0,0)` |

- 当前仅支持 `joint_scheme="long_wall_full"`：P03/P04 通长，P05/P06 内嵌在两道长墙之间。
- 墙板局部坐标 `u`：P03/P04 沿 X、P05/P06 沿 Y，均从该墙板中心起算；`u=0` 为墙板中心。
- 箱体约束：`clear_w≥300`、`clear_h≥500`、`wall/bottom/roof≥50`、`L/W>2×edge_margin_mm`。

## 2. 顶层字段

未知字段一律报 `UNKNOWN_KEY`（防拼写错误）。只读字段 `schema_version` 当前只能为 `1`。

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `schema_version` | int | `1` | 必填；仅支持 1 |
| `project_id` | str | — | 必填；`[A-Za-z0-9_-]{1,32}`，用于 Revit 标记与类型名，同一 RVT 内唯一 |
| `origin_mm` | `[x,y,z]` | `[0,0,0]` | 箱体平面定位与底标高 |
| `box_mm` | object | 无（必填） | 见下表，全部字段必填 |
| `assembly` | object | `{}` | `joint_scheme`、`panel_offsets_mm` |
| `openings` | array | `[]` | 门窗洞口 |
| `edge_margin_mm` | number | `50` | 门窗洞口距墙板边的默认最小距离 |
| `clash_margin_mm` | number | `20` | 不同 `group` 细部之间的净距筛查阈值 |
| `vertical_defaults_mm` | object | 见 §4 | 竖向接头默认参数 |
| `vertical_joints` | array | `[]` | 竖向接头实例 |
| `horizontal_defaults_mm` | object | 见 §5 | 水平接头默认参数 |
| `horizontal_joints` | array | `[]` | 水平接头实例 |
| `mep_defaults_mm` | object | 见 §6 | 预留管线默认参数 |
| `mep_sleeves` | array | `[]` | 预留管线套管实例 |
| `embedded_parts` | array | `[]` | 自定义预埋件 |
| `duct_defaults_mm` | object | 见 §9 | 预留波纹管默认参数 |
| `reserved_ducts` | array | `[]` | 预留波纹管阵列（D01–D30 类） |
| `reservations` | array | `[]` | 预留块/圆洞标记（J1–J5 类） |
| `extra_parts` | array | `[]` | 附属梁/板/块（B1/B2/S3 类） |
| `rebar_groups` | array | `[]` | 直钢筋组（S2/W 分布筋类） |
| `shell_meshes` | array | `[]` | 模壳网片（M1–M4 类） |
| `lifting_points` | object | 不启用 | 顶板 6 吊点重量/重心/反力/WLL 方案计算；见 §14 |

`box_mm`：

| 字段 | 默认示例 | 含义 |
|---|---|---|
| `length` | 5700 | 箱体长度 L（X） |
| `width` | 3900 | 箱体宽度 W（Y） |
| `height` | 3000 | 箱体总高 H（Z） |
| `wall` | 200 | 四片墙板统一厚度（总厚） |
| `bottom` | 160 | P01 底板厚度 |
| `roof` | 150 | P02 顶板厚度 |
| `wall_layers_mm` | 缺省 | 可选，2–6 个正数（由外到内），如 `[30,180,30]`；总和须等于 `wall`（容差 0.5）。三层且两侧等厚时视为“模壳+后浇芯+模壳”，供 `shell_meshes` 使用 |

## 3. assembly 与爆炸偏移

```json
"assembly": {
  "joint_scheme": "long_wall_full",
  "panel_offsets_mm": {"P03": [0, -1200, 0], "P05": [-800, 0, 0]}
}
```

- `panel_offsets_mm` 可含 P01–P06 任意子集，键必须为板号，值为 `[dx,dy,dz]`，默认全零。
- 非零偏移表示拆分/爆炸展示：板件及其挂接细部、细部引用的宿主一起平移。冲突与适配校验仍按零偏移的名义拼装状态判定。
- 将全部偏移归零后重跑内核并执行 `replace` 即重新拼装。若仅有零偏移，`summary.assembly_state` 为 `assembled`，否则为 `exploded`。

## 4. 竖向接头 vertical_joints

### 4.1 默认参数 `vertical_defaults_mm`

| 字段 | 默认 | 含义与约束 |
|---|---|---|
| `duct_outer_d` | 100 | 波纹管外径；需 `≤ wall-20` |
| `duct_inner_d` | 80 | 波纹管内径 |
| `sleeve_outer_d` | 70 | 套筒外径 |
| `sleeve_inner_d` | 34 | 套筒内径；外径-内径需 ≥2 |
| `sleeve_length` | 350 | 套筒自墙底向上的长度；需 `≤ clear_h` |
| `starter_bar_d` | 20 | 插筋直径（按圆杆表达） |
| `starter_bar_bottom` | 0 | 插筋下端距墙底高度 |
| `starter_bar_top` | 320 | 插筋上端距墙底高度；需 `> starter_bar_bottom` 且 `≤ clear_h`（除非该实例允许外伸） |
| `top_plate` | `[180,130,12]` | 墙顶钢板：`[沿墙长度u, 墙厚方向, 竖向厚度]` |
| `bottom_guide` | `[160,110,12]` | 墙底导向板：`[沿墙长度u, 墙厚方向, 竖向厚度]` |
| `edge_margin` | 30 | 接头中心距墙板沿墙边的最小距离（实际取 `max(20, edge_margin)`） |

直径嵌套必须严格满足：`starter_bar_d < sleeve_inner_d < sleeve_outer_d < duct_inner_d < duct_outer_d`，否则报 `BAD_VERTICAL_NESTING`。

### 4.2 实例字段 `vertical_joints[]`

实例可覆盖任意 `vertical_defaults_mm` 字段，另支持：

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `id` | str | `VJ-01` 等 | 唯一组号 |
| `panel` | str | 必填 | P03–P06 |
| `u_mm` | number | 必填 | 沿墙中心线位置 |
| `include_plates` | bool | `true` | 是否生成 `top_plate` 与 `bottom_guide` |
| `allow_projection` | bool | `false` | 允许插筋顶伸出墙顶（最多 500 mm），会触发 `BAR_PROJECTS_THROUGH_ROOF` 警告 |
| `note` | str | `""` | 备注 |

生成 5 个元素：`<id>_duct`（通高空心波纹管）、`<id>_sleeve`（墙底向上套筒）、`<id>_starter_bar`（插筋圆杆）、可选 `<id>_top_plate`、`<id>_bottom_guide`。

```json
{"id": "VJ-01", "panel": "P03", "u_mm": -2700}
```

## 5. 水平接头 horizontal_joints

### 5.1 默认参数 `horizontal_defaults_mm`

| 字段 | 默认 | 含义与约束 |
|---|---|---|
| `edge_offset` | 150 | U 型钢中心距墙板端部的距离 |
| `u_width` | 80 | U 型钢沿墙方向宽度；需 `> 2*steel_t` |
| `u_depth` | 80 | U 型钢沿墙厚方向深度；需 `> 2*steel_t` 且 `≤ wall` |
| `steel_t` | 8 | 钢板厚度 |
| `pbl_hole_d` | 40 | PBL 板孔径 |
| `pbl_bar_d` | 16 | 穿孔拉杆/栓钉直径；需 `< pbl_hole_d` |
| `hole_pitch` | 150 | 孔竖向间距；需 `> pbl_hole_d+10` |
| `pbl_end_offset` | 100 | 首末孔距 `z_range_mm` 两端的距离 |
| `end_margin` | 20 | U 型钢外缘距板端的最小距离 |

### 5.2 实例字段 `horizontal_joints[]`

实例可覆盖任意 `horizontal_defaults_mm` 字段，另支持：

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `id` | str | `HJ-01` 等 | 唯一组号 |
| `panel` | str | 必填 | P03–P06 |
| `end` | str | `"max"` | `min/left/start` 或 `max/right/end`；决定接头在墙板哪一端 |
| `z_range_mm` | `[z0,z1]` | `[0,clear_h]` | 接头竖向范围，相对墙底；需 `z1-z0≥2*pbl_end_offset+10` |
| `note` | str | `""` | 备注 |

生成元素：`<id>_u_web`（腹板）、`<id>_u_flange_a` / `<id>_u_flange_b`（翼缘）、`<id>_pbl`（带圆孔挤出板）、`<id>_tie_bar_01..NN`（每孔一根圆杆）。孔数 `floor((z1-z0-2*pbl_end_offset)/pitch)+1`，需 ≥1。

```json
{"id": "HJ-01", "panel": "P03", "end": "max"}
```

## 6. 预留管线 mep_sleeves

### 6.1 默认参数 `mep_defaults_mm`

| 字段 | 默认 | 含义 |
|---|---|---|
| `fit_clearance` | 10 | 管外径与套筒内径之间的安装间隙（单边） |
| `sleeve_wall` | 5 | 套筒壁厚（单边）；外径-内径需 ≥2 |
| `cut_clearance` | 10 | 套筒外径与切洞边之间的单边间隙 |
| `projection` | 20 | 套管两端超出宿主板面的长度（默认 `length=宿主厚+2*projection`） |
| `edge_margin` | 30 | 套管/洞口外缘距板边的最小距离 |

派生规则：`sleeve_inner_d = pipe_od + 2*fit_clearance`；`sleeve_outer_d = sleeve_inner_d + 2*sleeve_wall`；`cut_size = sleeve_outer_d + 2*cut_clearance`。任一均可显式覆盖；需满足 `pipe_od < sleeve_inner_d < sleeve_outer_d`。

### 6.2 实例字段 `mep_sleeves[]`

实例可覆盖任意 `mep_defaults_mm` 字段，另支持：

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `id` | str | `MS-01` 等 | 唯一组号 |
| `host` | str | 必填 | P01–P06 |
| `pipe_od` | number | 必填 | 被套管线的外径 |
| `system` | str | `""` | 系统名（给水/排水/电气等），仅用于记录 |
| `cut_mode` | str | `"auto"` | `auto/rect/circle/none`；墙板 `auto→rect`，顶底板 `auto→circle` |
| `sleeve_inner_d` / `sleeve_outer_d` / `cut_size` | number | 派生 | 显式指定内外径和切洞尺寸；`cut_size` 对圆洞是直径、对矩形洞是边长（方洞） |
| `length` | number | 宿主厚+2*projection | 套管长度；需 ≥ 宿主厚 |
| `u_mm` | number | 墙板必填 | 墙板沿墙位置（相对墙板中心） |
| `sill_mm` | number | 墙板必填 | 墙板上套管**中心**距墙底的高度（≥0） |
| `x_mm` / `y_mm` | number | 板面必填 | 顶/底板上套管中心相对箱体原点 XY 的位置 |
| `note` | str | `""` | 备注 |

重要限制：

- **墙板**只支持 `rect` 或 `none` 的原生矩形洞口；`cut_mode="circle"` 报 `WALL_CIRCLE_CUT_UNSUPPORTED`。需要圆洞时改用空心剪切族流程（见 playbook）。
- **顶/底板**支持 `auto`（转 `circle`）、`circle`、`rect`、`none`，由 `NewOpening(floor, curves, true)` 生成真实洞口。
- 套管两端各外露超过 100 mm 时内核给出警告；`cut_size` 必须大于 `sleeve_outer_d`。
- 墙板洞口位置 `sill_mm` 是中心高度，不是窗台底高；与 `openings[].sill_mm` 含义不同。

```json
{"id": "MS-01", "host": "P03", "system": "给水", "u_mm": 0, "sill_mm": 600, "pipe_od": 60}
{"id": "MS-02", "host": "P02", "system": "排水", "x_mm": 1200, "y_mm": 900, "pipe_od": 110}
```

## 7. 门窗洞口 openings

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `id` | str | `O01` 等 | 唯一组号 |
| `panel` | str | 必填 | 仅 P03–P06 |
| `type` | str | `"opening"` | `door`/`window`/`opening` 等，仅记录 |
| `u_mm` | number | 必填 | 洞口中心沿墙位置（相对墙板中心） |
| `width_mm` | number | 必填 | 洞口宽度（沿墙） |
| `sill_mm` | number | `0` | 窗台底距墙底高度 |
| `height_mm` | number | 必填 | 洞口高度 |
| `note` | str | `""` | 备注 |

约束：沿墙两侧距板边 `≥ edge_margin_mm`；顶边 `z1 ≤ wall_top-edge_margin_mm`；`z1>wall_base`。每个洞口生成一个原生矩形墙洞 `<id>_cut`（`NewOpening(wall,p0,p1)`），`p0/p1` 落在墙中心线上。

```json
{"id": "D01", "type": "door", "panel": "P03", "u_mm": -1600, "width_mm": 900, "sill_mm": 0, "height_mm": 2100}
```

## 8. 自定义预埋件 embedded_parts

坐标 `lo_mm/hi_mm/p_mm/q_mm` 为**箱体局部绝对坐标**（不是相对墙板中心或墙底；`origin_mm` 会自动叠加）。

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `id` | str | `EP-01` 等 | 唯一组号 |
| `host` | str/null | `null` | P01–P06 或 `null`（不挂宿主） |
| `shape` | str | 必填 | `box` / `rod` / `tube` |
| `category` | str | `"specialty_equipment"` | `connection`/`structural`/`structural_framing` → 结构框架；`mep`/`specialty`/`other`/`specialty_equipment` → 特殊设备 |
| `lo_mm` / `hi_mm` | `[x,y,z]` | box 必填 | 盒体最小/最大角点；每轴 `hi>lo` |
| `p_mm` / `q_mm` | `[x,y,z]` | rod/tube 必填 | 杆/管起止点；不能重合 |
| `d_mm` | number | rod 必填 | 圆杆直径 |
| `od_mm` / `id_mm` | number | tube 必填 | 管外径/内径；`id<od` |
| `validate_fit` | bool | `true` | 是否检查包围盒在宿主板件内；有意外伸（插筋、耳板）时设 `false` |
| `check_clash` | bool | `true` | 是否参与同宿主冲突筛查；有意外伸或特殊构造时可设 `false` |
| `note` | str | `""` | 备注 |

```json
{
  "id": "EP-01", "host": "P04", "shape": "box", "category": "other",
  "lo_mm": [2100, 1830, 1300], "hi_mm": [2400, 1900, 1600],
  "note": "预留预埋钢板"
}
```

## 9. 预留波纹管 reserved_ducts

用于 MC-R05 这类沿墙分布、贯通墙芯的波纹管阵列（如 D01–D30），不是上下层插筋接头。所有坐标为**箱体局部绝对坐标**（`origin_mm` 自动叠加）。

### 9.1 默认参数 `duct_defaults_mm`

| 字段 | 默认 | 含义 |
|---|---|---|
| `outer_d` | 100 | 波纹管外径 |
| `inner_d` | 80 | 波纹管内径，需 `< outer_d` |
| `z0_mm` | 0 | 管底绝对 Z |
| `z1_mm` | 2500 | 管顶绝对 Z，需 `0≤z0<z1≤height` |
| `cover_mm` | 20 | 芯腔保护层（用于单侧余量计算） |
| `stirrup_d_mm` | 8 | 箍筋直径（用于单侧余量计算） |
| `min_side_clear_mm` | 0 | 允许的最小单侧余量；小于 0 直接报错，小于 12 且 ≥0 给 `DUCT_TIGHT_CLEARANCE` 警告 |

单侧余量：`side_clear = (core_w - outer_d)/2 - cover - stirrup_d`；`core_w` 在分层墙取中间层总厚，否则取墙厚。MC-R05 示例 `(180-100)/2-20-8=12 mm`。

### 9.2 实例字段 `reserved_ducts[]`

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `id` | str | `RD-01` 等 | 唯一组号（也用于 `D01_duct` 元素前缀） |
| `panel` | str | 必填 | P03–P06（决定挂接/爆炸归属与冲突筛查宿主） |
| `x_mm` / `y_mm` | number | — | 箱体局部绝对管中心 XY；与 `u_mm` 二选一，且必须成对给 |
| `u_mm` | number | — | 墙板沿墙中心线位置；配合 `across_mm` 使用 |
| `across_mm` | number | 模壳+芯腔中心 | 仅 `u_mm` 模式：距墙**外表面**向内的距离 |
| `allow_outside_panel` | bool | `false` | 允许管中心落在名义墙板投影外/箱体包络外（MC-R05 翼墙/贴边节点）；开启后给出 `RESERVED_DUCT_OUTSIDE_PANEL/BOX` 警告 |
| `note` | str | `""` | 备注 |

管体生成为 `tube` 几何（`<id>_duct`，类别 `specialty_equipment`，`host=panel`），并参与 `CLASH_<host>` 筛查（按管径投影与 z 范围）。可用 `duct_defaults_mm` 同名字段逐根覆盖 `outer_d/inner_d/z0/z1/cover/stirrup/min_side_clear`。

## 10. 预留块/孔 reservations

用于 J1–J5 类“工厂随壳预留”的方孔/退让块，以及墙板圆洞的**范围占位标记**。注意：`reservations` 不会创建原生 Revit 洞口；真实门窗洞用 `openings`，墙板圆洞另用空心剪切族。

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `id` | str | `RS-01` 等 | 唯一组号 |
| `host` | str | 必填 | P01–P06 |
| `shape` | str | `"box"` | `box` 或 `circle` |
| `purpose` | str | `""` | 用途/说明 |
| `lo_mm` / `hi_mm` | `[x,y,z]` | box 必填 | 箱体局部绝对坐标；每轴 `hi>lo` |
| `u_mm` | number | circle 必填 | 圆标记沿墙位置（相对墙板中心） |
| `z_center_mm` | number | circle 必填 | 圆心绝对 Z |
| `diameter_mm` | number | circle 必填 | 圆标记直径 |
| `depth_mm` | number | 墙厚 | 圆标记沿墙厚方向的长度（实体占位圆柱） |
| `check_fit` | bool | `false` | 是否检查包围盒在宿主板件投影内；内壳/翼墙退让等参考构造保持 false |
| `check_clash` | bool | `false` | 是否参与同宿主冲突筛查（J1–J5 与梁端/壳网贴邻，默认不筛查） |
| `note` | str | `""` | 备注 |

box 生成为 `box` DirectShape，circle 生成为沿墙法向的 `rod` 实体圆柱（直径 `diameter_mm`），类别均为 `specialty_equipment`，随 `host` 板平移。

## 11. 附属构件 extra_parts

用于 B1/B2 边梁/横梁、S3 局部板、节点钢块等非六面箱体主体的附属几何；不参与净混凝土体积统计，也不默认参与冲突筛查。

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `id` | str | `XP-01` 等 | 唯一组号 |
| `kind` | str | `"block"` | `beam` / `slab` / `block` |
| `host` | str/null | `null` | 可选 P01–P06；给 set 后随宿主爆炸平移 |
| `category` | str | beam/slab→`structural_framing`，block→`specialty_equipment` | 同 `embedded_parts` 映射 |
| `lo_mm` / `hi_mm` | `[x,y,z]` | 必填 | 箱体局部绝对包络 |
| `validate_fit` | bool | `false` | 是否检查包围盒在箱体包络内 |
| `check_clash` | bool | `false` | 是否参与宿主墙板冲突筛查（按沿墙投影与 z 范围） |
| `note` | str | `""` | 备注 |

## 12. 配筋组 rebar_groups

用直钢筋段表达分布筋/板筋/梁纵筋等（如 S2 双层双向钢筋）。生成 `rod_array` 几何：一个 DirectShape 内含多根圆柱实体，**不是**原生 `Structural Rebar`，不支持闭合箍筋、弯钩、搭接与翻样。

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `id` | str | `RB-01` 等 | 唯一组号/元素 ID |
| `host` | str | 必填 | P01–P06 |
| `bar_d_mm` | number | 必填 | 钢筋直径 |
| `run_axis` | str | 必填 | 钢筋走向 `X/Y/Z` |
| `run_min_mm` / `run_max_mm` | number | 必填 | 沿走向的局部绝对起止坐标，`max>min` |
| `dist_axis` | str | 必填 | 分布方向 `X/Y/Z`，不能与 `run_axis` 相同；剩余轴为固定轴 |
| `dist_min_mm` / `dist_max_mm` | number | 必填 | 分布范围（起止位置） |
| `fixed_mm` | number | 必填 | 固定轴坐标（如板筋 Z 标高） |
| `count` | int | — | 钢筋根数（1–2000）；与 `spacing_mm` 二选一 |
| `spacing_mm` | number | — | 分布间距；从 `dist_min_mm` 起按间距排布，根数 `floor((d1-d0)/spacing)+1` |
| `clip_openings` | bool | `true` | 宿主为墙板时，沿墙/竖向钢筋遇门窗洞自动拆段避让（只对走向为墙长方向或 Z 的杆有效） |
| `validate_fit` | bool | `true` | 检查全部钢筋包围盒在宿主板件内；试伸出段可设 false |
| `layer` | str | `""` | 层位备注（如“S2 下层 X”） |
| `note` | str | `""` | 备注 |

## 13. 模壳网 shell_meshes

在 30 mm 模壳内生成双层双向 Φ6 网片（M1–M4 类），仅在 `box_mm.wall_layers_mm` 为三层对称（芯腔+两侧等厚模壳）时可用。

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `id` | str | `SM-01` 等 | 唯一组号（元素为 `<id>_<face>_L<n>_H/_V`） |
| `panel` | str | 必填 | P03–P06 |
| `face` | str | `"both"` | `outer` 外模壳、`inner` 内模壳、`both` 两面 |
| `dia_mm` | number | `6` | 网筋直径 |
| `pitch_mm` | number | `100` | 双向间距 |
| `cover_mm` | number | `9` | 网筋保护层（从每片模壳表面起算） |
| `layers` | int | `2` | 每片模壳内沿厚度方向的网片层数（1–4） |
| `note` | str | `""` | 备注 |

约束：`2*cover_mm + layers*dia_mm ≤ shell_thickness`（30 壳厚 + cover9 + 2 层 Φ6 刚好等于 30）。每个面/层/方向生成一个 `rod_array` 元素；水平/竖向网筋在门窗洞范围内自动裁段。模壳网默认挂接墙板并随其爆炸平移。

## 14. 吊点 lifting_points

在顶板 P02 顶面生成 6 个（可配偶数 4–12）吊点，并按**当前各板净体积**自动计算总重、重心、各点反力与 WLL。不写 `lifting_points` 或写 `"enabled": false` 时完全不生成吊点元素；对象存在但省略 `enabled` 时按 `true` 处理。`assets/mc_r05_settings.json` 已启用 6 吊点。

| 字段 | 类型 | 默认 | 说明 |
|---|---|---|---|
| `enabled` | bool | `false`（缺省时）/ `true`（对象存在时） | 是否启用吊点计算与建模 |
| `host` | str | `"P02"` | 仅支持顶板 `P02`（吊点位于顶面 `z=H`） |
| `count` | int | `6` | 吊点数量，必须为 4–12 的偶数 |
| `layout` | str | 自动：有 `points` 为 `manual`，否则 `auto` | `auto` 自动 2 排×count/2 列；`manual` 用 `points` 指定坐标（二者不能同时混用） |
| `center_mode` | str | `"com"` | `auto` 时将布置中心对中到重心（`com`）或箱体平面中心（`box`） |
| `edge_margin_mm` | number | `200` | 吊点中心距顶板四边最小距离；不得小于吊点板半宽 |
| `auto_inset_mm` | number/null | `null` | 自动布置距顶板边内缩距；`null` 时取 `min(500, max(edge_margin+50, 0.15×min(L,W)))` |
| `spacing_min_mm` | number | `400` | 任意两吊点中心最小间距 |
| `density_kg_m3` | number | `2500` | 钢筋混凝土密度；板重 = 净体积×密度；调整密度可模拟不同配筋/混凝土容重 |
| `dynamic_factor` | number | `1.5` | 动力系数（≥0.9） |
| `uneven_factor` | number | `1.25` | 不均匀系数（≥0.9） |
| `sling_angle_deg` | number | `90` | 吊索与水平面夹角（30–90°；90° 为竖直起吊，拉力=竖向设计荷载） |
| `wll_options_kg` | array | `[1000,1500,2000,2500,3000,4000,5000,6000,8000,10000,12000,15000,20000,25000,30000]` | 自动选型档位；取最小满足值 |
| `wll_kg` | number/null | `null` | 显式指定单点 WLL；设置后不再查表，若小于所需值报错 |
| `plate_mm` | `[长,宽,外露厚]` | `[180,180,20]` | 吊点预埋板/吊环座示意体尺寸（长宽为顶面平面，厚为顶板顶面以上外露高度） |
| `embed_depth_mm` | number | `60` | 示意体向下埋入顶板的深度（`z=H-embed_depth` 起） |
| `check_clash` | bool | `false` | 是否把吊点加入二维冲突筛查；默认关闭以免与 P02 上 B1/B2/预埋件误报 |
| `panel_extra_mass_kg` | object | `{}` | 各板附加质量，如 `{"P06": 5000}`，可覆盖任意 P01–P06；设备、吊耳、二次结构、混凝土调差都可折算到这里 |
| `points` | array | `[]` | `layout=manual` 时必填：`[{id,x_mm,y_mm,note}]`，数量须等于 `count`，坐标为箱体局部平面坐标 |
| `note` | str | `""` | 方案备注 |

计算规则（重量变化自动重算）：

1. **板重与重心**：逐板 `P01–P06` 计算 `mass = 净体积(已扣门窗/MEP洞口) × density_kg_m3 + panel_extra_mass_kg[板号]`；板重心按板包围盒中心近似；总重与重心为各板质量加权平均。
2. **自动布置**：长边方向放 `count/2` 列（6 点为 3 列）、短边方向 2 排；默认内缩 = `auto_inset_mm`（默认 `min(500, max(edge_margin+50, 0.15×min(L,W)))`）。`center_mode="com"` 时将布置中心平移到当前重心，再按 `edge_margin_mm` 夹持到顶板内；发生夹持时给出 `LIFTING_LAYOUT_CLAMPED` 警告，反力仍按夹持后的实际坐标重算。
3. **各点反力**：按等刚度最小范数解（`min ΣR_i²`，满足 `ΣR_i=W`、`ΣR_i x_i=W x_c`、`ΣR_i y_i=W y_c`），最小二乘 3×3 解；不依赖有限元。负反力（`< -max(1kg, 0.01×W/n)`）报 `LIFTING_UNSTABLE`；最大反力 `> 1.25×平均反力+1kg` 给 `LIFTING_UNEVEN_LOAD` 警告。
4. **吊索拉力与 WLL**：单点设计竖向荷载 `= max(0,R_i) × dynamic_factor × uneven_factor`；单点吊索拉力 `= 设计竖向荷载 / sin(sling_angle_deg)`；`wll_required = max(各点吊索拉力)`；未显式设 `wll_kg` 时从 `wll_options_kg` 取最小满足 `≥ wll_required` 的档位，否则报 `LIFTING_WLL_INSUFFICIENT`；`utilization = wll_required / wll_selected`，`>0.95` 给 `LIFTING_HIGH_UTILIZATION` 警告。
5. **建模**：每个吊点生成一个 `box` DirectShape，`host="P02"`、`kind="lifting_point"`、`role="lifting_point"`、`revit_category="structural_framing"`，范围 `x±plate_l/2, y±plate_w/2, z∈[H-embed_depth, H+plate_t]`。默认编号 `LP-01`…，手工 `points[].id` 可自定义（仍须全局唯一）。爆炸偏移时随 P02 平移；`plan.lifting_points` 中坐标为拼装状态名义坐标。

常用约束/警告：`BAD_LIFTING_CONFIG/COUNT/HOST/LAYOUT/POINTS/WLL`（配置错误）、`LIFTING_MARGIN_TOO_SMALL`、`LIFTING_GEOMETRY_TOO_SMALL`、`LIFTING_POINT_OUTSIDE_ROOF`、`LIFTING_POINTS_TOO_CLOSE`、`LIFTING_LAYOUT_DEGENERATE`、`LIFTING_UNSTABLE`、`LIFTING_WLL_INSUFFICIENT`（以上为阻断错误，生成计划时带 `LP:` 前缀）；`LIFTING_LAYOUT_CLAMPED`、`LIFTING_UNEVEN_LOAD`、`LIFTING_HIGH_UTILIZATION`（警告）。仅做方案级估算，不替代吊点锚固、吊耳、焊缝、混凝土局压/冲切与吊装专项验算。

最小示例：

```json
"lifting_points": {
  "enabled": true,
  "host": "P02",
  "count": 6,
  "layout": "auto",
  "center_mode": "com",
  "density_kg_m3": 2500,
  "dynamic_factor": 1.5,
  "uneven_factor": 1.25,
  "sling_angle_deg": 90,
  "panel_extra_mass_kg": {"P06": 5000},
  "note": "按各板净重自动求重心并选 WLL"
}
```

## 15. 校验、冲突与错误码

- 全局 `id` 唯一范围扩展到 `openings`、`vertical_joints`、`horizontal_joints`、`mep_sleeves`、`embedded_parts`、`reserved_ducts`、`reservations`、`extra_parts`、`rebar_groups`、`shell_meshes`、`lifting_points.points[].id`；缺省前缀依次为 `O/VJ/HJ/MS/EP/RD/RS/XP/RB/SM/LP-01`。
- 冲突筛查按**宿主板件投影范围**比较不同 `group` 的占用矩形（门窗洞、竖向接头、竖向顶/导向板、水平接头、MEP 套管/洞口、自定义预埋件、`reserved_ducts`，以及显式 `check_clash:true` 的 `extra_parts`/`reservations`/`lifting_points`）。`rebar_groups` 与 `shell_meshes` 不参与该二维筛查。不同 group 净距 `< clash_margin_mm` 报 `CLASH_<host>`。
- 只要存在任何 error，`plan.status="ERRORS"`，不得进入 Dynamo 写入；warning 不阻断。

常见错误码与处理：

| 错误码 | 含义 / 处理 |
|---|---|
| `UNKNOWN_KEY` / `MISSING_KEY` | 字段拼错或缺必填；按本文档修正 |
| `BAD_PROJECT_ID` | `project_id` 仅允许 1–32 位 ASCII 字母、数字、`_`、`-` |
| `BOX_TOO_NARROW/BOX_TOO_LOW/BOX_THIN/BOX_TOO_SMALL` | 箱体尺寸不满足最小几何约束 |
| `BAD_JOINT_SCHEME` | 仅支持 `long_wall_full` |
| `BAD_VERTICAL_NESTING` / `BAD_VERTICAL_WALL` / `DUCT_TOO_WIDE` / `PLATE_TOO_WIDE` / `VERTICAL_OUT_OF_WALL` / `SLEEVE_TOO_LONG` / `BAD_BAR_RANGE` / `BAR_ABOVE_WALL` / `PLATES_EXCEED_HEIGHT` | 竖向接头参数或位置不合规；外伸插筋需 `allow_projection:true` |
| `BAD_U_SECTION` / `U_TOO_DEEP` / `BAD_PBL_D` / `BAD_PITCH` / `BAD_Z_RANGE` / `HJ_TOO_SHORT` / `HORIZONTAL_OUT_OF_WALL` / `NO_PBL_ROWS` | 水平接头参数或位置不合规 |
| `BAD_MEP_NESTING` / `BAD_SLEEVE_WALL` / `BAD_CUT_MODE` / `BAD_CUT_SIZE` / `WALL_CIRCLE_CUT_UNSUPPORTED` / `MEP_OUT_OF_WALL` / `MEP_OUT_OF_SLAB` / `SLEEVE_TOO_SHORT` | MEP 套管或切洞参数不合规 |
| `BAD_OPENING_HOST` / `OPENING_OUT_OF_WALL` / `OPENING_TOO_HIGH` / `OPENING_DEGENERATE` | 门窗洞只能开在 P03–P06，且须满足边距与高度限制 |
| `BAD_EMBED_*` / `EMBED_OUT_OF_HOST` / `BAD_CATEGORY` | 自定义预埋件几何/类别/宿主不合规 |
| `BAD_WALL_LAYERS` | `wall_layers_mm` 不是 2–6 个正数，或总厚与 `box_mm.wall` 不一致 |
| `BAD_DUCT_*` / `DUCT_TOO_WIDE_FOR_CORE` / `DUCT_SIDE_CLEARANCE` / `DUCT_OUT_OF_BOX` / `DUCT_OUT_OF_WALL` | 预留波纹管几何、直径嵌套或位置不合规；贴边/翼墙构造用 `allow_outside_panel:true` |
| `BAD_RESERVATION_*` / `RESERVATION_OUT_OF_HOST` | 预留块/圆标记字段或宿主检查不合规 |
| `BAD_EXTRA_*` / `EXTRA_OUT_OF_BOX` | 附属构件类型/几何/包围盒不合规 |
| `BAD_REBAR_*` / `NO_REBAR_BARS` / `REBAR_OUT_OF_HOST` | 直筋组轴、分布、范围或宿主检查不合规 |
| `BAD_MESH_*` / `NO_WALL_LAYERS` / `SHELL_MESH_THICKNESS` / `SHELL_MESH_RANGE` | 模壳网缺少三层墙分层、壳厚放不下网片或墙板范围不足 |
| `BAD_LIFTING_*` / `LIFTING_MARGIN_TOO_SMALL` / `LIFTING_GEOMETRY_TOO_SMALL` | 吊点配置字段、数量、宿主、手工点位或边缘净距不合规 |
| `LIFTING_POINT_OUTSIDE_ROOF` / `LIFTING_POINTS_TOO_CLOSE` / `LIFTING_LAYOUT_DEGENERATE` | 手工吊点越过边缘净距、点距不足或全部共线/重合 |
| `LIFTING_UNSTABLE` / `LIFTING_WLL_INSUFFICIENT` | 静力反力出现负值（重心偏出吊点包络）或选型/显式 WLL 小于单点最大吊索拉力；须调布置或放大 WLL |
| `DUP_ID` / `DUP_ELEMENT_ID` | 组号或元素 ID 重复 |
| `CLASH_<host>` | 不同细部组在宿主上间隙不足；调整位置或核对 `clash_margin_mm` |
| `BAD_LIST` / `BAD_CONFIG` | 顶层不是对象或数组字段不是数组 |
| `DESIGN_REVIEW_REQUIRED`（warning） | 始终存在，提醒设计复核，不是错误 |
| `DUCT_TIGHT_CLEARANCE`（warning） | 波纹管单侧余量 <12 mm 但 ≥0；参考模型余量为 12 mm |
| `RESERVED_DUCT_OUTSIDE_PANEL` / `RESERVED_DUCT_OUTSIDE_BOX`（warning） | 管中心位于名义墙板/箱体之外但已设 `allow_outside_panel:true`，须按翼墙或原模型复核 |
| `LIFTING_LAYOUT_CLAMPED`（warning） | 自动吊点布置重心对中受边缘净距限制被夹持；反力已按实际坐标重算 |
| `LIFTING_UNEVEN_LOAD`（warning） | 最大吊点反力超过平均反力 1.25 倍；建议对中或重布 |
| `LIFTING_HIGH_UTILIZATION`（warning） | 选型 WLL 利用率超过 95%；建议放大一档或降低单点荷载 |

## 16. plan.json 输出结构

顶层键：`schema`（固定 `"eimc-plan/v1"`）、`app_tag`（`"EIMC.SKILL"`）、`status`（`"OK"`/`"ERRORS"`）、`project_id`、`units`、`config`、`summary`、`counts`、`panels`、`opening_cuts`、`elements`、`vertical_joints`、`horizontal_joints`、`mep_sleeves`、`embedded_parts`、`reserved_ducts`、`reservations`、`extra_parts`、`rebar_groups`、`shell_meshes`、`lifting_points`、`assembly`、`checks`。

- `summary`：`box_mm`、`wall_layers_mm`、`shell_thickness_mm`、`core_thickness_mm`、`clear_width_mm`、`clear_height_mm`、`panel_count`、`element_count`、`opening_count`、`opening_cut_count`、各类接头与扩展部件数量、`lifting_point_count`、`lifting_total_mass_kg`、`lifting_required_wll_kg`、`lifting_selected_wll_kg`、`lifting_utilization`、`total_net_concrete_m3`、`total_shell_volume_m3`、`total_core_concrete_m3`、`assembly_state`。`counts` 同步有 `lifting_points`。
- `panels[]`：`id/name/kind`、`origin`、`thickness_mm`、`bbox_mm`、`level_mm`、`thickness_axis`、`openings`、`net_volume_m3`；墙板另有 `start_mm`、`end_mm`、`height_mm`、`base_level_mm`、`top_level_mm`、`axis`、`axis_min_mm`、`axis_max_mm`、`across_center_mm`、`wall_layers_mm`、`shell_thickness_mm`、`core_thickness_mm`，楼板以 `level_mm` 与 `bbox_mm` 表达。
- `opening_cuts[]`：`id/host/kind/shape`；墙洞含 `p0,p1`，板洞含 `center,diameter_mm`（circle）或 `lo,hi`（rect）。
- `elements[]`：`id/group/host/kind/role/revit_category/geometry`。`geometry.shape` 为 `tube`（`p,q,od_mm,id_mm`）、`rod`（`p,q,d_mm`）、`box`（`lo,hi`）、`perforated_plate`（`extrude_axis,lo,hi,hole_d_mm,holes`）或 `rod_array`（`bars:[{p,q,d_mm},...],bar_d_mm`）。
- `reserved_ducts[]`：`id/panel/x_mm/y_mm/z0_mm/z1_mm/outer_d_mm/inner_d_mm/core_width_mm/side_clear_mm/across_mm/allow_outside_panel/note`。
- `reservations[]`：`id/host/shape/purpose/note`；`extra_parts[]`：`id/host/kind/category/note`；`rebar_groups[]`：`id/host/bar_d_mm/run_axis/dist_axis/fixed_mm/bar_count/layer/note`；`shell_meshes[]`：`id/panel/face/dia_mm/pitch_mm/cover_mm/layers/bar_count/note`。
- `lifting_points`：未启用时仅 `{"enabled": false, ...}`；启用时含 `enabled/host/layout/center_mode/count/total_mass_kg/concrete_mass_kg/extra_mass_kg/density_kg_m3/dynamic_factor/uneven_factor/sling_angle_deg/edge_margin_mm/auto_inset_mm/spacing_min_mm/plate_mm/embed_depth_mm/com_local_mm/com_world_mm/panel_weights[]/wll_required_kg/wll_selected_kg/total_capacity_kg/utilization/governing_point/points[]/note`。`panel_weights[]` 含 `panel/net_volume_m3/concrete_mass_kg/extra_mass_kg/total_mass_kg/share/centroid_local_mm/centroid_world_mm`；`points[]` 含 `id/x_mm/y_mm/z_mm/world_xyz_mm/reaction_kg/design_vertical_load_kg/sling_tension_kg/wll_kg/utilization/note`。吊点元素在 `elements[]` 中为 `kind=role="lifting_point"`、`revit_category="structural_framing"`、`geometry.shape="box"`。
- `checks`：`errors[]`、`warnings[]`（含 `code/message`）、`clash_screen`、`error_count`、`warning_count`。
- 示例 M04 结果：6 片板、34 个细部元素、5 处真实切洞（3 门窗洞+2 MEP 洞）、2 个 VJ、1 个 HJ、2 个 MEP、1 个 EP，净混凝土约 15.975 m³；未启用吊点。
- 示例 MC-R05 结果（`assets/mc_r05_settings.json`）：6 片板、71 个细部元素（65 + 6 个吊点 `LP-01`–`LP-06`）、3 处真实墙洞、24 根预留波纹管、6 个预留块/孔标记、2 个附属梁、5 组直筋、4 组模壳网；净混凝土约 15.572 m³（其中模壳约 2.642 m³、后浇芯约 12.930 m³）；吊点总重约 38930.1 kg，重心 (4.8, 78.2) mm，自动内缩 500 mm，各点反力约 6488.4 kg，单点所需 WLL 12165.7 kg，选型 15000 kg，利用率 81.1%；含若干 `RESERVED_DUCT_OUTSIDE_*` 警告。

## 17. 旧版 R6 settings.json 兼容

当配置不含 `schema_version` 且含 `openings_mm` / `vertical_joint_mm` / `horizontal_joint_mm` 任一字段时，内核自动按旧 R6 结构转换并给出 `LEGACY_R6_CONVERTED` 警告：

- `openings_mm.front_door=[u,width,height]` → D01/P03 门洞；`front_window` / `back_window=[u,width,sill,height]` → W01/P03、W02/P04 窗洞。
- `vertical_joint_mm`：`duct_outer_d/duct_inner_d/sleeve_outer_d/sleeve_inner_d/sleeve_length` 直接映射，`insert_d → starter_bar_d`，并令 `starter_bar_top = sleeve_length-30`；在 P03、P04 的 `u=-L/2+edge_x` 各生成一个 VJ。
- `horizontal_joint_mm`：同名键覆盖水平默认值，在 P03 `end=max` 生成一个 HJ。
- 旧包中的钢筋网、吊点（WLL/锚固）与荷载字段不导入，也不做旧字段映射；如需吊点，改用新版 `lifting_points` 方案级重量/重心/反力/WLL 估算。

## 18. CLI 与文件输出

```powershell
python scripts/eimc_kernel.py --config settings.json --out-dir out_M04
```

stdout 输出 JSON 摘要（`status/errors/warnings/counts/plan/bom/report`），并在 `--out-dir` 写：

- `plan.json`：供 `make_dyn.py` 与 Revit 写入脚本使用；不要手改。
- `bom.csv`：UTF-8 with BOM，按类别汇总板件、竖向连接、水平连接、预留管线、预埋件、预留波纹管、预留块/孔、附属构件、配筋组、模壳网与吊点。
- `report.md`：离线校验报告，含错误/警告、板件表、吊点方案与重量分配表（各板重量/重心、吊点反力/设计拉力/WLL/利用率）、接头参数、拼缝表与工程边界提醒。

退出码：`0=status OK`，`1=status ERRORS`，`2=配置读取失败`。即使有错误也会写出三个文件，便于查看 `checks.errors`。

```powershell
python scripts/make_dyn.py --version 2022 --plan out_M04/plan.json --action preview --target P03 --out out_M04/EIMC_M04_2022.dyn
```

`make_dyn.py` 会拒绝状态不是 `OK` 的 plan，并校验生成文件的 JSON/XML 可解析且内嵌写入脚本可被 Python 3 `compile()`。