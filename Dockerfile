FROM python:3.11-slim

WORKDIR /app

COPY requirements-prod.txt .

RUN pip install --no-cache-dir -r requirements-prod.txt

COPY backend ./backend
COPY frontend ./frontend
COPY migrations ./migrations
COPY alembic.ini ./alembic.ini
COPY model_loader.py .
COPY electricity_int8.onnx ./electricity_int8.onnx
COPY onnx_model/water/water_int8.onnx ./onnx_model/water/water_int8.onnx

ENV PYTHONPATH=/app/backend
ENV APP_ENV=production

EXPOSE 8000

CMD ["python", "model_loader.py"]
