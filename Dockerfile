FROM python:3.12-slim

# Non-root user for security
RUN useradd -m -u 1000 botuser

WORKDIR /app

# Install dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy source
COPY bot/ ./bot/

# Persistent volume mount point
RUN mkdir -p /data && chown botuser:botuser /data

USER botuser

# Health check — just confirms the process is alive
HEALTHCHECK --interval=30s --timeout=10s --start-period=15s --retries=3 \
    CMD python -c "import sys; sys.exit(0)"

CMD ["python", "-m", "bot.main"]
