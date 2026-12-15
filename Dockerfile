# Web version of banglaocr. Works on Hugging Face Spaces (Docker SDK), Render, Railway, Fly.io or any VPS.
# Set these as secrets on the host:  BANGLAOCR_PASSWORD  and  ANTHROPIC_API_KEY (or GEMINI_API_KEY)
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PIP_NO_CACHE_DIR=1 BANGLAOCR_DATA=/data PORT=7860
RUN useradd -m -u 1000 app && mkdir -p /data && chown app /data
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY --chown=app banglaocr ./banglaocr
COPY --chown=app ocr.py .
COPY --chown=app syllabus ./syllabus
USER app
EXPOSE 7860
CMD ["sh", "-c", "python ocr.py web --host 0.0.0.0 --port ${PORT}"]
