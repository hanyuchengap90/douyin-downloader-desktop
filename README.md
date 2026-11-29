# 抖音批量下载器

本机中文 Tkinter 界面，配合网页分页适配器与上游下载引擎使用。支持扫码登录、数量和日期筛选、增量下载、停止任务和保存目录选择。一位博主一个文件夹，视频直接放在该文件夹中。

## 安装与使用

需要 Python 3.10+（包含 Tkinter）与 Google Chrome。在仓库根目录执行：

```sh
python3 -m venv work/douyin-downloader/.venv
work/douyin-downloader/.venv/bin/python -m pip install -r work/douyin-downloader/requirements.txt playwright
work/douyin-downloader/.venv/bin/python douyin_app.py
```

Windows 使用 `py -m venv work/douyin-downloader/.venv`，随后用该目录的 `Scripts/python.exe` 安装相同依赖；安装后可使用 `打开抖音下载器.vbs`。

首次粘贴博主主页，点击“扫码登录”，然后选择保存目录开始下载。数量 0 表示当前可获取作品。登录态、设置、下载数据库和日志仅在本机 `douyin-data/` 保存，仓库不包含这些数据。

当前代码来源于 Windows 版本，Mac 跨平台分支尚未实机验收。账号权限、平台限制及分页中断可能影响结果，不能承诺获取全部作品。

## 出处与许可

下载引擎来自 [jiji262/douyin-downloader](https://github.com/jiji262/douyin-downloader)，固定基线 `5e1e134401c216347458d2beaf489aff7ab7592c`，保留 MIT 许可与上游说明。界面与适配器为本地新增。未包含历史对话、测试账号、下载作品或运行环境；首次默认主页为空。
