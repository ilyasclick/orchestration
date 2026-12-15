FROM ghcr.io/m1k1o/neko/google-chrome:3.2.0
USER root
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends python3.13-venv && rm -rf /var/lib/apt/lists/* && python3 -m venv /opt/maestro-cwa && /opt/maestro-cwa/bin/pip install --no-cache-dir 'chatgpt-web-adapter[browser]==0.4.1'
COPY chrome-supervisor.conf /etc/neko/supervisord/google-chrome.conf
COPY chrome-launch /usr/local/bin/maestro-chrome
RUN chmod 0755 /usr/local/bin/maestro-chrome
