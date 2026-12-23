# EI-MC 模块化箱体 Revit + Dynamo 自动化技能

`eimc-revit-dynamo` 是一个面向 **EI-MC 模块化箱体**（六片预制混凝土板：底板 P01、顶板 P02、前/后长墙 P03/P04、左/右短墙 P05/P06）的 Agent Skill。它采用「**配置 → 离线规划校验 → Dynamo 写入**」三段式流程，把 `settings.json` 转成可检查的 `plan.json`、`bom.csv`、`report.md`，再绑定为可在 Revit 中运行的 `.dyn` 图。

> 适用场景：EI-MC 箱体方案生成、拼装/爆炸展示、墙板与预留件几何对位、批量生成 Dynamo 写入图、MC-R05 类 `30+180+30` 模壳/后浇芯墙板。
>
> **工程边界**：本技能只生成几何与对位关系；`lifting_points` 仅做方案级重量、重心、反力与 WLL 估算，不校核节点承载力、锚固长度、焊缝、吊点锚固/吊耳、吊装专项方案、防火或规范符合性；不能替代结构设计、钢筋翻样与施工图。正式下料、起吊或施工前必须由设计人复核。

## 功能

- **六片板建模**：底板、顶板、前后长墙、左右短墙；可选拼装（零偏移）或爆炸偏移展示。
- **模壳 / 后浇芯分层墙**：`box_mm.wall_layers_mm` 支持 `[30, 180, 30]` 等分层，自动拆分模壳与后浇芯体积；Revit 写入端生成多层组合墙类型。
- **竖向接头与水平接头**：波纹管/套筒/插筋/端板、U 型钢/PBL 穿孔板/拉杆等。
- **洞口与预留**：门窗洞口、MEP 套管与切洞、预留波纹管阵列（D01–D30 类）、J1–J5 类预留块与圆洞标记、B1/B2 类附属梁板、直钢筋组、模壳网片 M1–M4、自定义预埋件。
- **顶面 6 吊点与重量联动**：按各板净体积 × 密度 + `panel_extra_mass_kg` 计算总重与重心，在顶板 P02 自动布置 6 个吊点（可手动点位），求各点静力反力并选 WLL；改墙板/洞口/附加质量后重跑即自动重新分配。
- **离线校核**：硬碰撞筛查、洞口越界、预留管余量、模壳网分层校验，输出报告与 BOM。
- **可交付 Dynamo 图**：内嵌 Revit 写入脚本，支持 `preview / build / replace / hide / isolate / reset` 动作，按 `project_id` 隔离重建范围。

## 仓库结构

```text
eimc-revit-dynamo/
├── SKILL.md                         # Agent Skill 定义（YAML frontmatter + 工作流）
├── README.md
├── LICENSE
├── CHANGELOG.md
├── assets/
│   ├── example_settings.json        # M04 通用示例
│   ├── mc_r05_settings.json         # MC-R05 风格示例（示意值已标注）
│   ├── eimc_revit_writer.py         # Revit 写入源码，内嵌进 .dyn
│   ├── EIMC_Box_Write_2022.dyn      # Revit 2022 / Dynamo 2.10 图
│   └── EIMC_Box_Write_2019.dyn      # Revit 2019 / Dynamo 1.3.3 图
├── scripts/
│   ├── eimc_kernel.py               # 离线规划/校验 CLI
│   ├── make_dyn.py                  # 生成绑定 plan.json 的 Dynamo 图
│   ├── selftest.py                  # 31 项离线自测
│   └── templates/                   # Dynamo 图模板
├── references/
│   ├── schema.md                    # 完整配置字段与错误码
│   ├── eimc-domain.md               # EI-MC 业务背景与构造
│   ├── mc-r05-reference.md          # MC-R05 提取结果与缺口
│   └── revit-dynamo-playbook.md     # Revit/Dynamo 端到端操作与排错
├── examples/
│   ├── mc-r05-report.md             # MC-R05 示例规划报告
│   └── mc-r05-bom.csv               # MC-R05 示例 BOM
└── .github/workflows/ci.yml         # 离线自测与示例校验
```

## 安装

### DeepSeek Harness

用户级安装（所有项目可用）：

```powershell
$src = "<解压或克隆后的>\eimc-revit-dynamo"
New-Item -ItemType Directory -Force "$env:USERPROFILE\.dsh\skills" | Out-Null
Copy-Item -Recurse -Force $src "$env:USERPROFILE\.dsh\skills\eimc-revit-dynamo"
```

或项目级安装到 `<项目根>\.dsh\skills\eimc-revit-dynamo`（同名时项目级优先）。安装后在会话中使用 `/eimc-revit-dynamo`，或直接描述 EI-MC / MC-R05 相关任务。

### WorkBuddy

- **本地使用**：WorkBuddy → 左侧「专家·技能·连接器」→「技能」→「添加技能」→「上传技能」，选择本仓库文件夹或打包后的 ZIP（必须包含 `SKILL.md` 与 YAML 名称/描述）。
- **发布到 WorkBuddy 技能市场**：需要登录 [WorkBuddy 开放平台](https://open.workbuddy.cn/)，完成实名/主体认证后，在技能管理中上传 ZIP，并补齐平台要求的 `display_name`、`display_name_en`、`description_zh`、`description_en`、`version`、`author` 等字段。仓库根目录的 `SKILL.md` 保持通用 Agent Skills 格式；发布用扩展 frontmatter 版本需按开放平台要求生成。

### 其他 Agent 工具

符合 Agent Skills 规范的工具（Claude Code 等）可放到 `~/.agents/skills/eimc-revit-dynamo` 或项目 `.agents/skills/eimc-revit-dynamo`。只需保留目录结构，不要多套一层文件夹。

依赖：Python 3.8+（内核与脚本仅使用标准库；`quick_validate.py` 额外需要 PyYAML，仓库本身不依赖）。

## 快速开始

### 1. 准备配置

```powershell
$skill = "<技能目录>"
$work = "C:\work\MC-R05"

New-Item -ItemType Directory -Force "$work\out" | Out-Null
Copy-Item "$skill\assets\mc_r05_settings.json" "$work\settings.json"
```

按项目修改 `settings.json` 里的 `project_id`、`box_mm`（含 `wall_layers_mm`）、`origin_mm`、`openings`、`vertical_joints`、`horizontal_joints`、`mep_sleeves`、`embedded_parts`、`reserved_ducts`、`reservations`、`extra_parts`、`rebar_groups`、`shell_meshes`；需要顶面吊点时再设 `lifting_points`。字段说明见 [`references/schema.md`](references/schema.md)，MC-R05 对照见 [`references/mc-r05-reference.md`](references/mc-r05-reference.md)。

### 顶面 6 吊点怎么调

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
  "panel_extra_mass_kg": {},
  "note": "按各板净重自动求重心并选 WLL"
}
```

- 改任意墙板厚度/分层、门窗/MEP 洞口或 `panel_extra_mass_kg`（如 `{"P06": 5000}`）后重跑内核，总重、重心、6 个吊点位置、反力与 WLL 会自动重算；`report.md` 的「吊点方案与重量分配」给出每块板重量、重心和每点反力/利用率。
- 默认 `layout=auto` 沿长边 3 列×短边 2 排，`auto_inset_mm=null` 时按 `min(500, max(edge_margin+50, 0.15×min(L,W)))` 内缩，并把布置中心平移到重心（受 `edge_margin_mm` 夹持）。
- 受 B1/B2 或预埋件限制时可改 `layout="manual"` + 6 个 `points`（`{id,x_mm,y_mm,note}`），必要时设 `check_clash:true`；偏心导致负反力会报 `LP:LIFTING_UNSTABLE`，WLL 不足报 `LP:LIFTING_WLL_INSUFFICIENT`。

### 2. 离线规划与校验

```powershell
python "$skill\scripts\eimc_kernel.py" `
  --config "$work\settings.json" `
  --out-dir "$work\out"
```

输出 `status` 必须为 `OK`、`errors` 为 `0`，并检查 `out\report.md` 与 `out\bom.csv`。退出码：`0` 表示 OK，`1` 表示计划有错误，`2` 表示配置读取失败。

### 3. 生成 Dynamo 图

Revit 2022（Dynamo 2.10）：

```powershell
python "$skill\scripts\make_dyn.py" `
  --version 2022 `
  --plan "$work\out\plan.json" `
  --action preview `
  --out "$work\out\EIMC_MCR05_2022.dyn"
```

Revit 2019（Dynamo 1.3.3）把 `--version` 改为 `2019`。`--action` 可为 `preview|build|replace|hide|isolate|reset`，`--target` 为 `P01`–`P06` 或 `all`。

### 4. 在 Revit 中运行

1. 先打开项目工作副本并保存。
2. 在 Dynamo 中打开生成的 `.dyn`，确认运行模式为 Manual。
3. 先运行 `preview`（不改模型）；确认无误后把 `action` 改为 `build` 再运行，写入六片板及细部元素。
4. 修改配置后：重跑内核 → `action=replace` 重新运行，只重建带同一 `project_id` 标记的元素。
5. 爆炸展示：在 `assembly.panel_offsets_mm` 设置 P01–P06 的 `[dx,dy,dz]` 偏移 → 重跑内核 → `replace`；偏移归零后重跑内核并 `replace` 恢复拼装。
6. 按板显示：`action=hide|isolate`、`target=P03`；`action=reset` 恢复视图。

详细操作、Python 引擎设置与排错见 [`references/revit-dynamo-playbook.md`](references/revit-dynamo-playbook.md)。

## MC-R05 示例

`assets/mc_r05_settings.json` 按 MC-R05 参考模型整理：外包 3700×5880×3000 mm，墙板 30+180+30 mm，底板 120 mm，顶板 110 mm，24 根预留波纹管 D01–D24，J1–J5 与 W4 圆洞标记，B1/B2 示意梁，5 组 S2 直筋，M1–M4 模壳网，并在顶板 P02 启用 6 个吊点。

当前示例离线结果：

- 状态 `OK`，0 错误，11 条工程边界告警
- 6 片板、71 个细部几何元素（含 6 个吊点 `LP-01`–`LP-06`）、3 个原生洞口
- 24 根预留波纹管、6 个预留块/孔、2 个附属梁、5 组配筋、4 张模壳网
- 净混凝土 15.572 m³（模壳 2.642 m³，后浇芯 12.930 m³）
- 吊点方案：总重约 38930.1 kg，重心 (4.8, 78.2, 1484.0) mm，自动内缩 500 mm；各点反力约 6488.4 kg，单点所需 WLL 12165.7 kg，选型 15000 kg，利用率 81.1%

示例完整报告与 BOM 见 [`examples/mc-r05-report.md`](examples/mc-r05-report.md) 与 [`examples/mc-r05-bom.csv`](examples/mc-r05-bom.csv)。

> 注意：MC-R05 的门窗洞精确尺寸、W4 圆洞、B1/B2 平面位置、D25–D30 坐标、翼墙/U 形板/S3 局部板等仍为示意或未从 RVT 文本读全；`references/mc-r05-reference.md` 列有缺口清单，不能直接用于施工或下料。

## 测试

```powershell
python scripts/selftest.py
```

共 31 项离线测试：内核规划、六片板、洞口/碰撞/预留管校核、多层墙与模壳网裁筋、爆炸平移、吊点重量/重心/反力/WLL 与改重后自动重新平衡，以及模拟 RevitAPI 的写入/替换/回滚/多层墙/`rod_array`/吊点测试。测试只使用模拟 RevitAPI，**不能替代 Revit 实机验收**。

## 已知限制

- 本仓库未在真实 Revit/Dynamo 中完成全流程实机验证；重点需在实机复核多层组合墙 `CompoundStructure`、单 `DirectShape` 多实体 `rod_array` 与吊点 `LP-*` 写入表现。
- 吊点计算仅为方案级估算：每个吊点是单个 `180×180×20 mm` 预埋板/吊环座示意体（埋深 60 mm），不包含吊环、锚筋、焊缝、混凝土局压/冲切配筋与吊索具刚度；反力按等刚度最小范数静力分配，不含风载、吊装工况与动力系数取值论证，不得直接用于起吊方案审批。
- 当前 Dynamo 图模板针对 **Revit 2022 / Dynamo 2.10** 与 **Revit 2019 / Dynamo 1.3.3**；Revit 2020、2024 等版本未做模板适配。
- 插筋、管件、配筋组、模壳网、吊点均为 DirectShape 几何（`rod_array` 也是多根圆柱实体），不是原生 `Structural Rebar` 或参数化吊点族，不能替代真实钢筋建模、闭箍/弯钩翻样与钢筋明细表。
- `reservations` 的 box/circle 是实体占位标记，不会像 `openings`/`mep_sleeves` 那样真实切洞；墙板真实圆洞需走空心剪切族流程。
- 不要跳过内核直接手改 `plan.json`；`plan.status != "OK"` 时写入脚本会拒绝执行。

## 许可证

[MIT](LICENSE)