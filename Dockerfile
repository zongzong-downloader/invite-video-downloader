FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg curl unzip ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && curl -fsSL https://deno.land/install.sh | DENO_INSTALL=/usr/local sh
WORKDIR /app
RUN python3 -m venv /app/.venv && /app/.venv/bin/pip install -U 'yt-dlp[default,curl-cffi]'
COPY app.py README.md /app/
ENV HOST=0.0.0.0 PORT=8765
EXPOSE 8765
CMD ["/app/.venv/bin/python", "app.py", "serve"]
