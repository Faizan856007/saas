FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
COPY static static
COPY run.py .env.example ./
# Never fall back to demo mode inside a container.
RUN cp .env.example .env && useradd --system app && mkdir -p data uploads && chown -R app data uploads
USER app
ENV HOST=0.0.0.0 PORT=8000
EXPOSE 8000
HEALTHCHECK CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health')"
CMD ["python", "run.py"]
