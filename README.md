# Recruitment Agent

本项目是一个本地招聘分析 Agent MVP，用于把岗位描述和候选人简历转成结构化数据，并生成匹配分析、面试问题和候选人对比报告。

## 功能

- 创建和管理岗位
- 上传 PDF 简历并解析候选人信息
- 候选人与岗位匹配分析
- 流式生成分析报告
- 多候选人对比
- 批量上传简历并按岗位排序
- 编辑岗位画像和候选人画像
- 查看固定报告详情，导出 Markdown、Word 或 CSV 表格
- 保存候选人、岗位和分析历史

## 技术栈

- Frontend: React, Vite, Axios
- Backend: FastAPI, SQLModel, SQLite
- AI: DeepSeek compatible OpenAI SDK endpoint
- File parsing: PyPDF2

## 本地启动

1. 配置环境变量

```powershell
Copy-Item .env.example .env
```

然后在 `.env` 中填写 `DEEPSEEK_API_KEY`。

2. 启动后端

```powershell
.\start_backend.bat
```

后端默认运行在 `http://localhost:8010`。

3. 启动前端

```powershell
.\start_frontend.bat
```

前端默认运行在 `http://localhost:5190`。

## 验证

```powershell
cd backend
python -m compileall app
pytest

cd ..\frontend
npm run build
```

## 目录

```text
backend/app/routers      API 路由
backend/app/services     AI、PDF、评分等业务服务
backend/app/models.py    数据库模型
backend/app/schemas.py   请求和响应结构
frontend/src/App.jsx     前端主界面
frontend/src/styles.css  前端样式
```

## 开发注意

- 不要提交 `.env`、`.venv`、`node_modules`、`dist`、SQLite 数据库和上传文件。
- 上传文件目前限制为 PDF，单文件最大 10 MB。
- 匹配分数采用“AI 分析 + 代码规则兜底”：AI 负责理解和解释，代码负责技能命中、缺失必备技能和分数上限约束。

## 推荐测试流程

1. 创建一个岗位，确认左侧岗位列表出现记录。
2. 上传一份 PDF 简历，确认候选人列表出现记录。
3. 选择岗位和候选人，点击“生成结构化报告”，确认右侧报告详情出现分数、结论、技能命中和面试问题。
4. 点击“导出报告”“导出 Word”和“导出表格”，确认能下载 Markdown、DOCX 和 CSV。
5. 选择多份 PDF，点击“批量上传并排序”，确认聊天区展示候选人排序结果。
6. 编辑岗位画像或候选人画像 JSON，保存后再次分析，确认结果使用更新后的画像。
7. 点击“流式深度报告”和“多人对比排序”，确认聊天区能逐步输出内容。
