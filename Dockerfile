FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app
COPY requirements-production.txt ./
RUN pip install --no-cache-dir -r requirements-production.txt

RUN useradd --uid 10001 --create-home appuser
COPY --chown=10001:10001 . .
RUN mkdir -p /app/app/static/uploads /app/instance/profile_uploads /app/instance/learning_materials && \
    chown -R 10001:10001 /app/app/static/uploads /app/instance/profile_uploads /app/instance/learning_materials
USER 10001:10001

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.getenv('PORT', '8000') + '/health', timeout=3)"

CMD ["sh", "./container-start.sh"]
