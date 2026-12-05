FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY markdown_knowledge_mcp ./markdown_knowledge_mcp
RUN pip install --no-cache-dir . && useradd --system --uid 10001 knowledge
USER knowledge
# Mount the folder you share at /knowledge (read-only is enough).
ENV MKM_ROOT=/knowledge MKM_HOST=0.0.0.0 PORT=8000
EXPOSE 8000
HEALTHCHECK CMD python -c "import urllib.request,os;urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PORT\"]}/healthz')"
CMD ["markdown-knowledge-mcp"]
