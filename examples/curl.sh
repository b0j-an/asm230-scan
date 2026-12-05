#!/bin/sh
# Start the service first:  asm230scan serve
curl -s http://127.0.0.1:8230/status; echo
curl -s http://127.0.0.1:8230/info; echo
curl -s -X POST "http://127.0.0.1:8230/scan?wait=30" -o page.jpg -D - | grep -i "^HTTP\|^X-"
