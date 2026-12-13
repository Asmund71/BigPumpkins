FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --no-create-home --uid 10001 pumpkin
COPY requirements.txt requirements-app.txt ./
RUN pip install --no-cache-dir -r requirements.txt -r requirements-app.txt
COPY scrapers scrapers
COPY analysis analysis
COPY reports/calibrated_model.json reports/calibrated_model.json
COPY pumpkin_app pumpkin_app
COPY tests tests
USER pumpkin
EXPOSE 8080
CMD ["uvicorn", "pumpkin_app.api:app", "--host", "0.0.0.0", "--port", "8080"]
