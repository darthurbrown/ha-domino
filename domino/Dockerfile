FROM ghcr.io/home-assistant/base:3.24

COPY requirements.txt /tmp/requirements.txt
RUN apk add --no-cache python3 py3-pip tzdata \
    && python3 -m pip install --no-cache-dir --break-system-packages -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt

WORKDIR /opt/domino
COPY app ./app
COPY web ./web
COPY fixtures ./fixtures
COPY run.sh /run.sh
RUN chmod 755 /run.sh

# The base image starts S6. This app is one process, so Docker's init is PID 1
# (init: true in config.yaml) and this script replaces the image entrypoint.
ENTRYPOINT []
CMD ["/run.sh"]
