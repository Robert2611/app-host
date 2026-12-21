FROM python:3.13-slim
WORKDIR /app
COPY app.py export.py /app/
# the description file and compose file app-host reads from the image
COPY app.yaml compose.yml /app-host/
CMD ["python", "/app/app.py"]
