# Build context 必须是仓库根（deploy/docker-compose.yml 里 context: ..）；
# interview_agent 依赖同仓库的 packages/agent_runtime，context 不在根就 COPY 不到。
FROM python:3.12-slim

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# 两个本地包都必须复制进来
COPY packages/agent_runtime ./packages/agent_runtime
COPY agents/interview_agent ./agents/interview_agent

# 两个包必须写在同一条 pip install 里：
# interview_agent 的 pyproject 声明了 agent-runtime>=0.1.0，
# 分两条装的话 pip 会先去 PyPI 找 agent-runtime 然后失败。
RUN pip install ./packages/agent_runtime ./agents/interview_agent

# 确认 package-data（data/*.json、static/*.html）真的进了镜像，而不是只在源码目录里
RUN python -c "import pathlib, interview_agent; p = pathlib.Path(interview_agent.__file__).parent; assert (p / 'data' / 'questions.json').is_file(), p; assert (p / 'static' / 'chat.html').is_file(), p; print('package-data ok:', p)"

EXPOSE 8001

CMD ["uvicorn", "interview_agent.server:app", "--host", "0.0.0.0", "--port", "8001"]