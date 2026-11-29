#!/bin/bash
# System One: closed questions with calibrated probabilities.
# usage: ./ask.sh '<state text>' '<questions json, e.g. {"q1":{"type":"noul"}}>'
curl -s http://127.0.0.1:8000/v1/systemone -H 'Content-Type: application/json' \
  -d "{\"model\":\"qwen3.8-flash-next-colibri\",\"state\":$(python3 -c 'import json,sys;print(json.dumps(sys.argv[1]))' "$1"),\"questions\":$2}" | python3 -m json.tool
