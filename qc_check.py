#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
漫剧机检脚本 qc_check.py —— 把质检清单里能机判的项自动化。

用法:
    python3 qc_check.py <集目录> [--tol 0.5] [--mode manju|shortdrama] [--min-width 1280]

检查内容（与 references/qc_checklist.md 的定级口径对齐）:
    1. 时长算术: ffprobe 实测每个可按镜号对账的视频时长 vs 分镜表计划时长;
       分镜表声明总时长 vs 各镜计划时长之和。
    2. 编号对账: 分镜表 / 出图(图片)提示词 / 视频提示词三份文档的镜号集合互相对账,
       查缺号、重号、子镜(插入镜)归属; 提示词里引用的参考图名必须在参考图表里有定义。
    3. 像素尺寸: 集目录内镜头图的实际像素, 比例须 16:9 (项目口径: 不是 16:9 直接判废=阻断),
       宽度低于下限报重大。合照/插入类道具图比例不符只报次要。
    4. 文件存在性: 文档里以 `路径` 或链接形式引用的本地文件逐个验在不在;
       提示词表登记的成品文件名在集目录里找不到报重大, 同主名不同扩展名时给出提示。

退出码: 0 = 无阻断项; 1 = 有阻断项; 2 = 工具缺失/用法错误 (明确报错, 绝不假装通过)。
依赖: Python 3 标准库; 视频时长需要 ffprobe (缺失且目录里有视频时退出码 2)。
图片尺寸用标准库解析 PNG/JPEG/WebP 文件头, 不依赖 PIL。

格式假设 (按本工具配套的文档模板写, 示例见 examples/ep01-demo):
    分镜表: 文件名含「分镜」的 .md; 总览表行 | 01 | 景别 | 一句话 | 5s | 状态 |;
            逐镜节标题 ## 镜 01 ｜ 5s ｜ 景别 ｜ …; 表头可写「总时长：66 秒」「镜数：14」
            和「全部按 5 秒档出视频」这类生成档位声明。
    出图提示词: 文件名含「出图提示词」或「图片提示词」的 .md; 节标题 ## 镜01　…;
            每节有「- 文件：`文件名`」和「- 参考图：名、名」; 文首有参考图地址表 | 名 | 地址 |。
    视频提示词: 文件名含「视频提示词」的 .md; 节标题同上, 标题行可带时长 (如 ｜ 5s ｜)。
    视频按镜号对账仅认文件名含「镜NN」或「_SNN_」式命名的文件 (项目命名规范: 集_镜_子镜_版本);
    insert_s1、render 这类整段渲染文件名无法按镜对账, 只列实测时长供人工核对。
"""

import argparse
import re
import struct
import subprocess
import sys
from pathlib import Path

BLOCK, MAJOR, MINOR = "阻断", "重大", "次要"
LEVELS = [BLOCK, MAJOR, MINOR]
IMG_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
VID_EXTS = {".mp4", ".mov", ".mkv", ".webm"}
DOC_SKIP_HINTS = ("废版",)          # 废版目录里的图不验 (是已判废的备选)
RATIO_169 = 16 / 9
RATIO_TOL = 0.03                    # 比例容差: |w/h - 16/9| 超过即不算 16:9


class Report:
    def __init__(self):
        self.issues = []            # (level, category, message)
        self.notes = []             # 说明/未验/跳过

    def add(self, level, cat, msg):
        self.issues.append((level, cat, msg))

    def note(self, msg):
        self.notes.append(msg)

    def count(self, level):
        return sum(1 for lv, _, _ in self.issues if lv == level)


# ---------------------------------------------------------------- 图片尺寸 (标准库)
def image_size(path):
    """返回 (宽, 高); 读不出返回 None。支持 PNG / JPEG / WebP 文件头。"""
    try:
        with open(path, "rb") as f:
            head = f.read(64 * 1024)
    except OSError:
        return None
    if head[:8] == b"\x89PNG\r\n\x1a\n" and len(head) >= 24:
        w, h = struct.unpack(">II", head[16:24])
        return w, h
    if head[:2] == b"\xff\xd8":  # JPEG: 扫描 SOF 段
        i = 2
        while i + 9 < len(head):
            if head[i] != 0xFF:
                i += 1
                continue
            marker = head[i + 1]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                          0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                h, w = struct.unpack(">HH", head[i + 5:i + 9])
                return w, h
            if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            seglen = struct.unpack(">H", head[i + 2:i + 4])[0]
            i += 2 + seglen
        return None
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        chunk = head[12:16]
        if chunk == b"VP8X" and len(head) >= 30:
            w = int.from_bytes(head[24:27], "little") + 1
            h = int.from_bytes(head[27:30], "little") + 1
            return w, h
        if chunk == b"VP8L" and len(head) >= 25:
            b = head[21:25]
            w = (b[0] | ((b[1] & 0x3F) << 8)) + 1
            h = (((b[1] >> 6) | (b[2] << 2) | ((b[3] & 0x0F) << 10))) + 1
            return w, h
        if chunk == b"VP8 " and len(head) >= 30:
            w = struct.unpack("<H", head[26:28])[0] & 0x3FFF
            h = struct.unpack("<H", head[28:30])[0] & 0x3FFF
            return w, h
    return None


# ---------------------------------------------------------------- 文档发现与解析
def find_doc(ep_dir, keywords):
    """在集目录 (递归) 里找文件名含任一关键词的 .md, 取排序第一份; 其余的记为说明。"""
    hits = []
    for p in sorted(ep_dir.rglob("*.md")):
        if any(k in p.name for k in keywords):
            hits.append(p)
    return hits


def shot_key(num, suffix):
    return (int(num), suffix or "")


def fmt_key(key):
    num, suffix = key
    return f"镜{num:02d}{suffix}"


def parse_storyboard(text):
    """解析分镜表: 返回 (计划时长{key:秒}, 声明总时长, 声明镜数, 生成档位秒, 重号列表)。"""
    planned = {}
    dup = []
    # 逐镜节标题: ## 镜 01 ｜ 5s ｜ …
    for m in re.finditer(r"^##\s*镜\s*0*(\d+)([^\s｜|]*)?\s*[｜|]\s*(\d+(?:\.\d+)?)\s*s",
                         text, re.M):
        key = shot_key(m.group(1), m.group(2))
        if key in planned:
            dup.append(key)
        planned[key] = float(m.group(3))
    # 总览表行: | 01 | 景别 | 一句话 | 5s | 状态 | (节标题没覆盖到的补进来)
    for line in text.splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 4 or not re.fullmatch(r"0*\d+", cells[0] or " "):
            continue
        dur = None
        for c in cells[1:]:
            dm = re.fullmatch(r"(\d+(?:\.\d+)?)\s*s", c)
            if dm:
                dur = float(dm.group(1))
                break
        if dur is None:
            continue
        key = shot_key(cells[0], "")
        if key in planned and abs(planned[key] - dur) > 0.01:
            dup.append(key)  # 总览与逐镜时长打架, 在对账阶段按不一致报
            planned[("__conflict__", key)] = dur
        else:
            planned.setdefault(key, dur)
    declared_total = None
    m = re.search(r"总时长[:：]\s*(\d+(?:\.\d+)?)\s*秒", text)
    if m:
        declared_total = float(m.group(1))
    declared_count = None
    m = re.search(r"镜数[:：]\s*(\d+)", text)
    if m:
        declared_count = int(m.group(1))
    tier = None
    m = re.search(r"按\s*(\d+(?:\.\d+)?)\s*秒档", text)
    if m:
        tier = float(m.group(1))
    return planned, declared_total, declared_count, tier, dup


def split_sections(text):
    """按 ## 镜NN 节标题切分, 返回 [(key, 节正文)]。"""
    secs = []
    matches = list(re.finditer(r"^##\s*镜\s*0*(\d+)([^\s　/]*)?[\s　]", text, re.M))
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        secs.append((shot_key(m.group(1), m.group(2)), text[m.start():end]))
    return secs


def parse_prompt_doc(text):
    """解析提示词表: 返回 (镜号列表, {key: 登记文件名}, {key: [参考图名]}, {参考图名: 地址})。"""
    keys = [k for k, _ in split_sections(text)]
    files = {}
    refs_used = {}
    for key, body in split_sections(text):
        fm = re.search(r"-\s*文件[:：]\s*`?([^`\n]+)`?", body)
        if fm:
            files[key] = fm.group(1).strip()
        rm = re.search(r"-\s*参考图[:：]\s*(.+)", body)
        if rm:
            names = [n.strip() for n in re.split(r"[、，,]", rm.group(1)) if n.strip()]
            refs_used[key] = names
    ref_table = {}
    for line in text.splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 2 and cells[0] and cells[1] and "---" not in cells[0]:
            if cells[1].startswith(("http://", "https://", "/", "~")) or \
               Path(cells[1]).suffix.lower() in IMG_EXTS:
                ref_table[cells[0]] = cells[1]
    return keys, files, refs_used, ref_table


def parse_video_prompt_doc(text):
    """视频提示词: 节标题行可带时长 ｜ 5s ｜。返回 (镜号列表, {key: 时长})。"""
    keys = []
    durs = {}
    for m in re.finditer(r"^##\s*镜\s*0*(\d+)([^\s｜|]*)?\s*[｜|]\s*(\d+(?:\.\d+)?)\s*s",
                         text, re.M):
        key = shot_key(m.group(1), m.group(2))
        keys.append(key)
        durs[key] = float(m.group(3))
    if not keys:
        keys = [k for k, _ in split_sections(text)]
    return keys, durs


def extract_local_refs(text):
    """提取文档里 `反引号路径` 和 markdown 链接中的本地文件引用 (跳过 http)。"""
    refs = set()
    for m in re.finditer(r"`([^`\n]+)`", text):
        refs.add(m.group(1).strip())
    for m in re.finditer(r"\]\(([^)\s]+)\)", text):
        refs.add(m.group(1).strip())
    out = []
    for r in refs:
        if r.startswith(("http://", "https://", "#", "mailto:")):
            continue
        suffix = Path(r).suffix.lower()
        if "/" in r or suffix in IMG_EXTS | VID_EXTS | {".md", ".json"}:
            if " " not in r and "　" not in r:
                out.append(r)
    return sorted(out)


def video_shot_number(filename):
    """从视频文件名解析镜号; 只认 镜NN 或 _SNN_ 式命名, 其余返回 None (整段渲染不对镜)。"""
    stem = Path(filename).stem
    m = re.search(r"镜\s*0*(\d+)", stem)
    if m:
        return int(m.group(1))
    m = re.search(r"(?:^|_)S0*(\d+)(?:_|$)", stem)
    if m:
        return int(m.group(1))
    return None


def ffprobe_duration(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, timeout=60)
    if out.returncode != 0:
        return None
    try:
        return float(out.stdout.strip())
    except ValueError:
        return None


# ---------------------------------------------------------------- 各类检查
def check_numbering(rep, sb_keys, img_keys, vid_keys, sb_name, img_name, vid_name):
    """三份文档镜号集合对账 (只对主镜, 子镜单独核归属)。"""
    def main_set(keys):
        return {n for n, s in keys if s == ""}

    def sub_list(keys):
        return [(n, s) for n, s in keys if s != ""]

    docs = []
    if sb_keys is not None:
        docs.append(("分镜表", sb_name, main_set(sb_keys)))
    if img_keys is not None:
        docs.append(("出图提示词", img_name, main_set(img_keys)))
    if vid_keys is not None:
        docs.append(("视频提示词", vid_name, main_set(vid_keys)))
    if len(docs) < 2:
        rep.note("可对账的文档不足两份, 编号对账跳过。")
        return
    union = set().union(*(d[2] for d in docs))
    for label, fname, s in docs:
        missing = sorted(union - s)
        if missing:
            rep.add(BLOCK, "编号对账",
                    f"{fname}（{label}）缺镜号: "
                    + "、".join(f"镜{n:02d}" for n in missing)
                    + f"（要求: 与其余文档一致, 共 {len(union)} 镜）")
    # 缺号: 以分镜表 (或并集) 的最大镜号为准, 1..max 应连续
    base = docs[0][2] if docs else union
    if base:
        gaps = [n for n in range(1, max(base) + 1) if n not in base]
        if gaps:
            rep.add(MAJOR, "编号对账",
                    f"{docs[0][1]} 镜号不连续, 缺号: "
                    + "、".join(f"镜{n:02d}" for n in gaps))
    # 子镜归属: 子镜的主镜必须存在
    for label, fname, keys in (("出图提示词", img_name, img_keys),
                               ("视频提示词", vid_name, vid_keys)):
        if not keys:
            continue
        for n, s in sub_list(keys):
            if n not in union:
                rep.add(MAJOR, "编号对账",
                        f"{fname} 的子镜 镜{n:02d}{s} 找不到主镜 镜{n:02d}")


def check_storyboard_internal(rep, planned, declared_total, declared_count, tier, dup, sb_name):
    conflicts = [k for k in list(planned) if isinstance(k, tuple) and k and k[0] == "__conflict__"]
    for _, key in conflicts:
        rep.add(MAJOR, "时长算术",
                f"{sb_name}: {fmt_key(key)} 总览表时长与逐镜标题时长不一致 "
                f"（逐镜 {planned[key]}s vs 总览 {planned[('__conflict__', key)]}s）")
        del planned[("__conflict__", key)]
    for key in dup:
        rep.add(BLOCK, "编号对账", f"{sb_name}: {fmt_key(key)} 出现重号（重复定义）")
    main_planned = {k: v for k, v in planned.items() if k[1] == ""}
    if declared_count is not None and len(main_planned) != declared_count:
        rep.add(MAJOR, "编号对账",
                f"{sb_name}: 声明镜数 {declared_count}, 实测解析出主镜 {len(main_planned)} 个")
    if declared_total is not None and main_planned:
        s = sum(main_planned.values())
        if abs(s - declared_total) > 0.51:
            rep.add(MAJOR, "时长算术",
                    f"{sb_name}: 各镜计划时长之和 {s:.1f}s ≠ 声明总时长 {declared_total:.1f}s")
        else:
            rep.note(f"总时长对账通过: 各镜之和 {s:.1f}s = 声明总时长 {declared_total:.1f}s。")
    if tier is not None:
        rep.note(f"分镜表声明生成档位 {tier:.0f}s: 原始视频按档位验, 短于计划时长的才判问题。")
    return main_planned


def check_durations(rep, ep_dir, main_planned, tier, tol):
    videos = [p for p in sorted(ep_dir.rglob("*"))
              if p.is_file() and p.suffix.lower() in VID_EXTS
              and not any(h in part for part in p.parts for h in DOC_SKIP_HINTS)]
    if not videos:
        rep.note("集目录内没有视频文件, 时长实测跳过。")
        return
    import shutil
    if shutil.which("ffprobe") is None:
        print("错误: 目录里有视频文件但找不到 ffprobe, 无法实测时长。"
              "请先安装 ffmpeg/ffprobe 再跑机检, 本脚本不会假装通过。", file=sys.stderr)
        sys.exit(2)
    mapped = 0
    for v in videos:
        dur = ffprobe_duration(v)
        if dur is None:
            rep.add(MAJOR, "时长算术", f"{v.name}: ffprobe 读不出时长, 文件可能损坏")
            continue
        num = video_shot_number(v.name)
        if num is None:
            rep.note(f"视频 {v.name} 实测 {dur:.2f}s: 文件名无法按镜号对账"
                     "（整段渲染/合成文件）, 请人工核对它覆盖的镜头时长。")
            continue
        mapped += 1
        key = (num, "")
        if key not in main_planned:
            rep.add(MAJOR, "时长算术",
                    f"{v.name}: 对应 {fmt_key(key)} 在分镜表里没有计划时长, 无法对账")
            continue
        plan = main_planned[key]
        expected_raw = tier if tier is not None else plan
        if dur < plan - tol:
            rep.add(MAJOR, "时长算术",
                    f"{v.name}（{fmt_key(key)}）: 实测 {dur:.2f}s < 计划 {plan:.1f}s − 容差 {tol}s, "
                    "短于计划, 剪辑无法拉长")
        elif dur > expected_raw + tol:
            rep.add(MAJOR, "时长算术",
                    f"{v.name}（{fmt_key(key)}）: 实测 {dur:.2f}s > 预期原始段长 {expected_raw:.1f}s "
                    f"+ 容差 {tol}s")
    if mapped == 0:
        rep.note("没有可按镜号对账的视频, 逐镜时长对账未执行（见上方未对账视频清单）。")


def check_images(rep, ep_dir, mode, min_width):
    imgs = [p for p in sorted(ep_dir.rglob("*"))
            if p.is_file() and p.suffix.lower() in IMG_EXTS
            and not any(h in part for part in p.parts for h in DOC_SKIP_HINTS)]
    checked = 0
    for p in imgs:
        m = re.search(r"镜\s*0*(\d+)", p.stem)
        if not m:
            continue  # 非镜头图 (参考图/拼图等) 不在像素机检范围
        size = image_size(p)
        if size is None:
            rep.add(MINOR, "像素尺寸", f"{p.name}: 读不出像素尺寸（格式不支持或文件损坏）, 请人工验")
            continue
        checked += 1
        w, h = size
        ratio = w / h if h else 0
        is_prop = any(k in p.name for k in ("合照", "插入"))  # 道具照片不按成片画幅判
        sheet = mode == "shortdrama" and any(
            k in p.name for k in ("定妆", "定版", "三视图", "四宫格", "sheet"))
        if not is_prop and not sheet and abs(ratio - RATIO_169) > RATIO_TOL:
            level = BLOCK
            rep.add(level, "像素尺寸",
                    f"{p.name}: 实测 {w}×{h}（比例 {ratio:.2f}）≠ 要求 16:9"
                    "（项目口径: 出图只出 16:9, 不是 16:9 直接判废）")
        elif is_prop and abs(ratio - RATIO_169) > RATIO_TOL:
            rep.add(MINOR, "像素尺寸",
                    f"{p.name}: 道具图实测 {w}×{h}（比例 {ratio:.2f}）, 非 16:9 属道具照片, "
                    "确认是刻意构图即可")
        if w < min_width:
            rep.add(MAJOR, "像素尺寸",
                    f"{p.name}: 实测宽 {w}px < 要求下限 {min_width}px")
    if checked == 0:
        rep.note("集目录内没有可验的镜头图, 像素尺寸检查跳过。")
    else:
        rep.note(f"像素尺寸: 共验镜头图 {checked} 张。")


def check_files(rep, ep_dir, doc_texts, prompt_files):
    # 1) 提示词表登记的成品文件名
    all_names = {}
    for p in ep_dir.rglob("*"):
        if p.is_file():
            all_names.setdefault(p.name, p)
    for key, fname in sorted(prompt_files.items()):
        if fname in all_names:
            continue
        stem = Path(fname).stem
        same_stem = [n for n in all_names if Path(n).stem == stem]
        if same_stem:
            rep.add(MAJOR, "文件存在性",
                    f"提示词表登记 {fname}（{fmt_key(key)}）: 集目录里只有同主名文件 "
                    + "、".join(same_stem) + ", 扩展名/版本对不上, 请改文档或补文件")
        else:
            rep.add(MAJOR, "文件存在性",
                    f"提示词表登记 {fname}（{fmt_key(key)}）: 集目录里找不到这个文件")
    # 2) 文档里引用的本地路径 (提示词表登记的成品名已在第 1 步报过, 这里跳过防重复)
    registered = set(prompt_files.values())
    seen = set()
    for doc_path, text in doc_texts:
        for ref in extract_local_refs(text):
            if ref in seen or ref in registered:
                continue
            seen.add(ref)
            cand = Path(ref).expanduser()
            if not cand.is_absolute():
                cand = doc_path.parent / ref
                if not cand.exists():
                    cand = ep_dir / ref
            if not cand.exists() and Path(ref).name not in all_names:
                rep.add(MAJOR, "文件存在性",
                        f"{doc_path.name} 引用了不存在的本地文件: {ref}")


def check_ref_names(rep, refs_used, ref_table, img_name):
    if not refs_used:
        return
    if not ref_table:
        rep.note(f"{img_name}: 没有解析到参考图地址表, 参考图名对账跳过。")
        return
    for key, names in sorted(refs_used.items()):
        for n in names:
            if n not in ref_table:
                rep.add(MAJOR, "编号对账",
                        f"{img_name}: {fmt_key(key)} 引用了未定义的参考图「{n}」"
                        "（参考图地址表里没有这个名字）")
    remote = sum(1 for v in ref_table.values() if v.startswith(("http://", "https://")))
    if remote:
        rep.note(f"参考图地址表有 {remote} 条远程 URL, 本脚本不验远程文件是否存在。")


# ---------------------------------------------------------------- 主流程
def main():
    ap = argparse.ArgumentParser(description="漫剧机检: 时长算术 / 编号对账 / 像素尺寸 / 文件存在性")
    ap.add_argument("ep_dir", help="集目录, 如 examples/ep01-demo")
    ap.add_argument("--tol", type=float, default=0.5, help="时长容差秒数 (默认 0.5)")
    ap.add_argument("--mode", choices=["manju", "shortdrama"], default="manju",
                    help="manju=漫剧素材; shortdrama=16:9 横屏短剧 (定妆/定版拼图豁免比例)")
    ap.add_argument("--min-width", type=int, default=None,
                    help="镜头图宽度下限 px (默认: manju 1280, shortdrama 1024)")
    args = ap.parse_args()

    ep_dir = Path(args.ep_dir).expanduser()
    if not ep_dir.is_dir():
        print(f"错误: 集目录不存在: {ep_dir}", file=sys.stderr)
        return 2
    min_width = args.min_width if args.min_width is not None else \
        (1280 if args.mode == "manju" else 1024)

    rep = Report()
    doc_texts = []

    sb_docs = find_doc(ep_dir, ["分镜"])
    img_docs = find_doc(ep_dir, ["出图提示词", "图片提示词"])
    vid_docs = find_doc(ep_dir, ["视频提示词"])
    for label, docs in (("分镜表", sb_docs), ("出图提示词", img_docs), ("视频提示词", vid_docs)):
        if not docs:
            rep.note(f"未找到{label}文档, 相关检查跳过。")
        elif len(docs) > 1:
            rep.note(f"{label}候选文档多于一份, 只用 {docs[0].name}, 其余 "
                     + "、".join(d.name for d in docs[1:]) + " 未纳入机检。")

    planned, main_planned = {}, {}
    sb_keys = img_keys = vid_keys = None
    tier = None
    prompt_files = {}
    if sb_docs:
        text = sb_docs[0].read_text(encoding="utf-8", errors="replace")
        doc_texts.append((sb_docs[0], text))
        planned, d_total, d_count, tier, dup = parse_storyboard(text)
        main_planned = check_storyboard_internal(rep, planned, d_total, d_count, tier, dup,
                                                 sb_docs[0].name)
        sb_keys = list(planned.keys())  # 冲突伪键已在上一步清掉, 这里是干净的镜号集合
    if img_docs:
        text = img_docs[0].read_text(encoding="utf-8", errors="replace")
        doc_texts.append((img_docs[0], text))
        img_keys, prompt_files, refs_used, ref_table = parse_prompt_doc(text)
        check_ref_names(rep, refs_used, ref_table, img_docs[0].name)
    if vid_docs:
        text = vid_docs[0].read_text(encoding="utf-8", errors="replace")
        doc_texts.append((vid_docs[0], text))
        vid_keys, vid_durs = parse_video_prompt_doc(text)
        for key, d in vid_durs.items():
            if key in main_planned and abs(main_planned[key] - d) > 0.01:
                rep.add(MAJOR, "时长算术",
                        f"{fmt_key(key)} 时长在分镜表是 {main_planned[key]:.1f}s, "
                        f"在视频提示词里是 {d:.1f}s, 五文档对账不一致")

    check_numbering(rep,
                    sb_keys, img_keys, vid_keys,
                    sb_docs[0].name if sb_docs else "",
                    img_docs[0].name if img_docs else "",
                    vid_docs[0].name if vid_docs else "")
    check_durations(rep, ep_dir, main_planned, tier, args.tol)
    check_images(rep, ep_dir, args.mode, min_width)
    check_files(rep, ep_dir, doc_texts, prompt_files)

    mode_zh = "漫剧" if args.mode == "manju" else "横屏短剧"
    print(f"机检报告: {ep_dir}")
    print(f"模式: {mode_zh}（16:9, 镜头图宽度下限 {min_width}px） 时长容差 ±{args.tol}s")
    for level in LEVELS:
        items = [(c, m) for lv, c, m in rep.issues if lv == level]
        print(f"\n—— {level}（{len(items)}）——")
        for cat, msg in items:
            print(f"[{level}][{cat}] {msg}")
        if not items:
            print("（无）")
    if rep.notes:
        print("\n—— 说明 / 未验 ——")
        for n in rep.notes:
            print(f"· {n}")
    nb, nm, ns = rep.count(BLOCK), rep.count(MAJOR), rep.count(MINOR)
    verdict = "不通过" if nb else "通过（仍需人工过质检清单其余项）"
    print(f"\n结论: {verdict} —— 阻断 {nb}, 重大 {nm}, 次要 {ns}")
    return 1 if nb else 0


if __name__ == "__main__":
    sys.exit(main())
