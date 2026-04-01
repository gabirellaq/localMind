# 智源知识库 - 企业级本地离线 RAG 系统

私有化部署 | 完全离线 | 多用户权限 | 全格式文档检索  
基于 LlamaIndex + LangChain + Ollama + Chroma + Streamlit 构建的生产级企业知识库问答系统，支持本地大模型推理、向量库持久化、增量更新、多格式文件解析与多权限管理，可直接上线使用。

## 🌟 系统特性

- ✅ 完全本地离线
不依赖 OpenAI 等外部 API，所有推理、检索、存储均在本地 / 内网完成
- ✅ 多用户与权限管理
管理员 / 普通用户分级权限，支持新增用户、操作日志、会话隔离
- ✅ 全格式文档支持
支持 TXT / MD / PDF / DOCX / PPTX / XLSX / PNG / JPG 等常见格式
图片与扫描版 PDF 自动 OCR 识别
- ✅ 向量库持久化 + 增量更新
支持文档增量插入、自动文件去重、重启不丢失数据
- ✅ 来源追溯 + 会话历史
答案可溯源到原文片段，自动保存对话记录，支持历史回看
- ✅ 生产级稳定性
Docker 容器化、日志轮转、异常捕获、健康检查、自动重启

## 🧰 技术栈

- 前端界面：Streamlit
- 大模型推理：Ollama + Qwen3 等开源模型
- 检索框架：LlamaIndex + LangChain
- 向量数据库：Chroma（持久化）
- 文档解析：PyPDF /python-docx/python-pptx / Pandas / Tesseract OCR
- 部署方案：Docker + Docker Compose

## 🖥️ 硬件要求

- 最低：8GB 内存
- 推荐：16GB+ 内存
- 可选：NVIDIA GPU（可显著加速推理）

## 🚀 快速部署（Docker 一键启动）

### 1. 安装 Docker & Docker Compose

```
# 安装 Docker
curl -fsSL https://get.docker.com | sh

# 安装 Docker Compose
curl -L "https://github.com/docker/compose/releases/latest/download/docker-compose-$(uname -s)-$(uname -m)" -o /usr/local/bin/docker-compose
chmod +x /usr/local/bin/docker-compose

systemctl start docker
systemctl enable docker
```

### 2. 项目结构

```
prod-rag-system/
├── app/                    # 应用代码
├── config/                 # 配置文件（日志、环境变量）
├── data/                   # 文档、用户数据持久化
├── chroma_db/              # 向量库持久化
├── logs/                   # 系统日志
├── Dockerfile
├── docker-compose.yml
└── README.md
```

### 3. 启动服务

```
# 构建并后台启动
docker-compose up -d

# 查看运行状态
docker-compose ps

# 查看实时日志
docker-compose logs -f
```

### 4. 访问系统

打开浏览器访问：

```
http://服务器IP:8501
```

🔐 默认账号

- 管理员账号：admin
- 初始密码：Admin@2024

## 📖 功能使用说明

1. 智能问答

- 输入问题 → 系统自动检索知识库 → 生成带来源引用的回答
- 支持长文本、多文档交叉问答

2. 文档上传

- 支持批量上传
- 自动文件去重，避免重复入库
- 增量更新向量库，无需重建

3. 会话历史

- 按用户隔离历史记录
- 可查看历史问题、回答、参考来源

4. 系统管理（仅管理员）

- 用户管理：新增 / 查看系统用户
- 知识库维护：清空向量库、重置系统
- 系统监控：查看文档数量、资源状态、最近日志

## 📁 支持文件格式

- 文本：.txt .md
- PDF：.pdf（含扫描版 OCR）
- 文档：.docx
- 表格：.xlsx .xls
- 演示：.pptx
- 图片：.png .jpg .jpeg .bmp

## ⚙️ 核心配置说明

可在 `config/.env.prod` 中修改：

```
ENV=prod
OLLAMA_MODEL=qwen3:4b
EMBED_MODEL=Qwen3-Embedding:latest
DATA_DIR=/data
PERSIST_DIR=/chroma_db
```

如需更换本地模型，只需修改 `OLLAMA_MODEL` 并重新拉取即可。

## 🛠️ 常用运维命令

```
# 重启服务
docker-compose restart

# 停止服务
docker-compose down

# 彻底清空数据（谨慎使用）
docker-compose down -v
rm -rf chroma_db data logs
```

## 架构设计

```
客户端（浏览器）→ Streamlit Web 服务 → LangChain Agent → LlamaIndex 检索 → Chroma 向量库（持久化）
                                  ↓
                            本地 Ollama 大模型（GPU 加速）
                                  ↓
                          日志监控 + 安全防护 + 权限控制
```

## 特性
| 特性分类 | 核心功能 |
| :--- | ---: |
|高可用	|Docker 容器化部署、自动重启、健康检查、异常捕获|
|安全加固	|密码加密存储、权限隔离、管理员专属操作、输入校验|
|功能完整	|全格式解析（10 + 格式）、多模态 OCR、增量更新、文档去重|
|性能优化	|大上下文窗口、分块策略优化、向量库持久化、缓存机制|
|可运维性	|详细日志、会话历史、系统监控、一键清空、用户管理|
|用户体验	|直观 Web 界面、来源追溯、会话记忆、批量上传|
|离线部署	|完全本地大模型、无外部依赖、数据私有化|

## 下一步
- 前后端分离（FastAPI + Vue/React）
- 对接 Milvus / PGVector 生产向量库
- 支持多知识库隔离（每个用户 / 部门独立库）
- 定时任务自动同步文件夹
- 文档预览、分页、高亮

