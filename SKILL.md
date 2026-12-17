---
name: short-video-deconstruction
description: 拆解本地短视频并生成结构化爆款分析报告时使用。当用户提供本地视频文件（mp4/mov 等）并要求"拆解视频""爆款拆解""拉片""拆片""提取完整口播逐字稿""分析文案结构/黄金3秒/开场钩子/中段推进/结尾""生成原视频分镜拆解表"时触发。产物为视频同目录下名为“视频名_拆解报告.md”的 Markdown 文件。This skill should be used when a user provides a local video file and asks to deconstruct a short video, extract a full transcript, analyze its hook and script structure, or produce a shot-by-shot storyboard report.
agent_created: true
---

# 本地短视频爆款拆解

## 用途与触发

把一个本地短视频拆解为固定九章节的 Markdown 报告：基础信息与识别说明、亮点分析、完整逐字稿、文案结构表、黄金3秒、中段推进、结尾设计、逐镜头分镜拆解表、综合亮点。

适用于用户给出视频路径并要求"拆解""拉片""分析爆款结构""提取逐字稿""做分镜表"等场景。一次只处理一个视频；不负责下载、复刻、二创、缺点评价或优化建议。

## 交付契约

唯一交付物：视频同目录下新增一个 Markdown 文件 `<原视频名>_拆解报告.md`（重名自动追加 `_2`、`_3`）。**绝不修改、移动或覆盖源视频**，不输出截图、关键帧、TXT/SRT/CSV 或独立文件夹。

**必需参考：在编写报告前完整读取 `references/report-contract.md`。** 该文件定义九个章节、十五种展现类型、角色规则、分镜表九列表头与交付边界。

## 目录约定

下文 `<SKILL_DIR>` 指本技能目录（本 `SKILL.md` 所在目录）的绝对路径。所有引擎命令统一通过启动器执行：

```bash
python "<SKILL_DIR>/scripts/run_tool.py" <command> [args...]
```

启动器已内置：ffmpeg 动态探测、ffprobe 替代实现、Windows `fcntl` 兼容、PyAV 与 faster-whisper 兼容补丁、国内模型镜像。不要直接调用 `analyze_video.py`，也不要再手工修改 site-packages。

## 工作流

按顺序执行，任一步失败即停止并给出准确原因，不生成半成品。

### 0. 环境自检（首次或换机器时）

```bash
python "<SKILL_DIR>/scripts/run_tool.py" environment
python "<SKILL_DIR>/scripts/run_tool.py" preflight "<视频绝对路径>"
```

若缺依赖或模型，运行一次自举：

```bash
python "<SKILL_DIR>/scripts/bootstrap.py"
```

自举会安装 `imageio-ffmpeg`、`faster-whisper==1.2.1` 并通过镜像缓存 `Systran/faster-whisper-small` 模型。重复运行安全。

### 1. 预处理

```bash
python "<SKILL_DIR>/scripts/run_tool.py" prepare "<视频绝对路径>"
```

输出 `manifest_path`、`draft_path`、`workspace` 和时长。`prepare` 完成语音转写与场景切分，生成报告草稿；此时不抽取全部关键帧。中间文件只在系统临时目录生成，不在视频目录落盘。

### 2. 逐批查看关键帧并做音画对齐

从索引 1 开始，每批最多 20 帧：

```bash
python "<SKILL_DIR>/scripts/run_tool.py" frames "$MANIFEST" --start-index 1 --limit 20
```

**必须查看本批返回的每一张关键帧**，把画面中可见字幕、商品名、人名与各段 `transcript` 和时间轴对齐。记录完成后立即释放本批，再按 `next_index` 继续；不得跳过任何索引，`finalize` 会检查：

```bash
python "<SKILL_DIR>/scripts/run_tool.py" release-frames "$MANIFEST" --start-index 1 --limit 20
```

先读完整的 manifest 与报告草稿，掌握带时间的内部转写片段。最终逐字稿不显示时间戳、不按识别片段逐行排列，须用正常中文标点合并为单一连续长段落；内部时间轴仅用于结构分析、分镜划分和音画对齐。

### 3. 有证据地纠正逐字稿

直接编辑临时 `draft_path`。仅纠正证据充分的错别字、同音误识别、专有名词与错误断句。保留口头语、重复和原始表达；禁止润色、删减、概括、补写或改变原意。证据不足时保留原识别结果，听不清写 `[听不清]`。

**每次改写前必须先登记原词、修正词和证据**，否则 `finalize` 拒绝未记录的改写：

```bash
python "<SKILL_DIR>/scripts/run_tool.py" record-correction "$MANIFEST" \
  --original "空油" --corrected "控油" \
  --evidence "关键帧12画面字幕写明控油，且与前后文一致"
```

已知引擎约束（务必预检，避免返工）：

- 每条 `original` 必须是**未纠正源文本中唯一出现**的子串。重复词要带上下文锚点（如"两侧熔面覆盖成这种"而非单词"熔面"）。
- 纠正存在**顺序依赖**：先登记较长的锚点，再登记被其包含的短词；同一处被前一条改掉后，后续锚点会失效。
- 累计纠正范围上限为归一化逐字稿长度的 35%。写入前用引擎的 `_apply_transcript_corrections` 与 `_normalize_transcript_text` 预检 `errors` 和预算；超限时改用更短的唯一锚点，而不是放弃重要纠正。
- 场景词优先用画面字幕作证据（车型名、材质名、动作词常出现同音误识别）。

### 4. 填写报告

按 `references/report-contract.md` 写满九章节与九列分镜表。要点：

- 第一章给出唯一的"主类型"和最多两个"辅助类型"，并写明基于原视频的判断依据；类型只能取自契约列出的十五类。
- 第二、五、六、七、九章只分析有效设计，必须引用对应时间或原话作为依据，不写缺点或优化建议。
- 分镜表从 0 秒连续覆盖到结尾；画面内容连续的相邻行可合并，纯转场并入相邻行。无法确认的画面/字幕/音乐/音效写"无法确认"，不设独立"不确定项"章节。
- 角色：单人口播不标角色；多人仅在说话人切换处内联标注。

### 5. 校验与交付

```bash
python "<SKILL_DIR>/scripts/run_tool.py" validate "$DRAFT" --duration "<秒数>"
# 返回 ok: true 且 errors 为空后再执行：
python "<SKILL_DIR>/scripts/run_tool.py" finalize "$MANIFEST"
```

`finalize` 会核验源视频哈希未变、原子写入最终 Markdown 并清理临时目录。只有 `finalize` 成功后才能声称完成。完成后核验：报告存在、源视频哈希与 `prepare` 前一致、临时工作区已删除。

## 异常处理

- 视频不存在、非视频、目录不可写或缺 ffmpeg：停止并给出准确修复信息。
- 无音轨或无口播：保留固定结构，第三章写"本视频无可识别口播。"，继续画面拆解。
- 分析中断：运行 `cleanup "$WORKSPACE"`，不要保留音频、清单或关键帧。
- 用户同时要求复刻、优化、多个视频或下载：只执行本技能的单视频原片拆解范围，明确说明未执行其余部分。

## 红旗（出现即修正后重新校验）

- 输出 TXT/SRT/CSV、截图、关键帧或独立文件夹
- 未经音频、画面可见文字或上下文支持就改写逐字稿
- 润色、删减、压缩、概括或补写完整逐字稿
- 最终逐字稿显示时间戳、按识别片段逐行排列，或给单人口播加角色标签
- 用"疑似台词"代替 `[听不清]`
- 增加缺点、优化、复刻或二创章节
- 未看完所有关键帧就完成报告，或未通过 `finalize` 就声称完成

## 捆绑资源

- `scripts/analyze_video.py`：核心引擎（prepare / frames / release-frames / record-correction / validate / finalize / cleanup）。
- `scripts/run_tool.py`：跨平台启动器，所有命令的唯一入口。
- `scripts/bootstrap.py`：依赖安装与模型缓存。
- `scripts/ffprobe_shim.py`：基于 PyAV 的 ffprobe 替代，无需系统 ffprobe。
- `scripts/_compat/sitecustomize.py`：Windows fcntl stub 与 PyAV 兼容补丁。
- `references/report-contract.md`：报告契约，编写报告前必读。

引擎源自 GitHub 项目 `yuyi22651-oss/short-video-deconstruction-skill`，本技能在其基础上封装了跨平台启动与环境适配。
