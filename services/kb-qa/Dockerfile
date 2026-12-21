FROM python:3.12-slim

WORKDIR /app

# 分两步 COPY：依赖没变时这一层命中缓存，改代码不用重装依赖
# （面试可以讲：这就是为什么要 COPY requirements.txt 单独一层）
ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app ./app
COPY scripts ./scripts

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]