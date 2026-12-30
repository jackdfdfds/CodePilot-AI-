# mini-SWE-agent 3.1.0

源仓库 [SWE-agent/mini-swe-agent](https://github.com/SWE-agent/mini-swe-agent/tree/eea7bc9f9c5eed05a176203c4eb8734c95d26e1e)，固定版本 `eea7bc9f9c5eed05a176203c4eb8734c95d26e1e`。上游版权及 MIT 许可见 [LICENSE.md](./LICENSE.md)。

这里按原文件路径保留上游 `src/minisweagent` 的接口、默认 Agent、异常、上下文与日志及序列化依赖。V5 在 [environments/docker.py](minisweagent/environments/docker.py) 改编同一提交的 DockerEnvironment 配置、启动、执行与清理流程。容器只运行固定验证程序，移除了 Shell 指令、环境变量转发与提交判断。本项目在 `backend/codepilot` 实现模型、受限工具、审批和运行记录适配器。
