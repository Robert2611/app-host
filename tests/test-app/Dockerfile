FROM python:3.13-slim
WORKDIR /app
COPY app.py export.py /app/
# the description file and compose file app-host reads from the image
COPY app.yaml compose.yml /app-host/
# the version the image was built as, so a test can see which one runs
ARG TEST_APP_VERSION=v1.0.0
ENV TEST_APP_VERSION=${TEST_APP_VERSION}
CMD ["python", "/app/app.py"]
