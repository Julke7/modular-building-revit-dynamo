# Revit + Dynamo 操作手册（Playbook）

本文档说明如何在 Revit 中运行本技能的 `.dyn`、每个动作的精确行为、验证清单与排错。先读 `SKILL.md` 掌握总流程，字段细节查 `schema.md`。

## 目录

1. [版本、输入与运行模式](#1-版本输入与运行模式)
2. [端到端操作步骤](#2-端到端操作步骤)
3. [六个动作的行为](#3-六个动作的行为)
4. [Revit 端实际创建了什么](#4-revit-端实际创建了什么)
5. [标记、过滤与视图显示](#5-标记过滤与视图显示)
6. [爆炸展示与重新拼装](#6-爆炸展示与重新拼装)
7. [墙板圆形洞口流程](#7-墙板圆形洞口流程)
8. [已知边界](#8-已知边界)
9. [实机验收清单](#9-实机验收清单)
10. [排错表](#10-排错表)
11. [修改写入脚本或 Dynamo 图](#11-修改写入脚本或-dynamo-图)

## 1. 版本、输入与运行模式

- `assets/EIMC_Box_Write_2022.dyn`：JSON 图，骨架来自 Revit 2022 / Dynamo 2.10 可运行的开洞脚本，5 个节点、4 条连线：3 个 `StringInputNode` → Python 节点 → `Watch` 节点。
- `assets/EIMC_Box_Write_2019.dyn`：XML 图，骨架来自 Revit 2019 / Dynamo 1.3.3 的 R6 主图，3 个节点、2 条连线：Code Block `{"preview","","P03"};` → Python 节点 → `Watch` 节点。
- 两版都设为 **Manual** 运行，不要切 Automatic；Python 节点分别兼容 IronPython 2.7（Dynamo 1.3/2.x）与 Python 3 引擎（如 Revit 2024+ 的 CPython；需重新保存/确认 Dynamo 引擎设置）。
- 输入含义（两版一致）：

| 输入 | 取值 | 说明 |
|---|---|---|
| `IN[0]`（2019 为列表第 1 项） | `plan.json` 绝对路径 | 可含中文路径；若 Dynamo 读不到，移到纯 ASCII 路径重试 |
| `IN[1]` | `preview` / `build` / `replace` / `hide` / `isolate` / `reset` | 缺省 `preview` |
| `IN[2]` | `P01`–`P06` / `all` | 仅 `hide`/`isolate` 使用；`reset` 忽略并强制 `all` |

- 2019 图在 Dynamo 1.3 中把三个值放在一个列表里传给 `IN[0]`；写入脚本的 `parse_inputs` 同时接受“单个列表/元组”和“三个独立输入”两种形态。
- 运行结果始终是 Watch 可读的字符串列表，不向 Dynamo 抛异常：
  - 成功：`【EIMC.SKILL】预览（不修改模型）` 或 `【EIMC.SKILL】写入完成` 或 `【EIMC.SKILL】视图模式已更新`；
  - 失败：`【EIMC.SKILL】未完成`，第二行为错误消息，第三行为 traceback（提交问题时附上这三行）。

## 2. 端到端操作步骤

1. 通用箱体复制 `assets/example_settings.json`；MC-R05 风格可复制 `assets/mc_r05_settings.json`（其中门窗洞、B1/B2 平面位置、W4 圆洞为示意值，先按原模型/图纸核对替换）。确认 `project_id` 在同一 RVT 中未被使用，或准备用 `replace` 重建。
2. 运行内核：
   ```powershell
   python <skill>/scripts/eimc_kernel.py --config settings.json --out-dir out_M04
   ```
   要求 stdout `status="OK"`；否则按 `report.md` / `checks.errors` 修正后重跑。
3. 生成绑定路径的 Dynamo 图（推荐，避免手工找节点）：
   ```powershell
   python <skill>/scripts/make_dyn.py --version 2022 --plan <绝对路径>/out_M04/plan.json --action preview --target P03 --out <绝对路径>/out_M04/EIMC_M04_2022.dyn
   ```
   Revit 2019 用 `--version 2019`。`--plan` 留空时生成的图第一个输入为空，可在 Dynamo 里手工填。
4. 在 Revit 打开项目**工作副本**（`.rvt`），确认处于三维视图或任意可操作视图；建议先保存并备份。
5. 打开 Dynamo（管理 → Dynamo，或外部 Dynamo 启动后切换关联 Revit），打开第 3 步生成的 `.dyn`；确认运行模式 Manual，点击运行。
6. 先看 `preview` 的 Watch：确认 Revit 版本、文档标题、`可写：是`、墙类型/楼板类型/材质均非“缺失”、`资源检查通过`；若提示已有同项目标记，决定 `replace` 还是换 `project_id`。
7. 将 `action` 改为 `build` 再运行（或重新用 `make_dyn.py --action build` 生成并重新打开）。确认 Watch 显示 `写入完成`，记录板数、洞口数、DirectShape 数、创建总数。
8. 在三维视图逐项核对（见 §9）。若发现配置要改：改 `settings.json` → 重跑内核 → 生成 `action=replace` 图 → 运行；每次重建都会先删本项目标记元素再建。
9. 交付时附上 `report.md`、`bom.csv` 与实机核对结果；不要把“离线自测通过”写成“Revit 实机验证通过”。

## 3. 六个动作的行为

| action | 是否改模型 | 行为 | 前置条件 |
|---|---|---|---|
| `preview` | 否 | 输出计划摘要、Revit 版本、文档、可写性、资源检查、已有标记数量、使用提示；不创建任何元素 | plan 状态 `OK`；文档已打开且非族文档 |
| `build` | 是 | 在一个 SubTransaction 中创建 6 片板、真实洞口、全部 DirectShape；提交前逐个校验 `doc.GetElement(id) != null`；任一失败整体回滚 | 可写项目文档；无同项目标记；资源预检通过 |
| `replace` | 是 | 在同一 SubTransaction 内删除所有 `EIMC.SKILL|<project_id>|` 标记元素（含宿主挂接的洞口），再重建 | 可写项目文档；资源预检通过 |
| `hide` | 是（仅临时视图状态） | 在当前活动视图临时隐藏目标板及其挂接细部；空目标时默认 `all` | 活动视图非空；至少找到一个可隐藏的标记元素 |
| `isolate` | 是（仅临时视图状态） | 在当前活动视图临时隔离目标板及其挂接细部 | 同上 |
| `reset` | 是（仅临时视图状态） | 关闭临时隐藏/隔离模式（`DisableTemporaryViewMode`） | 活动视图非空 |

补充：

- `build`/`replace` 忽略 `target`；`hide`/`isolate`/`reset` 仍需 plan 路径，因为要从 plan 读取 `project_id`。
- `replace` 仅删除带本技能标记的板、洞口（随宿主删除）和 DirectShape；不会删除类型、标高、材质或其他插件/用户元素。
- 写入前先做纯几何准备：所有 DirectShape 的实体（挤出几何）在触碰文档之前构造完毕；几何构造失败不会留下半成品。
- `SubTransaction` 失败时只回滚本子事务；如果回滚本身异常会被吞掉并保留原始错误，输出里会带 traceback。

## 4. Revit 端实际创建了什么

### 4.1 板件与类型

- **楼板 P01/P02**：`doc.Create.NewFloor(profile, floorType, level, True)`，轮廓为矩形四条线。
  - Revit 楼板从标高向下长厚，因此写入脚本把**标高和轮廓放在板的顶面 z=hi_z**：P01 标高 160 mm（占 0–160），P02 标高 3000 mm（占 2850–3000）。不要改成底标高，否则板会整体下移一个板厚。
  - 楼板类型命名：`EIMC.SKILL_<project_id>_<P01/P02>_<厚度mm>`；从项目第一个非基础板 `FloorType` 复制并设为单层结构层。
- **墙板 P03–P06**：`DB.Wall.Create(doc, line, wallType.Id, level.Id, height, 0, False, True)`。
  - 起点 `start_mm`、终点 `end_mm` 在墙底 z=bottom；高度 `height_mm=H-bottom-roof`；墙顶到 H-roof。
  - 创建后立刻调用 `WallUtils.DisallowWallJoinAtEnd(wall, 0)` 和 `(1)`，禁止预制板端部自动连接；如果该调用失败，视为阻断错误并整体回滚（保持六片板独立）。
  - 墙类型命名：未分层时 `EIMC.SKILL_<project_id>_Wall_<厚度mm>`；有 `box_mm.wall_layers_mm` 时 `EIMC.SKILL_<project_id>_Wall_<30_180_30>` 这类分层后缀。从项目第一个 `WallKind.Basic` 墙类型复制并生成组合结构：最厚层为 `Structure`，其余层为 `Substrate`（Revit 组合结构只允许一个结构层；不要把所有层都设为 Structure）。
  - 注意：`WallUtils.DisallowWallJoinAtEnd` 在部分 Revit 版本/墙类型下可能因墙端已经连接或 API 限制抛错；脚本会回滚并给出 traceback，需按实机版本确认。
- **标高**：按板顶/墙底 Z 查找 0.5 mm 内已有标高复用，否则 `Level.Create` 并命名 `EIMC.SKILL_<project_id>_<Slab_P0x|WallBase_P0x>_<zmm>`。同 Z 的 P01 顶（160）与墙底（160）会复用同一标高。
- **材质**：优先选名称/类别含 `concret` 或 `混凝土` 且带结构资产的材料；其次任意结构材料；再次任意材质。资源预检要求项目至少有：1 个基本墙类型、1 个非基础楼板类型、1 个材质；否则阻断并列出缺失项。
- **资源类型限制**：`DirectShape.IsValidCategoryId` 检查结构框架与特殊设备类别在项目模板中可用；不可用则预检阻断。若项目模板限制严格，换用标准建筑/结构模板或调整类别。

### 4.2 真实洞口

- **墙洞**：`doc.Create.NewOpening(wall, xyz(p0), xyz(p1))`。p0/p1 为洞口对角点，位于墙中心线平面（由内核 `wall_fit_point` 生成）；涵盖 `openings` 门窗洞与墙板 MEP 矩形套管的 `_cut`。
- **板洞**：`doc.Create.NewOpening(floor, curves, True)`。
  - 圆洞：两段 `Arc.Create(p0,p2,p1)` / `Arc.Create(p2,p0,p3)` 组成闭圆，水平面在板顶 `z=hi_z`；
  - 矩洞：四条 `Line.CreateBound` 组成 `CurveArray`，同样投影到板顶 `z=hi_z`；
  - 内核 plan 中板洞 Z 取板底，写入脚本会平移到板顶平面 `floor_top_z`，仅 XY 位置与尺寸生效。
- 洞口不单独写注释标记，随宿主墙/板存在；`hide`/`isolate` 宿主时一起不可见。

### 4.3 DirectShape 细部

- 类别映射：`structural_framing → OST_StructuralFraming`，`specialty_equipment → OST_SpecialityEquipment`。
- 创建：`DirectShape.CreateElement(doc, ElementId(category))`，设置 `ApplicationId="EIMC.SKILL"`、`ApplicationDataId="<project_id>|<element_id>"`，再 `SetShape(List[GeometryObject])`。
- 几何：
  - `tube`（VJ 波纹管、套筒、MEP 套管、预留波纹管）：两个同心圆环曲线 → `CreateExtrusionGeometry`，外环+内环自动形成空心管；
  - `rod`（VJ 插筋、PBL 拉杆、圆洞占位标记）：圆截面挤出圆柱；
  - `box`（端板、导向板、U 型钢腹板/翼缘、自定义盒体、预留块、B1/B2 梁）：矩形挤出；
  - `perforated_plate`（PBL 板）：带孔挤出板，外轮廓 1 个环 + 每个孔 1 个圆环，共 `1+孔数` 个 `CurveLoop`；圆均拆成两段弧，满足“不得用单条闭合曲线作环”的 API 要求；
  - `rod_array`（直筋组、模壳网）：一个 DirectShape 内添加多根圆柱实体，每根钢筋对应一个独立 Extrusion solid；`DirectShape.SetShape(objects)` 一次接收全部实体。
- 重要：VJ 插筋、`rebar_groups`、`shell_meshes` 都是 DirectShape 结构框架类圆杆，不是原生 `Rebar`；BOM 与 plan 仅表达几何和对位，不能直接用于翻样或钢筋明细表。

## 5. 标记、过滤与视图显示

- 标记写实例参数 `ALL_MODEL_INSTANCE_COMMENTS`（“注释”）：`EIMC.SKILL|<project_id>|<key>`。
  - 板件：`EIMC.SKILL|M04|P03`；
  - 宿主细部：`EIMC.SKILL|M04|P03|VJ-01_duct`（key = `<host>|<element_id>`）；
  - 无宿主预埋件：`EIMC.SKILL|M04|EP-02`。
- 同时写 `ALL_MODEL_MARK`（“标记”）为人读形式 `M04-P03` / `M04-P03-VJ-01_duct`。
- 若某类别 DirectShape 不提供可写“注释”，自动降级把完整 `EIMC.SKILL|...` 写入“标记”，`collect_tagged` 同时识别 Comments 与 Mark；两者都不可写才报错。
- `hide`/`isolate` 按前缀匹配：`target=P03` 匹配 `P03` 与 `P03|...`（板件本身 + 挂接在 P03 的 VJ/HJ/MEP/EP 细部）；`target=all` 匹配整个项目；`target` 大小写不敏感。
- 视图操作仅临时隐藏/隔离，不改变元素属性；`reset` 关闭 `TemporaryHideIsolate` 模式。`CanBeHidden(view)` 为 false 的元素会跳过。

## 6. 爆炸展示与重新拼装

- 在 `assembly.panel_offsets_mm` 中给需要拆出的板设置偏移，例如 `{"P03":[0,-1200,0],"P05":[-800,0,0]}`（单位 mm，相对箱体局部坐标）。
- 内核会把该板及其细部（包括 P03 的管、插筋、PBL、套管、预留块、直筋组、壳网等）整体平移，并更新受影响的洞口坐标；`summary.assembly_state` 变为 `exploded`，`assembly.seams` 中会显示名义缝隙警告 `EXPLODED_LAYOUT`。`reservations`、`extra_parts`、`rebar_groups`、`shell_meshes` 也遵循同一“按 host 平移”规则。
- 生成 `action=replace` 图并运行，模型会显示拆开的板件；由于墙板独立且禁止自动连接，移动后不会互相咬合。
- 重新拼装：把所有偏移改回 `[0,0,0]` 或清空 `panel_offsets_mm`，重跑内核（`assembled`），再 `replace`。不要试图在 Revit 里手工移动板件后继续用旧 plan 做 `replace`，直接重建最稳。

## 7. 墙板圆形洞口流程

写入器对墙板只支持矩形原生洞口（`cut_mode=rect`）或不开洞（`none`）。如需墙板圆洞：

1. 在 `mep_sleeves` 中把该实例设为 `"cut_mode":"none"`，仍可生成圆套管 DirectShape；`sill_mm` 为套管中心距墙底高度。
2. 在 Revit 用空心剪切族开圆洞（推荐，可复用）：
   - 新建“基于面的公制常规模型”族（Generic Models Face-Based）或基于墙的常规模型族；
   - 在族中画圆，创建实心圆柱拉伸，勾选“剪切开口/剪切宿主”（Void Extrusion，Edit Extrusion → “Cuts Opening” 或使用 Void Forms → Extrusion 后 Cut Geometry 宿主墙）；
   - 载入项目，放置在墙板对应面并定位到套管中心；族洞会真实切穿墙板。
3. 或在项目中用内建体量/模型组做空心拉伸（Void Extrusion）→“剪切几何图形”选择该墙板；适合一次性洞口，复用性较差。
4. 回到本技能：更新 `settings.json` 后重跑内核并用 `replace` 重建本技能元素；手工放置的空心族/洞口不属于本技能标记，**不会**被 `replace` 删除，需自行管理位置；若墙板被重建，检查这些族宿主是否失效并重新放置。

## 8. 已知边界

- 本技能在无 Revit/Dynamo 的构建环境中完成；`selftest.py` 只验证内核、图结构和模拟 RevitAPI 下的 Python 流程，**未在真实 Revit 中运行过**。首次使用必须在工作副本中按 §9 验收。特别是多层组合墙类型（`CompoundStructure`）与单个 DirectShape 内大量 `rod_array` 实体（壳网每元素几十至上百根圆柱）在真实 Revit 中的性能与 API 约束需要实机确认。
- 未生成原生 `Structural Rebar`；插筋、`rebar_groups`、`shell_meshes` 都是圆杆 DirectShape，不能直接出钢筋明细表或用于钢筋翻样/碰撞审批；闭合箍筋、弯钩、搭接与完整 Q1–Q3 明细尚未参数化。
- `reservations` 只是实体占位标记，不会真实切出 J1–J5 方孔或圆洞；墙板真实圆洞仍需 §7 的空心剪切族流程。`assets/mc_r05_settings.json` 的洞口、B1/B2 平面位置、W4 圆洞为示意值，不能直接施工/下料。
- DirectShape 不是参数化族，不能双击编辑参数；修改请改 `settings.json` 后重跑内核并 `replace`。
- 不校核节点承载力、锚固长度、焊缝、灌浆、防火、吊点锚固、吊装专项方案与规范符合性；`DESIGN_REVIEW_REQUIRED` 警告始终存在。`lifting_points` 只提供方案级重量/重心/各点反力/WLL 估算（预埋板/吊环座为单 box 示意体，不含吊环、锚筋、焊缝、局压/冲切与吊索具刚度），不得直接作为起吊方案审批依据。旧 R6 的吊点 WLL/锚固与荷载数据不导入。
- `replace` 不删除旧墙/楼板类型、标高和材质；改变厚度、`wall_layers_mm` 或 `project_id` 后旧类型会留存在项目中，需要时在 Revit 项目浏览器手工清理。
- 板面圆洞通过两段弧近似整圆，Revit 会按真实圆弧处理；墙板圆洞仍需 §7 的族流程。
- 同一 `project_id` 的 build 会因已有标记而拒绝，这是防误覆盖设计；请勿绕过脚本手工删标记。
- 首次修改 `eimc_revit_writer.py` 后必须重跑 `make_dyn.py` 更新两版 `.dyn`，否则资产内嵌旧脚本；自测通过后仍需实机预览。

## 9. 实机验收清单

在 Revit 工作副本中运行后逐项确认：

1. `preview` 输出包含正确的 Revit 版本、文档标题、`可写：是`、`资源检查通过`；无同项目标记或明确选择 `replace`。
2. `build` 输出 `写入完成`，数字与 plan 一致（M04 示例：板 6，真实洞口 5，DirectShape 34，总计校验 45 个新元素存在）。
3. 三维视图中 6 片板位置正确：P01 占 z=0–160，P02 占 2850–3000，四墙 z=160–2850；无墙端自动连接/自动延伸；墙/板厚度与 plan 一致。
4. 洞口：P03 有 D01、W01 和 MS-01 矩形洞，P04 有 W02，P02 有 MS-02 圆洞；剖面/三维查看洞贯穿宿主。
5. 细部：VJ-01/VJ-02 各有波纹管、套筒、插筋、顶板、导向板；HJ-01 有 U 型钢三块、PBL 带孔板、17 根拉杆；MS-01/02 有套管；EP-01 有预埋盒；类别为结构框架/特殊设备。
6. 选择板或细部，查看“注释”是否为 `EIMC.SKILL|M04|...`，标记是否为 `M04-...`；若用了 Mark 降级，确认仍能被 `hide` 找到。
7. `hide` P03：P03 与挂接其上的 27 个细部隐藏（总计 28）；`isolate` P04：P04 + VJ-02 五件 + EP-01（总计 7）；`reset` 后恢复。
8. 改一个参数重跑内核 → `replace`：旧标记元素被删除、新元素生成，项目内其他元素未受影响；删除/撤销失败时无半成品残留。
9. 设置 `panel_offsets_mm` → `replace` 得到爆炸状态；归零 → `replace` 恢复拼装。
10. 若任一步失败，保存 Watch 中的错误消息与 traceback，并记录 Revit 版本号、Dynamo 版本和失败 action。
11. 可选 MC-R05 实机核对：用 `assets/mc_r05_settings.json` 生成 `out_MCR05/plan.json`，`build` 后应有 6 板、3 个真实墙洞（P03 窗、P06 门、P05 洞）、71 个 DirectShape（24 根预留波纹管、J1–J5+圆标记、B1/B2、5 组 S2 直筋、M1–M4 壳网、6 个吊点 `LP-01`–`LP-06`）；墙类型名含 `30_180_30`，组合结构宽 240 mm；检查 D07/D08 与 D17–D24 的 `RESERVED_DUCT_OUTSIDE_*` 警告是否符合原模型翼墙/贴边构造。
12. MC-R05 吊点核对：`preview` 输出应含“吊点：顶板 P02 共 6 个（auto/com）；总重 38930.1 kg，重心 (4.8, 78.2, 1484.0) mm；单点所需 WLL 12165.7 kg，选型 15000 kg，利用率 81.1%”；三维中 6 块 `180×180×20 mm` 吊点板位于 P02 顶面 z=3000（预埋段下探至 z=2940），注释带 `EIMC.SKILL|MCR05|P02`。改 `panel_extra_mass_kg` 或任一墙板/洞口后重跑内核，`report.md` 的总重、重心、反力和 WLL 应随之变化；`replace` 后旧 `LP-*` 被删除并更新位置。

## 10. 排错表

| Watch 输出 / 症状 | 可能原因 | 处理 |
|---|---|---|
| `请把 plan.json 的绝对路径填入第一个输入节点` | 第一个输入为空或空白 | 填绝对路径，或用 `make_dyn.py --plan` 重新生成图 |
| `找不到 plan.json` | 路径错误/文件未生成 | 检查内核是否已成功输出 `plan.json`；用绝对路径 |
| `当前没有打开的 Revit 文档` | Dynamo 未关联到已打开的 RVT | 从 Revit 内部打开 Dynamo 并打开项目文档 |
| `当前是族文档` | 在 .rfa 中运行 | 切换到 .rvt 项目文档 |
| `当前项目为只读` | 文件只读/受控 | 另存工作副本后重试 |
| `plan 校验失败` / `plan.json 状态不是 OK` | plan 有 errors 或不是本技能版本 | 按 `report.md` 修 `settings.json` 并重跑内核 |
| `LP:LIFTING_UNSTABLE` / `LP:LIFTING_POINTS_TOO_CLOSE` / `LP:LIFTING_POINT_OUTSIDE_ROOF` | 手工吊点偏心导致负反力、点距不足或越边 | 改回 `layout=auto`+`center_mode=com`，或用 `report.md` 的 6 个坐标调整 `points`；确保点距 ≥ `spacing_min_mm` 且不越 `edge_margin_mm` |
| `LP:LIFTING_WLL_INSUFFICIENT` / 警告 `LIFTING_HIGH_UTILIZATION` | 所需单点吊索拉力超过 WLL 档位/显式值，或利用率 >95% | 增加 `wll_options_kg` 档位、显式 `wll_kg`，或调整吊点布置/吊索角/减少附加质量 |
| `项目资源预检失败：项目缺少基本墙类型/普通楼板类型/材质` | 空白或受限项目模板 | 在项目中载入/创建对应的墙类型、非基础楼板类型、材质；或换标准模板 |
| `项目资源预检失败：当前项目不允许 DirectShape 使用类别…` | 模板禁用结构框架/特殊设备类别 | 换用允许这些类别的模板，或扩展 `CATEGORY_MAP` 并重测 |
| `已存在 N 个本项目标记元素` | 同 `project_id` 已 build 过 | 用 `replace`，或换 `project_id` |
| `已存在同名类型但厚度不一致` | 项目已有同名 `EIMC.SKILL_...` 类型但厚度不同（分层墙类型名含 `30_180_30` 后缀） | 改 `project_id`、删除旧类型，或恢复原厚度 |
| 组合结构/多层墙类型创建报错（`CompoundStructure` 相关） | 当前 Revit 版本对多结构层/层功能限制，或基类型不是 Basic Wall | 保持脚本做法：最厚层 Structure、其余 Substrate；换标准 Basic Wall 项目模板；记录版本与 traceback |
| `rod_array` 写入很慢或 DirectShape 拒绝 | 单个 DirectShape 含数百根圆柱实体（M1–M4 壳网） | 先用 `preview`；实机观察性能；必要时减少 `shell_meshes` 范围或层数，或改为按网片分组更细的 DirectShape |
| `取消墙端自动连接失败` | `WallUtils` 异常/版本差异 | 整体已回滚；记录 Revit 版本与 traceback，检查是否墙类型/文档状态异常 |
| `当前视图没有找到可隐藏/隔离的标记元素` | 目标板未创建、拼错 target、当前视图无法显示 | 先 build；target 用 `P01`–`P06` 或 `all`；切到三维视图 |
| `没有活动视图` | 文档无活动视图 | 切到任意平面/三维视图后重试 |
| `创建后校验失败，缺少元素` | Revit 未提交或 API 异常 | 查看 traceback；确认工作副本可写、未被其他事务占用 |
| `元素无法写入“注释”或“标记”` | DirectShape 类别参数受限 | 记录元素 id/category；换类别或调整模板后重测 |
| Dynamo 运行无任何输出 | 图处于 Automatic 被中断、Python 节点未连到 Watch、引擎不兼容 | 设 Manual；检查 3 个输入→Python→Watch 连线；确认 IronPython/CPython 引擎 |
| 楼板位置整体偏低一个板厚 | 有人把楼板标高/轮廓改到了板底 | 保持写入脚本做法：楼板标高与轮廓位于板顶 z=hi_z |
| 墙板圆洞报 `WALL_CIRCLE_CUT_UNSUPPORTED` | 墙板 `cut_mode=circle` | 改 `rect`/`none`，按 §7 用空心剪切族开圆洞 |

## 11. 修改写入脚本或 Dynamo 图

- 写入脚本源文件是 `assets/eimc_revit_writer.py`；`.dyn` 内嵌的是它的完整拷贝。每次修改后必须运行：
  ```powershell
  python scripts/make_dyn.py --version 2022 --out assets/EIMC_Box_Write_2022.dyn
  python scripts/make_dyn.py --version 2019 --out assets/EIMC_Box_Write_2019.dyn
  ```
- 模板位于 `scripts/templates/dynamo_2022.json` 与 `scripts/templates/dynamo_2019.xml`；`make_dyn.py` 会校验 plan 状态（若提供 `--plan`）、替换占位符、解析输出文件并用 `compile()` 检查内嵌脚本。
- 自测：`python scripts/selftest.py`。它包含 31 项测试：
  - 内核测试：M04 样例 plan、六片板坐标、旧 R6 转换、碰撞、越界、直径嵌套、墙圆洞拒绝、爆炸偏移、原点偏移、输出文件；MC-R05 样例（分层墙、预留管、J1–J5、B1/B2、直筋组、壳网）、洞口裁网、无分层拒绝、管径超芯、爆炸平移；吊点默认 6 点总重/重心/等反力/WLL、`panel_extra_mass_kg` 后重心与布置自动平移、手工点位/自定义编号、偏心负反力、WLL 不足、点距过近/越边、奇数与非法宿主拒绝；
  - 图测试：两个资产 `.dyn` 的节点/连线/代码一致性与 `make_dyn.py --plan` 绑定；
  - 模拟 RevitAPI 写入测试：preview 不写模型、build 生成 2 楼板+4 墙+34 DirectShape+5 洞口、楼板顶面放置、replace 重建、hide/isolate/reset、连接失败回滚、2019 列表输入解析；MC-R05 多层墙类型（`30_180_30`）与 `rod_array` 多实体写入、6 个吊点写入与预览摘要。
- 模拟测试不能发现真实 Revit API 的版本差异、类别限制、事务/视图上下文限制；任何写入脚本改动仍需按 §9 在实机复测。
- 不要往资产或模板里写入本机私有绝对路径（`plan.json` 路径由用户运行时绑定）。