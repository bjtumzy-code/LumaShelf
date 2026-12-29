# LumaShelf · 本地文献与图像管理助手

用中文提问，在英文论文库中找到原文和页码。用自然语言描述画面，在本地图片库中寻找匹配的照片。支持单篇归档、批量整理、只列路径、增量索引和按批次撤销。计算在本地完成，权重缓存后可断网使用。

[四页演示报告](docs/LumaShelf.pdf) · [24 秒界面实录](docs/walkthrough.mp4) · [论文检索截图](docs/paper.png) · [归档目录截图](docs/archive.png)

![以文搜图，查询长颈鹿站在草地上](docs/image.png)

## 安装与快速体验

推荐 Python 3.12（最低 3.11）。在仓库根目录运行，Windows PowerShell 将激活命令换成 `.venv\Scripts\Activate.ps1`。

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python main.py --help
```

可以直接使用自己的 PDF 和图片。若要复现实验，先用下列命令获取课程数据。下载程序跳过已完成的文件，遇到断网可以重新运行。仅需一类时把 `all` 改成 `papers` 或 `images`。

```bash
python -m tools.prepare all
python main.py index_papers data/papers
python main.py index_images data/coco128/images/train2017
python main.py status
python main.py search_paper "如何用残差连接解决深层网络的退化问题？" -k 3
python main.py search_image "长颈鹿站在草地上" -k 6
python main.py serve
```

浏览器打开 [本地资料库](http://127.0.0.1:8765)，选择“论文检索”或“以文搜图”。点击缩略图查看原页或大图，按 Esc 关闭。“归档目录”显示已索引论文所在的父目录。索引更新后刷新页面。按 Ctrl+C 退出。可用 `serve --port 8877` 改端口。网页仅绑定 127.0.0.1，文件操作保留在命令行。

首次调用对应功能时会从 Hugging Face 获取权重，文本约 471 MB，图文约 1.50 GB，另需分词器和依赖。建议预留 6 GB 以上磁盘空间及 8 GB 以上内存。权重无需训练，无需 API Key。无法访问模型站时，可在联网机器上下载完整的模型目录，按下文配置本地路径。

## 命令行评测接口

| 命令 | 作用 |
| --- | --- |
| `python main.py index_papers <dir_path>` | 递归读取 PDF，每个文件独立写入，失败项返回路径及原因 |
| `python main.py index_images <dir_path>` | 读取 JPG、PNG、WebP、BMP、TIFF、GIF 等，按 EXIF 方向校正，动图取首帧 |
| `python main.py add_paper <path> --topics "CV,NLP,RL"` | 移动单篇论文并更新索引，默认归入文件所在目录下的主题子目录 |
| `python main.py organize_papers <dir_path> --topics "CV,NLP,RL"` | 批量整理根目录及下级目录内的 PDF |
| `python main.py search_paper <query>` | 返回标题、排序分、物理页码、原文片段和绝对路径 |
| `python main.py search_image <query>` | 按图文余弦相似度降序返回图片 |
| `python main.py status` | 查看有效数量、失效条数、最近归档批次及状态 |
| `python main.py undo [batch]` | 撤销指定批次，省略批次号时撤销最近仍有效的批次 |

路径或问题包含空格时请加引号。两种检索均支持 `-k 5`、`--files-only` 和 `--json`。文件列表每行一个绝对路径，组合 JSON 选项时返回字符串数组。论文搜索还支持 `--mode lexical`、`--mode dense` 和默认的 `--mode hybrid`。

```bash
python main.py search_paper "Transformer 的核心架构是什么？" --files-only -k 3
python main.py search_paper "retrieval augmented generation" --json -k 2
python main.py search_image "a train at a railway station" --files-only
python main.py search_image "雪地上滑雪的人" --json -k 4
```

### 安全整理

**归档会实际移动 PDF。** 推荐先预览，再确认目的目录。在一个独立演示库中运行以下示例，保留原始课程数据。若演示目录已经存在，先换一个新名字。

```bash
python -c "import shutil; shutil.copytree('data/papers', 'data/inbox')"
python main.py --home data/demo add_paper data/inbox/1512.03385.pdf --topics "CV,NLP,RL" --dry-run
python main.py --home data/demo add_paper data/inbox/1512.03385.pdf --topics "CV,NLP,RL"
python main.py --home data/demo organize_papers data/inbox --topics "CV,NLP,多模态,生成模型,RL,具身智能" --dry-run
python main.py --home data/demo organize_papers data/inbox --topics "CV,NLP,多模态,生成模型,RL,具身智能"
python main.py --home data/demo status
python main.py --home data/demo serve
# 浏览后按 Ctrl+C，撤销上面两个批次
python main.py --home data/demo undo
python main.py --home data/demo undo
```

- 主题由用户指定，中英文逗号均可，用 `--output data/sorted` 可另设目标根目录。标签既是语义描述，也是子目录名。尽量用含义明确的词，例如“医疗影像,知识图谱,机器人控制”。
- 结果中 `topic` 是最接近的主题，`alternative` 为次选，`margin` 是两者分差。分差很小时建议人工检查。只有一个主题时全部归入该主题。
- 目标已存在时自动编号。落在正确位置的文件保留原位。写入采用排他创建，复制后复核 SHA-256，再移除源文件。撤销时若目标被改写或原位置被占用，会保留现状并报告冲突。空目录保留。
- 批处理逐文件提交。崩溃或断电后，若批次为 `pending`，请先核对源文件与目标副本，自动撤销只处理 `done`。同一库的移动操作请串行执行。
- `--home` 放在子命令前，指定独立数据库目录。默认使用 `~/.lumashelf/shelf.db`，也可设 `LUMA_HOME`。请保留该库以便撤销。原文和绝对路径以明文存放在本机，请勿上传数据库。
- 正常执行退出码为 0，部分文件失败为 1，参数错误或运行异常为 2。没有命中时文件列表为空。可用 `python main.py 子命令 --help` 查看参数。

## 模型与索引

| 环节 | 实现 |
| --- | --- |
| PDF 提取 | PyMuPDF 逐页提取，按首页字号推断标题，过滤竖排水印，归一化连字和断行。每段最多 304 个正文 token，页内重叠 48 个，页码从 1 开始 |
| 论文表示 | [multilingual-e5-small](https://huggingface.co/intfloat/multilingual-e5-small) 分别使用 query 和 passage 前缀，按注意力掩码均值池化并归一化。段落编码时附上标题 |
| 排序 | 以余弦相似度为主，叠加标题词覆盖率 × 0.035、段落词覆盖率 × 0.024、首页奖励 0.009。疑似参考文献列表扣 0.04。若命中[中英术语表](lumashelf/glossary.py)，额外加入英文提示词在标题和片段的覆盖率，权重分别为 0.050 和 0.065。同篇保留最高分段落。分数用于相对排名，不能解释为概率 |
| 主题 | 对常见短标签扩展概念描述，自定义主题直接编码。标题和摘要分别与候选主题比较，用 0.35 和 0.65 加权。缺少摘要标记时使用开头正文。每匹配一个不同的主题提示词加 0.015，最多三个。结果中保留命中词和纯语义分类供核对 |
| 图文匹配 | [SigLIP 2 Base](https://huggingface.co/google/siglip2-base-patch16-224) 用视觉塔编码 RGB 图像，用文本塔编码自然语言。中文查询同时编码完整描述和精简词组，短词补成描述。向量求和后归一化，与图片向量计算内积。图像索引不读取类别、标注或文件名语义 |
| 存储 | SQLite 保存路径、版本、文本及 float32 向量，NumPy 在内存中精确排序。重复导入跳过大小、修改时间及模型标识均相同的文件，已变更和丢失的路径在重建前不参与搜索 |

**运行配置**　自动选择 CUDA、Apple MPS 或 CPU。用 `LUMA_DEVICE=cpu` 强制使用 CPU，内存不足时可设 `LUMA_BATCH=4` 减少文本批量。默认模型缓存完成后可设 `HF_HUB_OFFLINE=1`。手动下载时，设置 `LUMA_MODELS` 指向包含 `intfloat/multilingual-e5-small/` 和 `google/siglip2-base-patch16-224/` 的父目录，每个目录需包含官方配置、分词器、相应预处理文件和 model.safetensors。通过 `LUMA_TEXT` 和 `LUMA_VISION` 切换接口、输入规格及池化方式兼容的模型，更换权重后用新库重建索引。

**边界**　扫描版 PDF 需预先 OCR。多栏布局、数学符号及跨页句子可能影响片段质量。文件索引跳过隐藏目录、隐藏文件与软链接。查询只做相关性排序，库中没有正确答案时仍可能返回近邻。大规模库应分批或改用专用向量索引。

## 实测与复现

在 macOS 上用 Python 3.12.14、PyTorch 2.10.0、Transformers 4.57.3 和 CPU 完成本地评测。[课程论文清单](tools/papers.json)中的 50 篇 PDF 共 1,672 页，索引得到 6,654 个片段。图片使用 [COCO128](https://docs.ultralytics.com/datasets/detect/coco128/) 全部 128 张。重新导入跳过 50 篇和 128 张，失效记录为 0。仓库只保留代码、评测记录和演示材料，原始语料及模型请在本地准备。

### 论文检索

我先用 [24 个中英文问题](tools/queries.json)排查错误，调整术语和排序方式。固定方法后，另写了 [12 个补充问题](tools/additional.json)，目标论文与前一组没有重叠。两组都在同一批 50 篇中检索。每题指定一篇目标论文，命中按论文计数，MRR 是目标排名倒数的平均值。这是课程资料库上的自测，没有官方标准答案。

| 排序方式 | 24 题 Top-1 | Top-3 | MRR | 另 12 题 Top-1 | Top-3 | MRR |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 关键词覆盖 | 11 | 14 | 0.550 | 5 | 7 | 0.530 |
| E5 纯语义 | 14 | 17 | 0.684 | 7 | 9 | 0.699 |
| 基础混合 | 15 | 18 | 0.705 | 8 | 9 | 0.733 |
| 混合检索加术语扩展 | **23** | **24** | **0.972** | **9** | **10** | **0.806** |

基础混合包含语义、原词覆盖、首页奖励和参考文献降权。术语扩展仅在查询中识别通用领域词，不使用论文编号或目标映射。关键词基线按正文和标题覆盖率分别乘 0.6、0.4，分数相同时按文件名、路径打破平局。中英文无共同词时可能出现大量零分并列。详见[逐题记录](docs/papers.json)与[补充记录](docs/additional.json)。

**一个改善与一个失败。** 问“如何用残差连接解决深层网络的退化问题？”时，基础混合把 DeepSeek-R1 附录里的中文试题排到了第一。加入 residual 和 degradation 等术语后，ResNet 从第 3 名上升至第 1 名，定位到 PDF 第 2 页。补充组中，询问从上下文示例学习时，目标 GPT-3 论文仍只排第 7。检索结果应结合原文核对。

![中文提问检索英文论文，查看命中片段和 PDF 页码](docs/paper.png)

### 自动分类与文件安全

按附录顺序自定六组参考标签，依次为 CV 10 篇、NLP 10 篇、多模态 10 篇、生成模型 10 篇、RL 4 篇、具身智能 6 篇。分类器仅读取 PDF 内容和用户主题，参考分组只在评测时使用。纯语义分类与分组一致 39/50，加入领域词后为 46/50。四篇分歧包括 MAE、Florence-2 和两篇 V-JEPA。后两篇同时涉及视觉表征与具身应用，单个目录难以表达多个主题。

我先归档 1 篇，再扫描整个目录，另 49 篇被移动。再次预览时 50 篇均保留原位。两次撤销后核对文件名与逐文件 SHA-256，50 篇全部恢复。自动测试还覆盖重名、软链接、坏文件、原位置被占用、文件被修改等情况。

![实际整理后的六个主题目录](docs/archive.png)

### 以文搜图

对 COCO128 标注中出现的全部 71 类物体各构造一条中文和一条英文查询。含目标类别的图片均视为正例。Hit@k 表示前 k 项中至少有一张相关图片的查询数，mAP 对每个类别的全库平均精度等权取平均。标注仅用于离线计算指标。见[各类别排名与前五张图片编号](docs/images.json)。

| 查询方式 | Hit@1 | Hit@5 | mAP |
| --- | ---: | ---: | ---: |
| 中文完整描述 | 50/71 | 62/71 | 0.604 |
| 中文完整描述与短语合并 | 50/71 | 67/71 | 0.624 |
| 英文描述 | 61/71 | 70/71 | 0.706 |

前五结果仍漏掉西兰花、甜甜圈、椅子、剪刀四类中文查询。类别命中也不能证明所有场景属性都匹配。例如开头的长颈鹿查询中，第二张拍摄于室内。界面实录展示启动服务后如何查论文、查看原页、搜图片和展开目录。

### 重新运行测试

先按上文下载数据。为避免个人文件参与排序，请使用一个新的评测库，保持课程 PDF 编号不变。下列命令会把新结果写入本地 data 目录。

```bash
python -m unittest discover -s tests -v
python main.py --home data/bench index_papers data/papers
python main.py --home data/bench index_images data/coco128/images/train2017
python -m tools.evaluate --home data/bench --papers data/papers --output data/papers-result.json
python -m tools.evaluate --home data/bench --papers data/papers --additional --output data/additional-result.json
python -m tools.evaluate --home data/bench --labels data/coco128/labels/train2017 --output data/images-result.json
```

单元测试使用临时目录和小型替代向量，无需下载模型。上表由后面的真实模型评测命令产生。不同设备、权重版本或 arXiv 修订版可能改变分数及页码。
