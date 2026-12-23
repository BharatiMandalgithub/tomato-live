FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv/tomato
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && adduser --disabled-password --gecos "" tomato \
    && chown tomato:tomato /srv/tomato
COPY --chown=tomato:tomato app ./app
COPY --chown=tomato:tomato scripts ./scripts
COPY --chown=tomato:tomato tests ./tests
USER tomato
EXPOSE 8000
CMD ["sh", "-c", "exec python -m uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
