import os
import json
import hashlib
import logging
import logging.config
import streamlit as st
from pathlib import Path
from datetime import datetime
from typing import List, Dict, Optional

# 配置日志（生产级）
# 容器内 Dockerfile 会把 config/ 复制到 /app/config，因此这里做路径兜底。
default_log_config = "/app/config/logging.conf"
log_config_path = os.getenv("LOG_CONFIG", default_log_config)
if not os.path.exists(log_config_path):
    # 兼容旧配置：如果传错/未挂载导致不存在，则回退到容器默认路径
    log_config_path = default_log_config
logging.config.fileConfig(log_config_path)
logger = logging.getLogger("prod-rag")

# LlamaIndex 核心
from llama_index.core import (
    SimpleDirectoryReader,
    VectorStoreIndex,
    Settings,
    StorageContext,
    load_index_from_storage,
    Document,
    QueryBundle
)
from llama_index.core.ingestion import IngestionPipeline
from llama_index.core.node_parser import SentenceSplitter
from llama_index.core.extractors import SummaryExtractor
from llama_index.core.retrievers import BaseRetriever
try:
    # 新版本 llama-index：Ollama
    from llama_index.llms.ollama import Ollama
except ImportError:  # 兼容旧版本：可能导出 OllamaLLM
    from llama_index.llms.ollama import OllamaLLM as Ollama
from llama_index.embeddings.ollama import OllamaEmbedding
from llama_index.vector_stores.chroma import ChromaVectorStore

# 多格式解析 + 多模态
import docx
import pptx
import pandas as pd
from PIL import Image
import pytesseract
from pdf2image import convert_from_path

# 向量库
import chromadb

# 安全相关
from cryptography.fernet import Fernet

# ======================
# 生产级配置（从环境变量读取）
# ======================
st.set_page_config(
    page_title="企业级本地RAG知识库",
    layout="wide",
    initial_sidebar_state="collapsed",
    page_icon="🏢"
)

# 目录配置（持久化）
# 生产环境可能不会显式注入所有环境变量，因此需要提供合理默认值，避免 None 触发 os.makedirs/open 等异常
DATA_DIR = os.getenv("DATA_DIR", "/data")
PERSIST_DIR = os.getenv("PERSIST_DIR", "/chroma_db")
USER_FILE = os.getenv("USER_FILE", "/data/users.json")
HASH_FILE = os.getenv("HASH_FILE", "/data/file_hashes.json")
HISTORY_DIR = os.getenv("HISTORY_DIR", "/data/history")
LOG_DIR = os.getenv("LOG_DIR", "/logs")

# 模型配置
MODEL_NAME = os.getenv("OLLAMA_MODEL", "qwen3:4b")
EMBED_MODEL = os.getenv("EMBED_MODEL", "Qwen3-Embedding:latest")
# Ollama 访问地址（容器内默认 `localhost:11434` 会指向容器自身）
# 优先：OLLAMA_BASE_URL，其次：OLLAMA_HOST
OLLAMA_BASE_URL = (
    os.getenv("OLLAMA_BASE_URL")
    or os.getenv("OLLAMA_HOST")
    or "http://localhost:11434"
)

# 创建必要目录
for dir_path in [DATA_DIR, PERSIST_DIR, HISTORY_DIR, LOG_DIR]:
    if dir_path:
        os.makedirs(dir_path, exist_ok=True)

# ======================
# 安全加固（生产级）
# ======================
# 密码加密（Fernet 对称加密）
def load_fernet_key():
    key_file = "/app/data/fernet.key"
    if not os.path.exists(key_file):
        key = Fernet.generate_key()
        with open(key_file, "wb") as f:
            f.write(key)
    else:
        with open(key_file, "rb") as f:
            key = f.read()
    return Fernet(key)

fernet = load_fernet_key()

# ======================
# 多用户权限系统（生产级）
# ======================
def init_users():
    """初始化默认管理员用户"""
    default_users = {
        "admin": fernet.encrypt(b"Admin@2024")  # 加密存储密码
    }
    with open(USER_FILE, "w", encoding="utf-8") as f:
        json.dump({k: v.decode() for k, v in default_users.items()}, f, indent=2)
    logger.info("初始化默认管理员用户：admin / Admin@2024")

def load_users() -> Dict[str, str]:
    """加载用户（解密密码）"""
    if not os.path.exists(USER_FILE):
        init_users()
    with open(USER_FILE, "r", encoding="utf-8") as f:
        users = json.load(f)
    return {k: fernet.decrypt(v.encode()).decode() for k, v in users.items()}

def save_user(username: str, password: str):
    """新增/修改用户（加密存储）"""
    users = load_users()
    users[username] = fernet.encrypt(password.encode()).decode()
    with open(USER_FILE, "w", encoding="utf-8") as f:
        json.dump(users, f, indent=2)
    logger.info(f"用户操作：新增/修改用户 {username}")

def verify_user(username: str, password: str) -> bool:
    """验证用户身份"""
    users = load_users()
    if username not in users:
        logger.warning(f"登录失败：用户 {username} 不存在")
        return False
    if users[username] != password:
        logger.warning(f"登录失败：用户 {username} 密码错误")
        return False
    logger.info(f"登录成功：用户 {username}")
    return True

# ======================
# 文档处理（生产级优化）
# ======================
def load_hashes() -> set:
    """加载文件哈希（去重）"""
    if os.path.exists(HASH_FILE):
        with open(HASH_FILE, "r", encoding="utf-8") as f:
            return set(json.load(f))
    return set()

def save_hash(file_hash: str):
    """保存文件哈希"""
    hashes = load_hashes()
    hashes.add(file_hash)
    with open(HASH_FILE, "w", encoding="utf-8") as f:
        json.dump(list(hashes), f)

def get_content_hash(content: str) -> str:
    """计算内容哈希（SHA256 更安全）"""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()

def read_file(file_path: str, filename: str) -> str:
    """生产级多格式文件读取（带异常捕获+日志）"""
    ext = Path(filename).suffix.lower()
    try:
        if ext in [".txt", ".md"]:
            with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()
        elif ext == ".docx":
            doc = docx.Document(file_path)
            content = "\n".join([p.text for p in doc.paragraphs if p.text.strip()])
        elif ext == ".pptx":
            prs = pptx.Presentation(file_path)
            content = []
            for i, slide in enumerate(prs.slides, 1):
                slide_text = [shape.text for shape in slide.shapes if hasattr(shape, "text") and shape.text.strip()]
                if slide_text:
                    content.append(f"=== 第 {i} 页 ===")
                    content.append("\n".join(slide_text))
            content = "\n".join(content)
        elif ext in [".xlsx", ".xls"]:
            df = pd.read_excel(file_path, engine="openpyxl")
            content = f"表格名称：{filename}\n列名：{list(df.columns)}\n数据预览：\n{df.head(20).to_string()}"
        elif ext == ".pdf":
            # PDF 文字提取（优先文字，无文字则OCR）
            try:
                reader = SimpleDirectoryReader(input_files=[file_path]).load_data()
                content = "\n".join([doc.text for doc in reader])
                if len(content.strip()) < 10:
                    raise Exception("PDF无提取到文字，尝试OCR")
            except:
                images = convert_from_path(file_path, 300)
                content = []
                for i, img in enumerate(images, 1):
                    ocr_text = pytesseract.image_to_string(img, lang="chi_sim+eng")
                    content.append(f"=== PDF第 {i} 页（OCR）===\n{ocr_text}")
                content = "\n".join(content)
        elif ext in [".png", ".jpg", ".jpeg", ".bmp"]:
            img = Image.open(file_path)
            content = pytesseract.image_to_string(img, lang="chi_sim+eng")
        else:
            content = f"不支持的文件格式：{ext}"
            logger.warning(f"文件读取失败：{filename} 格式不支持")
        
        logger.info(f"文件读取成功：{filename}（大小：{len(content)} 字符）")
        return content[:1000000]  # 限制最大长度（防止内存溢出）
    except Exception as e:
        logger.error(f"文件读取失败：{filename}，错误：{str(e)}", exc_info=True)
        return f"文件读取失败：{str(e)}"

# ======================
# 向量库（生产级配置）
# ======================
_CHROMA_CLIENT = None
_CHROMA_COLLECTION = None

def get_chroma_collection():
    """复用同一份 Chroma client/collection，避免 settings 不一致报错。"""
    global _CHROMA_CLIENT, _CHROMA_COLLECTION
    if _CHROMA_COLLECTION is not None:
        return _CHROMA_COLLECTION

    # Chroma 会在磁盘上记录/校验 settings；当你历史上曾用不同 settings 初始化过
    # 同一个 PERSIST_DIR 时，可能会抛出：
    # "An instance of Chroma already exists ... with different settings"
    # 为了尽量不丢数据，这里做“双策略兜底”：先用我们的 settings，
    # 如果冲突则回退到 Chroma 默认 settings。
    try:
        _CHROMA_CLIENT = chromadb.PersistentClient(
            path=PERSIST_DIR,
            settings=chromadb.Settings(
                anonymized_telemetry=False,  # 禁用遥测（生产隐私）
                persist_interval=60,  # 定时持久化（性能优化）
            ),
        )
    except Exception as e:
        if "different settings" not in str(e):
            raise
        _CHROMA_CLIENT = chromadb.PersistentClient(path=PERSIST_DIR)

    _CHROMA_COLLECTION = _CHROMA_CLIENT.get_or_create_collection(
        name="prod_rag_collection",
        metadata={"description": "企业级RAG知识库向量集合"},
    )
    return _CHROMA_COLLECTION

def get_storage_context() -> StorageContext:
    """获取存储上下文（单例模式优化）"""
    collection = get_chroma_collection()
    vector_store = ChromaVectorStore(chroma_collection=collection)
    return StorageContext.from_defaults(vector_store=vector_store)

def get_index() -> VectorStoreIndex:
    """获取索引（生产级缓存+异常处理）"""
    storage_context = get_storage_context()
    try:
        if os.path.exists(os.path.join(PERSIST_DIR, "index_store")):
            index = load_index_from_storage(storage_context)
            logger.info("成功加载已存在的向量库")
        else:
            index = VectorStoreIndex([], storage_context=storage_context)
            index.storage_context.persist(PERSIST_DIR)
            logger.info("初始化空向量库")
        return index
    except Exception as e:
        logger.error(f"向量库加载失败：{str(e)}", exc_info=True)
        st.error("向量库初始化失败，请查看日志")
        st.stop()

# 初始化模型配置
try:
    Settings.llm = Ollama(
        model=MODEL_NAME,
        base_url=OLLAMA_BASE_URL,
        request_timeout=600,
        temperature=0.1,  # 生产级低温度（更稳定）
        context_window=8192,  # 增大上下文窗口
    )
except TypeError:
    # 兼容旧版本参数名：num_ctx
    Settings.llm = Ollama(
        model=MODEL_NAME,
        base_url=OLLAMA_BASE_URL,
        request_timeout=600,
        temperature=0.1,  # 生产级低温度（更稳定）
        num_ctx=8192,  # 增大上下文窗口
    )
Settings.embed_model = OllamaEmbedding(
    model_name=EMBED_MODEL,
    base_url=OLLAMA_BASE_URL,
)
Settings.text_splitter = SentenceSplitter(
    chunk_size=1536,
    chunk_overlap=200,
    # 新版 llama-index：SentenceSplitter.separator 只接受单个字符串
    # 换段/段落优先使用 paragraph_separator，标点切分由 secondary_chunking_regex（默认）兜底。
    separator=" ",
    paragraph_separator="\n\n",
)

# ======================
# 核心功能（生产级）
# ======================
def upload_and_insert(uploaded_files: List[st.runtime.uploaded_file_manager.UploadedFile]):
    """上传文件并增量插入（带日志+去重+异常处理）"""
    if not uploaded_files:
        st.warning("请选择要上传的文件")
        return

    index = get_index()
    hashes = load_hashes()
    success_count = 0
    fail_count = 0
    duplicate_count = 0

    with st.spinner("文件处理中..."):
        for file in uploaded_files:
            try:
                # 保存文件到本地
                file_path = os.path.join(DATA_DIR, file.name)
                with open(file_path, "wb") as f:
                    f.write(file.getbuffer())

                # 读取文件内容
                content = read_file(file_path, file.name)
                if len(content.strip()) < 10:
                    st.warning(f"文件内容过短或读取失败：{file.name}")
                    fail_count += 1
                    continue

                # 去重校验
                file_hash = get_content_hash(content)
                if file_hash in hashes:
                    st.warning(f"已跳过重复文件：{file.name}")
                    duplicate_count += 1
                    continue

                # 构建文档（带元数据）
                doc = Document(
                    text=content,
                    metadata={
                        "filename": file.name,
                        "file_path": file_path,
                        "file_size": file.size,
                        "upload_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "upload_user": st.session_state.get("user", "unknown")
                    }
                )

                # 插入索引
                index.insert(doc)
                save_hash(file_hash)
                success_count += 1
                logger.info(f"文件增量插入成功：{file.name}（用户：{st.session_state.get('user')}）")

            except Exception as e:
                st.error(f"文件处理失败：{file.name}，错误：{str(e)}")
                logger.error(f"文件处理失败：{file.name}，错误：{str(e)}", exc_info=True)
                fail_count += 1

        # 持久化索引
        index.storage_context.persist(PERSIST_DIR)

    # 结果汇总
    st.success(f"""
    处理完成！
    - 成功：{success_count} 个
    - 重复：{duplicate_count} 个
    - 失败：{fail_count} 个
    """)
    logger.info(f"批量上传处理完成：成功{success_count}，重复{duplicate_count}，失败{fail_count}")

def chat_with_rag(question: str) -> Dict:
    """生产级问答（带来源追溯+会话存储+日志）"""
    if not question.strip():
        return {"answer": "请输入有效的问题", "sources": [], "success": False}

    index = get_index()
    user = st.session_state.get("user", "unknown")
    logger.info(f"收到问答请求：用户={user}，问题={question[:50]}...")

    try:
        # 构建查询引擎（生产级参数）
        query_engine = index.as_query_engine(
            similarity_top_k=8,  # 更多候选结果（提高召回率）
            return_sources=True,
            response_mode="refine",  # 精炼模式（更准确）
            verbose=False
        )

        # 执行查询
        response = query_engine.query(question)

        # 保存会话历史（持久化）
        history_item = {
            "user": user,
            "question": question,
            "answer": str(response),
            "sources": [
                {
                    "filename": node.metadata.get("filename", "unknown"),
                    "text": node.text[:300] + "...",
                    "score": float(node.score)
                } for node in response.source_nodes[:3]
            ],
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "model": MODEL_NAME
        }

        # 保存到文件（按用户分文件）
        history_file = os.path.join(HISTORY_DIR, f"{user}_history.json")
        history_list = []
        if os.path.exists(history_file):
            with open(history_file, "r", encoding="utf-8") as f:
                history_list = json.load(f)
        history_list.append(history_item)
        # 只保留最近 100 条历史
        if len(history_list) > 100:
            history_list = history_list[-100:]
        with open(history_file, "w", encoding="utf-8") as f:
            json.dump(history_list, f, ensure_ascii=False, indent=2)

        logger.info(f"问答请求处理成功：用户={user}，问题={question[:50]}...")
        return {
            "answer": str(response),
            "sources": history_item["sources"],
            "success": True
        }
    except Exception as e:
        logger.error(f"问答请求处理失败：用户={user}，问题={question[:50]}...，错误：{str(e)}", exc_info=True)
        return {
            "answer": f"回答生成失败：{str(e)}",
            "sources": [],
            "success": False
        }

def clear_index():
    """清空向量库（生产级，带权限校验+日志）"""
    if st.session_state.get("user") != "admin":
        st.error("仅管理员可执行此操作")
        logger.warning(f"非管理员尝试清空向量库：用户={st.session_state.get('user')}")
        return

    import shutil
    try:
        # 清空向量库
        if os.path.exists(PERSIST_DIR):
            shutil.rmtree(PERSIST_DIR)
            os.makedirs(PERSIST_DIR)
        # 清空哈希记录
        if os.path.exists(HASH_FILE):
            os.remove(HASH_FILE)
        # 清空会话历史
        if os.path.exists(HISTORY_DIR):
            shutil.rmtree(HISTORY_DIR)
            os.makedirs(HISTORY_DIR)
        
        st.success("向量库、去重记录、会话历史已全部清空！")
        logger.warning(f"管理员清空系统数据：用户={st.session_state.get('user')}")
    except Exception as e:
        st.error(f"清空失败：{str(e)}")
        logger.error(f"清空系统数据失败：{str(e)}", exc_info=True)

def load_chat_history(user: str) -> List[Dict]:
    """加载用户会话历史"""
    history_file = os.path.join(HISTORY_DIR, f"{user}_history.json")
    if not os.path.exists(history_file):
        return []
    with open(history_file, "r", encoding="utf-8") as f:
        return json.load(f)[::-1]  # 倒序显示（最新在前）

# ======================
# 页面组件（生产级UI/UX）
# ======================
def login_page():
    """登录页面（生产级安全）"""
    st.title("🏢 企业级本地RAG知识库")
    st.subheader("请登录后使用")

    with st.form("login_form", clear_on_submit=True):
        col1, col2 = st.columns([1, 1])
        with col1:
            username = st.text_input("用户名", placeholder="请输入用户名")
        with col2:
            password = st.text_input("密码", type="password", placeholder="请输入密码")
        submit_btn = st.form_submit_button("登录", type="primary")

    if submit_btn:
        if not username or not password:
            st.error("用户名和密码不能为空")
            return
        if verify_user(username, password):
            st.session_state["user"] = username
            st.session_state["login_success"] = True
            logger.info(f"用户登录成功：{username}")
            st.rerun()
        else:
            st.error("用户名或密码错误")

def main_page():
    """主页面（生产级功能分区）"""
    user = st.session_state["user"]

    # 侧边栏（用户信息+退出）
    with st.sidebar:
        st.markdown(f"### 👤 当前用户\n{user}")
        if user == "admin":
            st.markdown("#### 🚀 管理员权限")
        st.divider()
        if st.button("退出登录", type="secondary"):
            logger.info(f"用户退出登录：{user}")
            del st.session_state["user"]
            st.rerun()

    # 顶部导航
    st.title("企业级本地RAG知识库")
    st.markdown("---")

    # 功能标签页
    tab1, tab2, tab3, tab4 = st.tabs([
        "💬 智能问答",
        "📤 文档上传",
        "📜 会话历史",
        "⚙️ 系统管理"
    ])

    # 1. 智能问答
    with tab1:
        st.subheader("基于知识库的智能问答")
        question = st.text_area("请输入您的问题", height=100, placeholder="例如：文档中关于产品定价的内容有哪些？")
        col1, col2, col3 = st.columns([3, 1, 1])
        with col1:
            submit_btn = st.button("提交查询", type="primary")
        with col2:
            clear_btn = st.button("清空输入", type="secondary")
        if clear_btn:
            question = ""

        if submit_btn and question.strip():
            with st.spinner("正在检索知识库并生成答案..."):
                result = chat_with_rag(question)
            
            # 显示回答
            st.markdown("### 📝 回答结果")
            if result["success"]:
                st.success(result["answer"])
            else:
                st.error(result["answer"])

            # 显示来源
            if result["sources"]:
                st.markdown("### 📚 参考来源（Top 3）")
                for i, source in enumerate(result["sources"], 1):
                    with st.expander(f"来源 {i}：{source['filename']}（相关性：{source['score']:.3f}）"):
                        st.code(source["text"], language="text")

    # 2. 文档上传
    with tab2:
        st.subheader("文档上传与增量更新")
        st.markdown("""
        ✅ 支持格式：TXT、MD、PDF、DOCX、PPTX、XLSX、PNG、JPG  
        ✅ 自动去重：避免重复上传相同文档  
        ✅ 增量更新：仅添加新内容，不影响已有知识库  
        """)
        uploaded_files = st.file_uploader(
            "选择要上传的文件（支持多文件）",
            accept_multiple_files=True,
            type=[
                "txt", "md", "pdf", "docx", "pptx",
                "xlsx", "xls", "png", "jpg", "jpeg", "bmp"
            ]
        )
        if st.button("开始上传并处理", type="primary"):
            upload_and_insert(uploaded_files)

    # 3. 会话历史
    with tab3:
        st.subheader("您的会话历史")
        history_list = load_chat_history(user)
        if not history_list:
            st.info("暂无会话历史")
        else:
            for i, history in enumerate(history_list, 1):
                with st.expander(f"会话 {i} - {history['timestamp']}"):
                    st.markdown(f"**问题**：{history['question']}")
                    st.markdown(f"**回答**：{history['answer']}")
                    if history['sources']:
                        st.markdown(f"**参考来源数**：{len(history['sources'])}")

    # 4. 系统管理（仅管理员）
    with tab4:
        if user != "admin":
            st.error("❌ 无权限访问此页面，仅管理员可操作")
            return

        st.subheader("系统管理中心")
        tab4_1, tab4_2, tab4_3 = st.tabs([
            "👥 用户管理",
            "🗄️ 知识库维护",
            "📊 系统监控"
        ])

        # 4.1 用户管理
        with tab4_1:
            st.markdown("### 用户管理")
            # 新增用户
            st.markdown("#### 新增用户")
            col1, col2 = st.columns([1, 1])
            with col1:
                new_username = st.text_input("新用户名")
            with col2:
                new_password = st.text_input("新密码", type="password")
            if st.button("添加用户", type="primary"):
                if not new_username or not new_password:
                    st.error("用户名和密码不能为空")
                else:
                    save_user(new_username, new_password)
                    st.success(f"用户 {new_username} 添加成功！")

            # 现有用户
            st.markdown("#### 现有用户")
            users = load_users()
            st.dataframe({
                "用户名": list(users.keys()),
                "权限": ["管理员" if k == "admin" else "普通用户" for k in users.keys()]
            }, use_container_width=True)

        # 4.2 知识库维护
        with tab4_2:
            st.markdown("### 知识库维护")
            st.warning("⚠️ 以下操作会清除所有数据，请谨慎操作！")
            if st.button("清空知识库+会话历史", type="primary", disabled=False):
                clear_index()

            # 统计信息
            st.markdown("#### 系统统计")
            index = get_index()
            try:
                collection = get_chroma_collection()
                doc_count = collection.count()
                file_count = len([f for f in os.listdir(DATA_DIR) if not f.endswith(".json") and not f.endswith(".key")])
                history_count = sum([len(json.load(open(os.path.join(HISTORY_DIR, f), "r"))) for f in os.listdir(HISTORY_DIR)])
                st.dataframe({
                    "统计项": [
                        "向量库文档块数量",
                        "已上传文件数量",
                        "总会话历史数",
                        "当前模型",
                        "部署环境"
                    ],
                    "数值": [
                        doc_count,
                        file_count,
                        history_count,
                        MODEL_NAME,
                        os.getenv("ENV", "prod")
                    ]
                }, use_container_width=True)
            except Exception as e:
                st.warning(f"统计信息加载失败：{str(e)}")

        # 4.3 系统监控
        with tab4_3:
            st.markdown("### 系统监控")
            st.markdown("#### 📈 资源使用情况（需服务器支持）")
            st.info("当前服务器CPU、内存、GPU使用情况（可集成Prometheus+Grafana实现）")
            
            st.markdown("#### 📝 最近10条系统日志")
            log_file = os.path.join(LOG_DIR, "app.log")
            if os.path.exists(log_file):
                with open(log_file, "r", encoding="utf-8") as f:
                    logs = f.readlines()[-10:]
                    st.code("".join(logs), language="log")
            else:
                st.info("暂无系统日志")

# ======================
# 主程序入口
# ======================
def main():
    """生产级主程序（登录校验+异常捕获）"""
    try:
        if "user" not in st.session_state:
            login_page()
        else:
            main_page()
    except Exception as e:
        logger.critical(f"系统异常：{str(e)}", exc_info=True)
        st.error("系统出现异常，请联系管理员查看日志")

if __name__ == "__main__":
    main()