---
name: monthly-report
description: >-
  Generate monthly or release update reports (devlog Markdown + companion PNG
  illustrations) for the EVA 2 Chinese localization project. Use when the user
  asks to write a monthly update report, release announcement, or Bilibili
  devlog summarizing recent code PRs, resources/trans_pic image updates, and
  ParaTranz translation progress.
---

# EVA 2 Monthly Localization Report

Use this workflow to produce a ready-to-import Markdown update report and
companion PNG images in the project's established devlog style (calm, factual,
data-backed Chinese release notes modeled on the v2.2.0 / v2.3.0 Bilibili
updates).

## Step 1: Confirm Time Range & Release Version

1. Inspect recent release tags:
   ```sh
   git for-each-ref --sort=-creatordate --format='%(refname:short) %(creatordate:short) %(subject)' refs/tags | head -n 10
   ```
2. Default the reporting window from the day after the previous public report
   (or previous minor release tag) through the target release date. If the user
   wants multiple months combined, use the combined range.

## Step 2: Collect Data Across All Three Tracks

Run the bundled collector script from the repository root:

```sh
uv run python .agents/skills/monthly-report/scripts/collect_report_data.py \
  --since YYYY-MM-DD \
  --until YYYY-MM-DD \
  --out temp/monthly_report_data.json
```

The script automatically gathers:

1. **Code & Pipeline (`nge_2_re`)**:
   - Commits and merged PRs in the date range (`git log`), including PR numbers
     and commit bodies.
2. **Image Localization (`resources/trans_pic`)**:
   - Fetches `origin/main` in `resources/trans_pic` without modifying the local
     submodule checkout.
   - Computes exact added (`A`) and modified (`M`) PNG counts grouped by
     directory (`git diff --name-status <base>..origin/main -- '*.png'`), plus
     recent commit messages and contributor names.
   - Checks whether the main repo's submodule pointer lags behind `origin/main`
     so you can remind the user if CI depends on it.
3. **Text Localization (ParaTranz project `#10882`)**:
   - Uses the public history endpoint via
     `scripts/paratranz/daily_changelog.py` (`_fetch_history_between`, no
     `AUTH_KEY` required) in `Asia/Shanghai` time.
   - Computes total history edits, unique entry (`tid`) count, `translation`
     vs `stage` operation counts, per-contributor breakdown using
     `user.nickname` (falling back to `username`), and sampled before/after
     translation edits for quote selection.

## Step 3: Draft the Markdown Report

Follow these editorial conventions:

- **Tone**: Calm, factual, restrained devlog Chinese. Avoid hype, marketing
  fluff, and exclamation marks.
- **Data-backed**: Cite exact PNG added/modified counts, ParaTranz edit/entry
  counts, PR links (`https://github.com/EVA-zh-Hans/nge_2_re/pull/<N>`), and
  dates.
- **Transparent caveats**: Explicitly state when major runtime changes (e.g.,
  kernel loader, 60 FPS, expanded charset) have not yet been verified on all
  real hardware/firmware combinations, and note when control codes/line breaks
  are omitted in quoted translation examples for readability.
- **Attribution**: Credit image artists in captions (`图片汉化：<name>。`),
  translators inline in before/after examples and in the contribution table,
  and external helpers/PR contributors where relevant.

### Standard Document Structure

1. **Title / Cover**: `![EVA 2 汉化计划 <version> 更新发布](report_images/01_cover_banner.png)`
2. **Overview (`# 汉化进展（M月D日—M月D日）`)**: 1 short paragraph summarizing
   the window and all three tracks (code, images, text).
3. **Code & Engineering Updates (1–3 `##` sections)**: User-facing impact first
   (e.g., memory footprint, supported characters, XMB Chinese title), followed
   by concise technical context and PR links.
4. **Image Localization (`##` section)**:
   - Highlight newly added asset sets with counts and a real-asset showcase
     image.
   - Highlight UI/font/layout refinements with a real before/after comparison
     image extracted from `resources/trans_pic` git history.
   - End with exact repo diff counts (`共 N 个新增、M 个修改的译图 PNG 文件`)
     and contributor credit.
5. **Text Tooling & ParaTranz Updates (`##` section)**:
   - Summarize any translation pipeline/validation improvements.
   - Summarize ParaTranz edit totals, active contributors, thematic scope, and
     3–5 concrete before/after revision examples.
   - Include `### 翻译贡献统计` with both the stats PNG image and a Markdown
     table (`贡献者 | 译文操作 | 状态调整 | 合计`).
6. **Release & Feedback Footer (`##` section)**:
   - Link to [GitHub Releases](https://github.com/EVA-zh-Hans/nge_2_re/releases),
     [Codeberg Releases](https://codeberg.org/EVA-zh-Hans/nge_2_re/releases),
     and the [README usage guide](https://github.com/EVA-zh-Hans/nge_2_re#-%E4%BD%BF%E7%94%A8%E6%8C%87%E5%8D%97).
   - State any hardware-testing caveats and what details to include in bug
     reports.

## Step 4: Generate & Visually Verify Companion Images

Generate crisp PNGs with `uv run python` + Pillow using the repository's
tracked EVA-style fonts so Chinese typography renders cleanly without missing
glyphs:

- Display serif: `resources/assets/font/SourceHanSerifSC-Heavy.otf`
- UI / body sans: `resources/assets/font/SourceHanSansSC-Medium.otf`

Recommended 5-image set (adapt to the release's actual highlights):

1. `01_cover_banner.png` (`1600x900`): Stark dark/crimson/white editorial
   cover with version, date range, and 4 metric cards.
2. `02_tech_highlights.png` (`1600x900`): Engineering highlights summary card
   (before/after architecture or key metrics).
3. `03_pic_showcase.png` (`1600x1085`): 2x2 grid of real newly added PNGs
   extracted directly via `git -C resources/trans_pic show origin/main:<path>`.
4. `04_pic_compare.png` (`1600x1040`): Real side-by-side before/after
   comparison extracted from `<start_rev>` vs `origin/main` in
   `resources/trans_pic`.
5. `05_paratranz_stats.png` (`1600x720`): Clean dark-themed contributor table
   matching the Markdown table numbers.

### Mandatory Visual Verification

After generating images, inspect **every** PNG with `read_file` to verify:

- Zero text overflow past card borders or canvas edges.
- Zero clipped captions at the bottom margin.
- Accurate Chinese text, numbers, and alignment.

## Step 5: Export Ready-to-Import Bundle

Write the final Markdown (using relative image paths `report_images/...`) and
PNGs into a gitignored folder under `temp/`:

```text
temp/monthly_report_<YYYY_MM>/
├── monthly_report_<YYYY_MM>.md
└── report_images/
    ├── 01_cover_banner.png
    ├── 02_tech_highlights.png
    ├── 03_pic_showcase.png
    ├── 04_pic_compare.png
    └── 05_paratranz_stats.png
```

Keep the repository working tree clean (`temp/` is in `.gitignore`). On macOS,
you can run `open temp/monthly_report_<YYYY_MM>` so the user can immediately
drag and drop the files into Bilibili or a Markdown editor.
