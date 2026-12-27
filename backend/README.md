# EnvFigure 本地管理台

用 Python 在自己的电脑上检索论文、提取候选图、核对许可，最后导出可离线浏览的图库。管理界面为简体中文。只想浏览论文时，直接打开[在线图库](https://envfigures.pages.dev/)即可。

## 快速开始 · Quick start

下载[整个仓库](https://github.com/HuiYaoooo/EnvFigure)并解压，或用 Git 克隆。以下命令都从含有 `requirements.txt` 的**仓库根目录**运行。建议使用 Python 3.12。

Run these commands from the repository root with Python 3.12. The console opens on your computer with 15 example figures. The interface is in Chinese. Use `--empty` to start a new collection. Save your private work ZIP before stopping the server.

**macOS / Linux**

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m backend.app --temporary --open
```

**Windows PowerShell**

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m backend.app --temporary --open
```

管理台只监听 `127.0.0.1`，端口由系统分配。如果浏览器没有自动打开，复制终端里的本机地址即可。关闭管理页约 15 分钟后服务会自动停止，也可在终端按 Ctrl+C 退出。

- **试用**　首次启动会从仓库已有的公开图库中读取 4 篇论文的 15 张示例图，每张均从「待审核」开始。示例图保留原论文、署名和许可记录。
- **新建**　使用 `python -m backend.app --temporary --empty --open` 从空白开始。Windows 下将 `python` 换为上方虚拟环境中的解释器。
- **继续整理**　临时会话保存在内存中。退出前在「数据管理」里下载工作包，下次用「恢复工作包」继续。工作包含内部记录，请保存在仓库之外。

## 从文献到图库

1. 在「文献采集」按 DOI、期刊、年份或关键词检索，选择论文并收录。检索会向 Crossref 发送查询条件。自动提图时会按论文标识访问开放来源。
2. 自动提取候选图，或导入有权使用的 PDF、手动补图。系统生成两种尺寸的 WebP，过滤同篇重复图号或相同像素，并提醒检查相似图。
3. 在「版权审核」核对原文、图注、图内署名和第三方素材。填写图名、类型、署名、处理说明、许可依据和审核人。当前工具接受 CC BY 4.0 和 CC0 1.0 两种许可标记。初筛结果只供参考。存疑时保留待审或设为仅链接，换图后需要重新核对。
4. 在「数据管理」导出公开图库包。解压后打开 `index.html`。只有审核通过的配图可进入公开包。论文是否加入公开索引可独立设置。导出不会推送 GitHub 或更新线上网站。

公开版复用 [docs/](../docs/) 的网页模板、已公开的示例图和书目信息。对新 DOI，缺少完整引文缓存时只提供基础书目导出。原图下载还需要本地核验清单和对应文件。仓库不含维护者的工作包、待审素材或原图核验目录。

## 按年批量采集

两个命令都需要联网，分别在新的输出目录生成待审核工作包及筛选日志。可任选其中一个运行。输出路径示例位于仓库外，目录已存在时请换一个新名称。

```sh
python -m backend.harvest_pmc --start 2024 --end 2024 --per-year 2 --output ../envfigure-pmc-2024
python -m backend.harvest_copernicus --start 2024 --end 2024 --output ../envfigure-copernicus-2024
```

在临时会话的「数据管理」中合并生成的 `pmc-work.zip` 或 `copernicus-work.zip`。程序按 DOI 跳过已收录的整篇论文。请先备份当前工作包。批量采集按需运行，未配置定时发布。

## 可选的私有存储

本地试用无需数据库。要使用自己的 Supabase 项目，可先检查并在独立项目中执行 [supabase.sql](supabase.sql)。只在运行 Python 服务的环境中设置 `ENVFIGURE_SUPABASE_URL` 和 `ENVFIGURE_SUPABASE_KEY`，后者使用项目的服务端 secret key。请勿把密钥写进前端或仓库。

用 `python -m backend.app --open` 连接已配置的项目。连接时会读取已有目录，点击「保存到云端」才写入工作目录和压缩图片。版本发生冲突时，先重新载入最新目录。添加 `--temporary` 可以完全忽略云端配置。

## 代码与测试

| 模块 | 作用 |
| --- | --- |
| [app.py](app.py) 和 [admin/](../admin/) | 本机 HTTP 服务和管理界面 |
| [papers.py](papers.py)、[copernicus.py](copernicus.py) | 论文检索、开放全文与来源核对 |
| [figures.py](figures.py) | PDF 提图、WebP 压缩与图片指纹 |
| [catalog.py](catalog.py) | 逐图审核、撤回、私有工作包与公开导出 |
| [reader.py](reader.py)、[reader_features.py](reader_features.py)、[citations.py](citations.py) | 公开示例、阅读链接、原图校验与引用导出 |
| [cloud_store.py](cloud_store.py) | 可选的 Supabase 存储 |

在仓库根目录运行[离线测试](../tests/)。测试不需要真实的云端账号。

```sh
python -m unittest discover -s tests
```
