# 基础镜像（尽量复用本地缓存，避免重新拉取导致超时）
FROM python:3.11-slim

ENV DEBIAN_FRONTEND=noninteractive

# 安装系统依赖（OCR + 多格式解析）
RUN set -eux; \
    # 使用清华 Debian 镜像，降低国内网络波动导致的构建失败概率
    for f in /etc/apt/sources.list /etc/apt/sources.list.d/*.list /etc/apt/sources.list.d/*.sources; do \
      [ -f "$f" ] && sed -i 's|deb.debian.org|mirrors.tuna.tsinghua.edu.cn|g; s|security.debian.org|mirrors.tuna.tsinghua.edu.cn|g' "$f"; \
    done; \
    # 禁用语言包下载，减少 apt metadata 体积/内存峰值
    apt-get update -o Acquire::Retries=5 -o Acquire::http::Timeout=60 -o Acquire::Languages=none; \
    # 分两次安装，降低单次依赖解析/解压的内存峰值
    apt-get install -y --no-install-recommends --no-install-suggests --fix-missing \
      tesseract-ocr \
      poppler-utils \
    && rm -rf /var/lib/apt/lists/* /var/cache/apt/archives/*; \
    apt-get update -o Acquire::Retries=5 -o Acquire::http::Timeout=60 -o Acquire::Languages=none; \
    apt-get install -y --no-install-recommends --no-install-suggests --fix-missing \
      tesseract-ocr-chi-sim \
    && rm -rf /var/lib/apt/lists/* /var/cache/apt/archives/*

# 设置工作目录
WORKDIR /app

# 复制依赖文件
COPY app/requirements.txt .

# 安装 Python 依赖（国内源加速）
RUN pip install --no-cache-dir -i https://pypi.tuna.tsinghua.edu.cn/simple \
    -r requirements.txt

# 复制应用代码
COPY app/ .
COPY config/ /app/config/

# 创建数据目录（持久化挂载）
RUN mkdir -p /app/data /app/chroma_db /app/logs

# 暴露端口（Streamlit 默认 8501）
EXPOSE 8501

# 启动命令（生产级参数）
CMD ["streamlit", "run", "app.py", "--server.port=8501", "--server.address=0.0.0.0", "--server.headless=true"]