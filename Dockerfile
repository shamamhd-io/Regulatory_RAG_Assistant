FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /workspace

# Install ARM64-compatible CPU-only PyTorch first.
RUN pip install --no-cache-dir --root-user-action=ignore \
    --index-url https://download.pytorch.org/whl/cpu \
    torch==2.14.1

# Install application dependencies without replacing CPU-only PyTorch.
COPY requirements-api.txt .

RUN pip install --no-cache-dir --root-user-action=ignore \
    -r requirements-api.txt

EXPOSE 8000

CMD ["python", "-m", "uvicorn", "app.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
