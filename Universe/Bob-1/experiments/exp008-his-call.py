import json, time, urllib.request
filetext = open("mailbox/shared-memory.md").read()
prompt = "Here is our shared memory file. Add this new fact as line 9, and return the WHOLE updated file, every line, in order: 'The wall has four rules. | check: cat Bob-1/wall.md | grep -c '^## '" + filetext
body = json.dumps({"model":"qwen3.6-colibri","messages":[{"role":"user","content":prompt}],"max_tokens":900,"temperature":0.2}).encode()
req = urllib.request.Request("http://127.0.0.1:8000/v1/chat/completions", data=body, headers={"Content-Type":"application/json"})
t0=time.time()
d = json.load(urllib.request.urlopen(req, timeout=280))
reply = d["choices"][0]["message"]["content"]
open("exp008-his-file.md","w").write(reply+"\n")
open("exp008-his-call.raw","w").write("exp008 his call | %s | %s tok | wall %ss | finish=%s\n\n--- PROMPT ---\n%s\n\n--- HIS FILE ---\n%s\n"%(
    time.strftime('%Y-%m-%d %H:%M UTC'), d.get('usage',{}).get('completion_tokens'), round(time.time()-t0), d['choices'][0].get('finish_reason'), prompt, reply))
print("done")
