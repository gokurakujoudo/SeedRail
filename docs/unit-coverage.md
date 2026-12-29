# Python 单元测试覆盖率

向 `main` 提交或更新 PR，以及向 `main` 推送时，[单元测试覆盖率工作流](../.github/workflows/unit-coverage.yml)会在 Windows 上使用 Python 3.14 运行。工作流只有仓库内容读取权限，不修改分支或发布软件包。

工作流从各项目的 `pyproject.toml` 读取外部依赖，包括 `lclang==1.1.4`、通信依赖和开发工具。五个本地包直接使用本次待测源码。测试入口将源码和测试自带的数据复制到 Python 临时目录，结束后清理。

本机可在仓库根目录使用相同入口。

```powershell
.\venv\Scripts\python.exe -IB services/scheduler/tests/run_tests.py -o suite unit
```

[覆盖率设置](../services/scheduler/tests/pyproject.toml)要求 Python 语句和分支全部覆盖。打开工作流的作业摘要查看总计。覆盖不足时，摘要列出相关文件和未执行的行号，箭头标记缺少的分支。如果单元测试在生成报告前就失败，请展开检查步骤查看首个未通过的断言。测试或覆盖率检查失败时作业保留原失败状态。

这项检查只运行 Python 单元测试。集成、结构、前端及浏览器测试仍按开发自审流程单独执行。要复测原来的进程隔离方式，或查看日常业务测试保留了哪些真实调用，请参阅 [Seeder 分阶段计时与测试对照](seeder-timing.md)。
