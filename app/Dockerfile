FROM python:3.12-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY requirements.txt .
# Generous retries: PyPI can be slow on venue Wi-Fi.
RUN pip install --no-cache-dir --retries 10 --timeout 60 -r requirements.txt
COPY raillens raillens
# Each compose service picks its module; booking is the default.
CMD ["uvicorn", "raillens.booking:app", "--host", "0.0.0.0", "--port", "8000"]
