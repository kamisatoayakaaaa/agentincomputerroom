FROM python:3.11-slim-bookworm

LABEL org.opencontainers.image.source="https://github.com/kamisatoayakaaaa/agentincomputerroom" \
      org.opencontainers.image.title="Agent in Computer Room"

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 JAVA_AGENT_CONTAINER=1
WORKDIR /app
RUN apt-get update \
    && apt-get install -y --no-install-recommends openjdk-17-jdk-headless libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 agent \
    && useradd --uid 10001 --gid 10001 --no-create-home agent
COPY docker/requirements.txt /tmp/requirements.txt
RUN python -m pip install --no-cache-dir --only-binary=:all: --target /app/libs \
      --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt
COPY usb_dist/src /app/src
COPY usb_dist/web /app/web
COPY usb_dist/acceptance_cases /app/acceptance_cases
COPY usb_dist/web_server.py usb_dist/web_worker.py usb_dist/acceptance.py usb_dist/check_env.py usb_dist/verify_bundle.py usb_dist/config.json usb_dist/VERSION /app/
COPY docker/entrypoint.py /app/container_entrypoint.py
RUN mkdir /app/models /app/workspace && chown 10001:10001 /app/workspace
USER 10001:10001
EXPOSE 8765
ENTRYPOINT ["python", "-I", "-S", "/app/container_entrypoint.py"]
