# The web tier: catalogue, AR mirror and Studio UI, with no GPU.
#
# This image deliberately does not install torch. `edgeai.engine` imports it
# lazily inside `load()`, so the service boots with no weights and reports
# exactly that instead of pretending to render. Add `WITH_AI=1` only if you are
# building for a machine that has a GPU passed through to the container.
#
# The built frontend is committed under edgeai/web/dist, so this build needs no
# Node toolchain and cannot drift from the Python it serves.
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    EDGEAI_HOST=0.0.0.0 \
    EDGEAI_DATA=/data

# libgl/libglib: OpenCV. aiortc ships self-contained wheels for its codecs, so
# no additional media libraries are installed here.
RUN apt-get update \
 && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt requirements-catalog.txt ./
RUN pip install --upgrade pip && pip install -r requirements.txt -r requirements-catalog.txt

# Optional: the storefront scrapers need a real Chromium. Large (~200 MB), so it
# is off by default and the app says so rather than failing a live search
# silently.
ARG WITH_BROWSERS=0
RUN if [ "$WITH_BROWSERS" = "1" ]; then python -m playwright install --with-deps chromium; fi

COPY main.py ./
COPY edgeai ./edgeai
COPY clothing_pipeline ./clothing_pipeline
COPY scripts ./scripts
COPY models.lock.json ./

# Saved catalogues and account files live here; mount a volume or the image is
# read-only-ish and every deploy starts empty.
RUN mkdir -p /data && chmod 0777 /data
VOLUME ["/data"]

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4).status==200 else 1)"

# $PORT is read by main.py, which is what every free PaaS injects.
CMD ["python", "main.py"]