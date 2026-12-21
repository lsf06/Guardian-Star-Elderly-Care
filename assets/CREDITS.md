# 图片素材说明

> **2026-12-21 22:45 网站改版后**，`index.html` 当前引用的主视觉为 5 张 AI 摄影概念图（`.webp`）+ 短片 + 展览海报，**全部是 AI 生成示意，不是实物照片，也不是在售产品**。下面「一」为当前使用图，「二」为 2026-11-30 版网站的旧图说明（仍保留在 `assets/images/`，部分文档与 PPT 仍在引用）。

## 一、当前使用的图（2026-12-21 改版，`assets/images/`）

| 文件 | 画的是什么 | 来源 |
| --- | --- | --- |
| `studio_still.webp` | 首屏主图：暖光下胡桃木桌面上的圆盘设备（青绿确认键 + 红色 SOS 键 + 香槟金腰线） | AI 生成示意（由 `work/style_samples/product_shots/studio_still.png` 转档） |
| `hero_hand.webp` | 「无需穿戴，无需摄像头」区：手托设备的外观示意 | AI 生成示意（`hero_hand.png`） |
| `macro_sos.webp` | 「按红键求助」配图：手指按下红色 SOS 键 | AI 生成示意（`macro_sos.png`） |
| `macro_confirm.webp` | 「按绿键回应」配图：手指按下绿色回应键 | AI 生成示意（`macro_confirm.png`） |
| `family_phone.webp` | 「家人端」配图：暖光下家人查看手机提醒 | AI 生成示意（`family_phone.png`） |

- 另有 `assets/video/star-story.mp4`（26 秒产品短片）与 `prototype/poster/star-exhibit.pdf`（「惦记」版展览海报），画面同样为 AI 生成示意。
- 当前页面页脚已写明「产品外观与人物画面为 AI 生成示意」；答辩时同样要说明 H1 / H2-F **均未打印**、当前功能真机是两个 Ø60 按键 + ABS 外壳。
- 旧的 6 张 `*.jpg`（hero / scene / detail / hardware / door / ui）保留在目录中，供 `docs/`、PPT 与旧记录引用。

## 二、2026-11-30 版网站的图（保留，部分文档仍在引用）

`index.html` 当时引用的图全部在 `assets/images/`，共 6 张，**都是 AI 生成的概念示意图，不是实物照片，也不是在售产品**。

### 当时的首页用图

| 文件 | 画的是什么 | 来源 |
| --- | --- | --- |
| `hero.jpg` | 客厅电视柜上的白色圆盘设备，首屏大图 | AI 生成 |
| `scene.jpg` | 老人坐在客厅沙发上看电视，设备置于电视柜台面（情景示意） | AI 生成 |
| `detail.jpg` | 磨砂机身、中央确认键、红色 SOS 键近景 | AI 生成 |
| `hardware.jpg` | 树莓派、LD2410C 雷达、门磁、按键的组合示意 | AI 生成 |
| `door.jpg` | 门框上的有线门磁特写 | AI 生成 |
| `ui.jpg` | 交互 / 状态示意 | AI 生成 |

**2026-11-30 已加不可移除水印**：六张图右下角统一标注「AI 生成示意图 · 非实物」。
加在图上的原因：图会被复制进 PPT、发到群里，README 跟不上，水印会跟着走。
实拍图到位后同名覆盖即可，实拍图不需要这个水印。

**必须知道的两件事**

1. **图里的设备不是本产品实物。** 外形、按键位置、灯带都是设计意图，实物以 [`hardware/BOM.md`](../hardware/BOM.md) 与接线图为准。答辩时也要说明这是外观设计示意、H1 / H2-F 未打印。
2. **替换不用改代码。** 硬件装好后拍实拍图，用同名文件覆盖 `assets/images/` 里的对应文件即可。

> 3D 模型在 `assets/js/model3d.js`，渲染库是 `assets/vendor/three.min.js`（本地引入，断网也能转）；2026-12-21 改版后的首页未引用 3D 模型。

## 三、旧版素材（已删除，不再放在仓库里）（已删除，不再放在仓库里）

改版前 `assets/` 根目录还有三张首屏素材，来自 Pexels，遵循 [Pexels License](https://www.pexels.com/license/)：可免费用于商业与非商业用途、无需署名、可修改；限制是不得转售原图、不得暗示图中人物或品牌为本产品背书。

改版后 `index.html` 已全部改用 `assets/images/`，这三张**没有任何页面或文档再引用**，已于 2026-11-18 从仓库删除（省 328 KB）。如需找回，在 git 历史里搜文件名即可：

```bash
git log --oneline -- assets/hero.jpg assets/detail-button.jpg assets/detail-window.jpg
```

| 文件 | 内容 | 来源 | 尺寸 |
| --- | --- | --- | --- |
| `hero.jpg` | 白色桌面上的一台小型智能音箱实拍 | Pexels [#4132542](https://www.pexels.com/photo/4132542/) | 1600 × 1000 |
| `detail-button.jpg` | 金属面板上的圆形按键微距 | Pexels [#36845378](https://www.pexels.com/photo/36845378/) | 1100 × 733 |
| `detail-window.jpg` | 金属网孔面板极近微距 | Pexels [#29754884](https://www.pexels.com/photo/29754884/) | 900 × 600 |

原始文件地址格式：`https://images.pexels.com/photos/<id>/pexels-photo-<id>.jpeg?auto=compress&cs=tinysrgb&w=1600`
