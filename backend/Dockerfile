FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt
COPY . /app/backend
ENV PYTHONPATH=/app/backend
ENV CANRETORT_FRONTEND=/app/frontend
ENV CANRETORT_DATA=/data
EXPOSE 13800
CMD ["python", "-m", "main"]
