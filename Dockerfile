# 基础镜像（Python 3.11 稳定版）
FROM python:3.11-slim

ENV DEBIAN_FRONTEND=noninteractive

# 安装系统依赖（OCR + 多格式解析）
RUN apt-get update -o Acquire::Retries=3 && apt-get install -y --no-install-recommends \
    tesseract-ocr \
    tesseract-ocr-chi-sim \
    poppler-utils \
    libgl1 \
    && rm -rf /var/lib/apt/lists/*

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