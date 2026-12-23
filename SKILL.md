---
name: eimc-revit-dynamo
description: 用于 EI-MC 模块化箱体（高效工业化混凝土模块化多层建筑，含 MC-R05 类 30+180+30 模壳/后浇芯墙板）的 Revit + Dynamo 自动化：根据 settings.json 生成六片预制混凝土板（底板 P01、顶板 P02、前/后长墙 P03/P04、左/右短墙 P05/P06），按拼装或爆炸偏移放置，并批量建立竖向波纹管/套筒/插筋/端板、水平 U 型钢/PBL 穿孔板/拉杆、门窗洞口、MEP 预留套管与切洞、预留波纹管阵列（D01–D30 类）、J1–J5 类预留块/圆洞标记、B1/B2 类附属梁板、直钢筋组、模壳网片 M1–M4 与自定义预埋件；并可按各墙板实际重量/洞口/附加质量计算箱体总重、重心、顶板 6 个吊点自动对中布置、各点反力与 WLL 选型（重量变化后自动重新分配）。当用户提到 EI-MC、MC-R05、模块化箱体、六面箱体、混凝土模块、预制墙板、模壳网、预留波纹管、预留孔/块、Revit 参数化箱体、Dynamo 批量建墙板、箱体拼装、快速插筋、竖向接头、水平 U 型钢、PBL 板、预留套管/洞口或预埋对位件、吊点、吊装重量/重心、6 个吊点、WLL 选型，或要求创建、修改、补齐、排查这套流程时使用。
---

# EI-MC 模块化箱体 Revit + Dynamo

## 核心原则

- 按“**配置 → 离线规划 → Dynamo 写入**”三段式执行：先改 `settings.json`，再用 `eimc_kernel.py` 生成并校验 `plan.json`，最后才在 Revit 中运行 `.dyn` 写入。
- 一切尺寸用毫米（mm）；写入脚本内部换算为 Revit 英尺。不要直接手改 `plan.json` 或 `.dyn` 内嵌代码。
- 只生成几何与对位关系；`lifting_points` 仅做**方案级**重量、重心、各点反力与 WLL 估算，不校核节点承载力、锚固、吊耳/焊缝、吊装专项方案、防火或规范符合性；交付时明确提醒设计复核。
- 写入脚本只操作带 `EIMC.SKILL|<project_id>|...` 标记的元素；不要用它删除或覆盖非本技能创建的模型元素。
- 当前机器若未安装 Revit/Dynamo，只能做离线规划与自测；不得声称已在 Revit 实机验证。

## 资源导航

| 文件 | 用途 |
|---|---|
| `assets/example_settings.json` | M04 通用示例（5700×3900×3000，3 个门窗、2 个 VJ、1 个 HJ、2 个 MEP、1 个预埋件） |
| `assets/mc_r05_settings.json` | MC-R05 风格方案示例（3700×5880×3000，墙板 30+180+30，S1 120/S2 110，24 根预留管、J1–J5、B1/B2 示意梁、5 组 S2 直筋、M1–M4 模壳网、**顶板 6 个吊点**；洞口/梁位等为标注过的示意值） |
| `scripts/eimc_kernel.py` | 离线规划/校验 CLI，生成 `plan.json`、`bom.csv`、`report.md`（含各板重量/重心与吊点反力表） |
| `scripts/make_dyn.py` | 把 `plan.json` 路径、动作、目标板件绑定进 `.dyn`，并重新嵌入写入脚本 |
| `assets/EIMC_Box_Write_2022.dyn` | Revit 2022 / Dynamo 2.10 JSON 图（手动运行，三个字符串输入） |
| `assets/EIMC_Box_Write_2019.dyn` | Revit 2019 / Dynamo 1.3.3 XML 图（手动运行，Code Block 列表输入） |
| `assets/eimc_revit_writer.py` | Revit 写入源码；修改后必须重跑 `make_dyn.py` 重新嵌入 |
| `scripts/selftest.py` | 离线自测：内核、Dynamo 图、模拟 RevitAPI 下的写入/替换/回滚，含 MC-R05 分层墙、`rod_array`、吊点重量/重心/反力/WLL 与重新平衡测试 |
| `references/schema.md` | 完整配置字段、默认值、坐标约定、`plan.json` 结构与错误码 |
| `references/mc-r05-reference.md` | MC-R05 参考模型提取结果、W1–W4 映射、D01–D24/J1–J5/B1/B2/M1–M4 对照、未读全项清单 |
| `references/revit-dynamo-playbook.md` | Revit/Dynamo 端到端操作、动作说明、视图与排错 |
| `references/eimc-domain.md` | EI-MC 业务背景、六片板与接头构造、MC-R05 构造与设计边界 |

## 标准工作流

1. **准备配置**：通用箱体复制 `assets/example_settings.json`；MC-R05 风格直接复制 `assets/mc_r05_settings.json`（先把示意洞口、B1/B2 位置、W4 圆洞标记按原模型核对替换）。按实际项目改 `project_id`、`box_mm`（墙板分层用 `wall_layers_mm`）、`origin_mm`、`openings`、`vertical_joints`、`horizontal_joints`、`mep_sleeves`、`embedded_parts`，以及 MC-R05 扩展的 `reserved_ducts`、`reservations`、`extra_parts`、`rebar_groups`、`shell_meshes`；需要顶面吊点时再加 `lifting_points`（字段细节先读 `references/schema.md`，MC-R05 对照读 `references/mc-r05-reference.md`）。
2. **离线规划校验**：
   ```powershell
   python <skill>/scripts/eimc_kernel.py --config settings.json --out-dir out_<project_id>
   ```
   确认 stdout 的 `status` 为 `OK`、`errors` 为 0，并阅读 `out_<project_id>/report.md`。退出码 0 仅表示 `OK`，`1` 表示计划有错误，`2` 表示配置读取失败。
3. **生成写入图**（推荐绑定路径；也可直接打开资产里的 `.dyn` 手工填路径）：
   ```powershell
   python <skill>/scripts/make_dyn.py --version 2022 --plan out_<project_id>/plan.json --action preview --out out_<project_id>/EIMC_<project_id>_2022.dyn
   ```
   Revit 2019 用 `--version 2019`；`--action` 可为 `preview|build|replace|hide|isolate|reset`，`--target` 为 `P01`–`P06` 或 `all`。
4. **Revit 预览**：打开项目工作副本（先在副本中操作并保存），在 Dynamo 中打开生成的 `.dyn`，确认运行模式为 Manual，运行 `preview`。预览不改模型，只检查 Revit 版本、文档可写性、墙/板类型与材质资源。详细步骤见 `references/revit-dynamo-playbook.md`。
5. **首次写入**：将 `action` 改为 `build`（`target` 对写入无效）再运行。脚本在一个 SubTransaction 内创建 6 片原生楼板/墙、真实门窗与 MEP 洞口以及 DirectShape 细部；任何一步失败会整体回滚。
6. **修改与重建**：改 `settings.json` → 重跑内核 → `action=replace` 并绑定新 `plan.json`。`replace` 只删除本项目标记元素再重建；若已有同项目标记，`build` 会拒绝执行。
7. **顶面 6 吊点与重量联动调整**：在 `lifting_points` 中启用并设 `count: 6`（默认关闭；MC-R05 示例已启用）。改任何墙板厚度/墙板分层/洞口/`panel_extra_mass_kg`（按 P01–P06 加设备、附件或混凝土调差）后重跑内核，脚本会按**当前各板净体积×密度 + 附加质量**重新求总重与重心，自动把 6 个吊点布置中心平移到重心（受边缘净距约束）并重新解各点反力、选 WLL。看 `report.md` 的「吊点方案与重量分配」与 `plan.json` 的 `lifting_points`；方案变了用 `replace` 重建，吊点会随 P02 一起更新。吊点较特殊/受 B1/B2 或预埋件限制时，改 `layout: "manual"` + `points` 指定 6 个平面坐标并设 `check_clash: true` 复检。
8. **爆炸展示 / 重新拼装**：在 `assembly.panel_offsets_mm` 给 P01–P06 设非零 `[dx,dy,dz]`（如 `{"P03":[0,-1200,0]}`）→ 重跑内核 → `replace`；全部归零后重跑内核 → `replace` 即重新拼装。校验始终按零偏移的名义位置检查冲突；吊点作为 P02 的 `host=P02` 元素随顶板平移，`plan.lifting_points` 中的坐标始终是拼装状态的名义坐标。
9. **按板显示**：`action=hide` 或 `isolate`，`target=P03`（或 `all`）隐藏/隔离该板及其挂接细部；`action=reset` 恢复临时视图模式。这三个动作仍需要 `plan.json` 路径以读取 `project_id`。
10. **多箱体**：同一 RVT 中给每个箱体不同的 `project_id`；类型名、标记和重建范围都按 `project_id` 隔离。

## 坐标与板号速记

- `origin_mm` 是箱体中心 XY；Z=0 为底板底面；`+X` 沿长边、`+Y` 沿宽边、`+Z` 向上。
- **P01** 底板 `z=[0,bottom]`；**P02** 顶板 `z=[H-roof,H]`。
- **P03** 前长墙（-Y，门窗主墙）通长 L；**P04** 后长墙（+Y）通长 L。
- **P05** 左短墙（-X）；**P06** 右短墙（+X）；短墙沿 Y 内嵌在前后长墙之间，范围为 `[-W/2+wall, W/2-wall]`。
- 墙板局部坐标：`u_mm` 沿墙板长度，从墙板中心起算；`sill_mm` 在 `openings` 中是窗台距墙底，在 `mep_sleeves` 中是套管中心距墙底。
- **MC-R05 映射**：P03(-Y)=W1 窗侧，P04(+Y)=W3 背侧，P05(-X)=W4 连接侧，P06(+X)=W2 门侧；参考原坐标转中心坐标 `x_local=X_ref-1850`、`y_local=Y_ref-2940`。
- **墙板分层**：`box_mm.wall_layers_mm`（如 `[30,180,30]`，总和必须等于 `box_mm.wall`）；三层对称时内核计算 `shell_thickness=30`、`core_thickness=180`，`shell_meshes` 只能用在这种分层墙上；Revit 墙类型取最厚层为 Structure，其余为 Substrate。
- **扩展预留/配筋**：`reserved_ducts` 用箱体局部绝对 `x_mm/y_mm` 或 `u_mm+across_mm`；`reservations` 的 box 用绝对 `lo_mm/hi_mm`、circle 用墙板 `u_mm/z_center_mm/diameter_mm`；`extra_parts`、`rebar_groups`、`shell_meshes` 细节见 `references/schema.md`。
- **爆炸偏移**：所有带 `host` 的元素（含预留管/块、梁、直筋组、壳网、吊点板）随宿主板一起平移；`host=null` 的附属构件只随箱体 `origin_mm`。
- **顶面吊点**：`lifting_points` 仅支持 `host="P02"`，吊点局部坐标 `(x_mm, y_mm)` 相对箱体中心，位于顶板顶面 `z=H`；预埋板示意体为 `plate_mm=[长,宽,外露厚]`、向下埋入 `embed_depth_mm`，默认 `structural_framing` 类 DirectShape（编号 `LP-01`…，可用 `points[].id` 自定义）。总重=各板净体积×`density_kg_m3` + `panel_extra_mass_kg`；单点设计拉力=`反力×dynamic_factor×uneven_factor/sin(sling_angle_deg)`，`wll_kg` 缺省时从 `wll_options_kg` 选最小满足档。

## 必须避免

- 不要跳过内核校验直接改 `plan.json`；`plan.status != "OK"` 时写入脚本会拒绝。
- 不要用 `build` 覆盖已有同项目元素；用 `replace`，且先确认项目编号正确。
- 墙板 `mep_sleeves` 的 `cut_mode` 只能 `auto/rect/none`；`circle` 会报 `WALL_CIRCLE_CUT_UNSUPPORTED`，圆洞需改用空心剪切族流程（见 playbook）。
- 不要把插筋/管件/配筋/壳网表达当作原生 `Structural Rebar`：它们都是 `OST_StructuralFraming`/`OST_SpecialityEquipment` 类 DirectShape 几何（`rod_array` 也是多根圆柱实体），只供几何与对位，不能替代真实钢筋建模、闭箍/弯钩翻样与钢筋明细表。
- `reservations` 的 box/circle 都是**实体占位标记**，不会像 `openings`/`mep_sleeves` 那样真实切洞；J1–J5 等“随壳预留”需按工厂开孔/预留工艺另行实现，墙板真实圆洞仍用空心剪切族流程。
- `assets/mc_r05_settings.json` 中门窗洞、W4 圆洞、B1/B2 平面位置、D01–D24 端部贴边管等是**按 RVT 文本线索整理的方案示意值**，D25–D30、翼墙/U 形板/S3 完整几何尚未读全；不得直接把示例尺寸用于施工、下料，必须按原模型/图纸复核。
- 吊点计算只是方案级估算：`lifting_points` 的预埋板/吊环座是单个 box 示意体，**未建吊环、锚筋、焊缝、混凝土局压/冲切配筋**；反力按等刚度最小范数静力分配，不含吊索具刚度、风载、吊装工况与动力系数取值论证；`LIFTING_UNSTABLE`（负反力）、`LIFTING_WLL_INSUFFICIENT`、`LIFTING_HIGH_UTILIZATION`、`LIFTING_LAYOUT_CLAMPED`、`LIFTING_UNEVEN_LOAD` 必须由结构/吊装专业复核，不得直接用于起吊方案审批。默认 `check_clash=false`（避免与 P02 上 B1/B2/预埋件误报），需要复检时再开。
- 不要忽略 `RESERVED_DUCT_OUTSIDE_PANEL/BOX`、`DUCT_TIGHT_CLEARANCE`、`DESIGN_REVIEW_REQUIRED` 等警告；它们提示参考模型存在局部翼墙/贴边构造或余量偏紧，须人工核对。
- 修改 `eimc_revit_writer.py` 后必须重新生成两个 `.dyn`，否则资产内嵌的仍是旧代码。

## 修改或扩展本技能后

1. 运行 `python <skill>/scripts/eimc_kernel.py --config <skill>/assets/example_settings.json --out-dir <临时目录>` 与 `--config <skill>/assets/mc_r05_settings.json`，两者都应返回 `OK`（M04 应保持 6 板/34 元素/5 洞口/未启用吊点；MC-R05 示例为 6 板/71 元素/3 洞口/24 预留管/6 吊点，总重约 38930.1 kg、重心 (4.8, 78.2) mm、选型 WLL 15000 kg、利用率 81.1%）。
2. 运行 `python <skill>/scripts/selftest.py`，全部 31 项测试应通过；它只用模拟 RevitAPI，不能替代实机验收。
3. 用 `scripts/make_dyn.py` 重新生成 `assets/EIMC_Box_Write_2022.dyn` 与 `assets/EIMC_Box_Write_2019.dyn`。
4. 如改了字段或错误码，同步更新 `references/schema.md`、`references/mc-r05-reference.md` 与 `references/revit-dynamo-playbook.md`。