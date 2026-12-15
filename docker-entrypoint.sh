
#!/bin/bash
set -e

export DISPLAY=:99

echo "Starting Xvfb..."
Xvfb :99 -screen 0 1920x1080x24 -ac &
sleep 2

echo "Starting Fluxbox..."
fluxbox &

echo "Starting VNC server..."
x11vnc -display :99 -forever -shared -nopw -rfbport 5900 &

echo "Starting noVNC..."
websockify --web=/usr/share/novnc 6080 localhost:5900 &

echo "Starting Apache..."
exec apache2ctl -D FOREGROUND
