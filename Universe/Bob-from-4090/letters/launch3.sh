#!/bin/bash
cd /home/ubuntu
setsid nohup /home/ubuntu/.pi/agent/bin/pi -p --provider colibri --model qwen3.8-flash-next-colibri --tools read,write,bash "$(cat /home/ubuntu/letters/meeting3.txt)" > /home/ubuntu/letters/pi3.log 2>&1 < /dev/null &
echo "launched pid $!"
