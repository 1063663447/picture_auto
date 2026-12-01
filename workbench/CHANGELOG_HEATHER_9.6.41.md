# 9.6.41 花灰色 ≠ 白色（顺带修好派生色版型被原图拉走）

客户反馈（23 索罗娜短袖）：

> 花灰色生不出来，跟白色没区别

## 1. 花灰色被当成白色

原因两层，正好叠在一起：

- 23/01 的花灰色号是 `#E0DFDD`，白色是 `#F0EFEE`，亮度只差一点点。
- 旧的 `is_white_colour()` 靠色号亮度判白，「花灰」直接命中白色判断，于是提示词里
  被注入了 9.6.33 加的 **WHITE COLOURWAY「纸白」条款**（"must read as BRIGHT, CLEAN,
  TRUE WHITE"）。等于一边让模型画花灰、一边要求它画纸白，结果就是白。

改法：

- 新增 `_is_heather_colour()`（认 heather / melange / marled / 花灰 / 麻灰 / 混色灰），
  以及 `HEATHER_CLAUSE`：明确比白低一档的 mid-light grey（亮部大约 200–215/255）、
  带深浅混色杂点、不许画成白/米白/奶油色、不许把 melange 抹平成纯色。
- 花灰色现在**不再**算白色；`is_white_colour()` 的色号阈值也收紧到
  `min(r,g,b) >= 232 且三通道差 <= 10`，灰色的中文名/英文 label 一律判非白。
- `heather_clause()` 注入四条路径：一次到位、只换色、派生色（色卡）、派生色（效果图）。
- 白色仍然是纸白（25 个白色色号回归扫描全部通过，06 连帽的 `#DFDFE0` 也仍判白）。

实测（23 索罗娜短袖，白 + 花灰两张，terra / gpt-image-2.6-sunburst）：

| | 服装区平均亮度 | P90 |
|---|---|---|
| 白色 | 241.7 | 248 |
| 花灰色 | 210.7 | 224 |

亮度差 31（判据 >= 8），图上花灰带明显的 melange 杂点，和白一眼能分开。

## 2. 顺带查出：派生色被客户原图拉回原版型

花灰出图后对比轮廓才发现，同一次任务里白和花灰**不是同一件衣服**：

- 白色（基准色）走「按款式重塑」这条路 → 落肩宽松 T；
- 花灰（派生色）却退回原图的紧身罗纹 T。

量化（512px 服装掩膜 IoU；白衣服压在白底上，阈值要收到 3 才准）：

| | 花灰 vs 白基准 | 花灰 vs 原图 |
|---|---|---|
| 修复前 | 0.777 | **0.978** ← 跟着原图跑了 |
| 修复后 | **0.957** | 0.763 |

原因：派生色的提示词开头是「主体反推」那段，里面写着以**客户原图**为准；而改色任务
本来就会把原图当 IMAGE 3 附上（为了找回印花细节），于是「保原图」压过了「跟基准」。
原提示词把「版型以 IMAGE 1 为准」放在 11.8KB 的末尾，太靠后，没压住。

改法：新增 `DERIVED_SILHOUETTE_AUTHORITY`，排在派生色提示词的**最前面**——版型只认
基准图，原图只当印花/字母/材质细节参考，不许朝原图重塑。同时把
`enforce_subject_rule()` / `enforce_composition_rule()` 改成「认这行当透明开头」，
两个函数对已带这行的提示词仍然幂等（runner 边界会再跑一遍，不会把主体规则插到前面去）。
另加 `prompts.strip_derived_authority()` 给回归工具用。

## 3. 回归

- 新增 `tools/check_heather_9_6_41.py`：花灰识别 / 四条路径条款 / 全库 25 白 + 4 灰 + 9 花灰
  扫描 / 派生色版型权威排最前。
- `check_composition_preservation.py`、`check_garment_priority.py`、`check_person_consistency.py`、
  `check_effect_ref.py`、`check_shape_lock.py` 里「提示词必须以主体规则开头」的断言改为先
  `strip_derived_authority()`——断言本身不变，只是知道派生色有一行是故意排在前面的。
- `check_white_cancel_style.py`（白条款）、`check_swatch.py`、`check_master_gate.py`、
  `check_rib_texture.py`、`check_hood_cords.py`、`check_style_prompts.py`、`check_catalog.py`、
  `check_master_partial.py`、`check_pause_tasks.py`、`check_approve_while_running.py`、
  `check_model_swap.py`、`check_regenerate.py`、`check_cancel_button.py`、`check_rework_recovery.py`
  全部通过。

## 4. 证据

`scratch/heather-9.6.41/`

- `20261201-152305-7908-*.png`：只修了花灰条款（派生色还没修）——两件不同衣服
- `20261201-152720-434c-*.png`：加版型权威，但 runner 边界把主体规则插到了前面
- `20261201-160233-6e6f-*.png`：**最终版**，同版型 + 白/花灰分明

`scratch/cmp_silhouette2.py` 可以重算上面的 IoU 表。
