
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UPLOAD_FOLDER=/app/uploads \
    DISPLAY=:99

RUN apt-get update && apt-get install -y --no-install-recommends \
        apache2 \
        apache2-dev \
        build-essential \
        libpq-dev \
        ffmpeg \
        xvfb \
        x11vnc \
        fluxbox \
        novnc \
        websockify \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt requirements-server.txt /app/

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r /app/requirements.txt -r /app/requirements-server.txt

RUN playwright install --with-deps chromium

RUN mod_wsgi-express module-config > /etc/apache2/mods-available/wsgi.load \
    && a2enmod wsgi

COPY . /app
COPY apache-flask.conf /etc/apache2/sites-available/000-default.conf
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN sed -i 's/\r$//' /usr/local/bin/docker-entrypoint.sh

RUN mkdir -p /app/uploads \
    && chown -R www-data:www-data /app/uploads \
    && chmod +x /usr/local/bin/docker-entrypoint.sh

EXPOSE 80 5900 6080

CMD ["/bin/bash", "/usr/local/bin/docker-entrypoint.sh"]