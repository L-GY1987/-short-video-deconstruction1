# short-video-deconstruction

WorkBuddy 用户级技能：把本地短视频拆解为九章节 Markdown 报告。

报告章节：基础信息与识别说明 / 亮点分析 / 完整逐字稿 / 文案结构表 /
黄金3秒与开场钩子 / 中段推进方式 / 结尾设计 / 逐镜头分镜表 / 综合亮点。

## 安装

将本仓库内容放到 `~/.workbuddy/skills/short-video-deconstruction/`，
或把发布包导入技能系统。

## 首次使用

```bash
python scripts/bootstrap.py          # 安装依赖并下载语音识别模型（换机器时跑一次）
python scripts/run_tool.py environment
python scripts/run_tool.py preflight "视频路径"
python scripts/run_tool.py prepare "视频路径"
```

`prepare` 之后按 SKILL.md 的工作流逐批查看关键帧、有证据纠错、validate、finalize。

## 文件说明

| 文件 | 作用 |
| --- | --- |
| `SKILL.md` | 触发场景、交付契约、完整工作流 |
| `scripts/analyze_video.py` | 核心引擎（prepare / frames / 纠错 / validate / finalize） |
| `scripts/run_tool.py` | 跨平台启动器，所有命令统一入口 |
| `scripts/bootstrap.py` | 依赖安装 + 模型缓存 |
| `scripts/ffprobe_shim.py` | 基于 PyAV 的 ffprobe 替代 |
| `scripts/_compat/sitecustomize.py` | Windows fcntl stub + PyAV 兼容补丁 |
| `references/report-contract.md` | 九章节 / 十五种展现类型 / 九列分镜表契约 |
