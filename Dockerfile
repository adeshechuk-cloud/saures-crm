FROM python:3.12-slim
WORKDIR /app
RUN groupadd -g 10001 crm && useradd -u 10001 -g crm -M crm && mkdir -p /app/data && chown crm:crm /app/data
COPY *.py VERSION ./
COPY web ./web
USER 10001:10001
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
EXPOSE 8765
CMD ["python","server.py","--demo","--container-demo","--db","/app/data/demo.sqlite3"]
