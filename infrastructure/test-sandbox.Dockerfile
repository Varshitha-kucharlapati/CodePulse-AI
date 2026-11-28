FROM python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
RUN apt-get update && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir pytest==9.0.3 iniconfig==2.3.1 packaging==26.4 pluggy==1.7.0 pygments==2.21.0
COPY infrastructure/test-sandbox.py /opt/codepulse/sandbox.py
USER 65532:65532
ENTRYPOINT ["python", "-I", "/opt/codepulse/sandbox.py"]
