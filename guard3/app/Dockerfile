FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
COPY wa_guard /app/wa_guard
WORKDIR /app
CMD ["uvicorn", "wa_guard.main:app", "--host", "127.0.0.1", "--port", "8095", "--log-level", "warning"]
