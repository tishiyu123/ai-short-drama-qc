# ai-short-drama-qc

**Checklist-as-code QC for AI-generated short drama / animated comic (漫剧) episodes.**

When an episode is assembled from a storyboard, image prompts, video prompts and
dozens of generated assets, the expensive mistakes are boring ones: a shot that
exists in the storyboard but not in the video prompts, durations that don't add
up to the declared total, a still that came back in the wrong aspect ratio, a
registered output file that was never actually saved. This tool checks those
mechanically — before a human spends time on creative review.

It was built for, and is used in, a real AI short-drama production pipeline
(1920×1080, 30 fps delivery), and is released here as a standalone tool.

## What it checks

1. **Duration arithmetic** — with `ffprobe`, each per-shot video's measured
   duration vs. the storyboard's planned duration; the declared episode total
   vs. the sum of per-shot durations.
2. **Shot-number reconciliation** — the shot sets of the storyboard, the image
   prompt doc and the video prompt doc must match; missing numbers, duplicates
   and orphan sub-shots are flagged. Reference-image names used in prompts must
   be defined in the reference table.
3. **Pixel dimensions** — shot stills are parsed from their file headers
   (PNG / JPEG / WebP, stdlib only, no PIL). Non-16:9 shot stills are blocking;
   width below the floor is major.
4. **File existence** — every output filename registered in the prompt docs and
   every local path referenced from the documents must exist in the episode
   folder.

Findings are graded **blocking / major / minor**. Exit code is `1` while any
blocking item exists, `0` when clear, `2` on tool/usage errors — it never
pretends to pass when a check could not run (e.g. videos present but `ffprobe`
missing).

## Usage

```bash
python3 qc_check.py <episode_dir> [--tol 0.5] [--mode manju|shortdrama] [--min-width 1280]
```

- Pure Python 3 standard library. `ffprobe` (from ffmpeg) is only needed when
  the episode folder contains video files.
- `--mode manju` (default): animated-comic assets, min width 1280 px.
- `--mode shortdrama`: 16:9 live-action-style short drama; character-sheet /
  turnaround images are exempt from the aspect-ratio rule, min width 1024 px.

## Demo

`examples/ep01-demo/` is a minimal, self-consistent episode (storyboard, image
prompts, video prompts). The three 1920×1080 demo frames are not stored as
binaries in the repo — generate them first (stdlib only), then run the check:

```console
$ python3 examples/generate_demo_frames.py
$ python3 qc_check.py examples/ep01-demo
机检报告: examples/ep01-demo
模式: 漫剧（16:9, 镜头图宽度下限 1280px） 时长容差 ±0.5s
—— 阻断（0）—— （无）
—— 重大（0）—— （无）
—— 次要（0）—— （无）
结论: 通过 —— 阻断 0, 重大 0, 次要 0
```

Delete one shot from the video prompt doc and it fails, as it should:

```console
[阻断][编号对账] 03_视频提示词.md（视频提示词）缺镜号: 镜03（要求: 与其余文档一致, 共 3 镜）
结论: 不通过 —— 阻断 1, 重大 0, 次要 0   (exit code 1)
```

## Document conventions

The parsers expect the conventions used by the pipeline (see the demo):

- Storyboard: a Markdown file with 分镜 in its name; an overview table plus
  per-shot headings like `## 镜 01 ｜ 5s ｜ 近景 ｜ …`, and header lines such as
  `总时长：15 秒` / `镜数：3`.
- Image prompts: file name contains 出图提示词 or 图片提示词; per-shot sections
  `## 镜01 …` with `- 文件：` and `- 参考图：` lines, plus a reference-image
  address table at the top.
- Video prompts: file name contains 视频提示词; per-shot headings may carry a
  duration (`｜ 5s ｜`).
- Per-shot videos are matched by file names containing `镜NN` or `_SNN_`.

---

## 中文说明

AI 漫剧 / 短剧一集要靠分镜表、出图提示词、视频提示词和几十个生成素材拼起来，
最烧钱的错误往往最无聊：分镜里有、视频提示词里漏掉的镜号；各镜时长加起来对不上
声明总时长；出图回来一张比例不对的图；提示词表里登记的成品文件根本没存下来。
这个脚本把质检清单里能机判的项全部自动化，在人工看创意之前先把这类错误拦住。

它来自一套真实在用的 AI 漫剧制作管线（1920×1080 / 30fps 交付），现整理为独立工具开源。
检查四类：时长算术、编号对账、像素尺寸、文件存在性；问题按阻断 / 重大 / 次要定级，
有阻断项退出码为 1，工具缺失等无法验的情况退出码 2、绝不假装通过。

```bash
python3 qc_check.py <集目录>   # 示例: python3 qc_check.py examples/ep01-demo
```

纯 Python 3 标准库；集目录里有视频时才需要 ffprobe。

## License

MIT
